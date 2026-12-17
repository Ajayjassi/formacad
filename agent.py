"""FormaCAD agent: an LLM that edits the project through CAD tools (MecAgent-style).

The model writes CadQuery code for new parts; every tool call is checked by the
kernel before it changes the working copy of the project. The caller decides
whether to apply the resulting document (execution policy "ask") or not.
"""
from __future__ import annotations
import copy
import json
import os
import re
import threading
from pathlib import Path

import httpx
from pydantic import ValidationError

from cad import DENSITY, MATERIALS, Document, Part, make_part

MAX_STEPS = 24
SYSTEM = f"""You are the FormaCAD CAD agent. You build and edit 3D parts and assemblies in the user's
FormaCAD project by calling tools. Units are millimetres, Z is up.

How to model:
- Create new geometry with create_part. Its `code` is CadQuery Python. `cq` and `math` are already
  imported; only `import cadquery` / `import math` are allowed. No files, no other modules,
  no names starting with an underscore. Assign the final solid to `result`
  (a cq.Workplane, cq.Shape or cq.Assembly).
- Write parametric code: put every key dimension in a named variable at the top
  (e.g. `outer_d = 120`), derive the rest with equations, then build features in order
  (base sketch and extrude/revolve, then cuts, holes, patterns, fillets and chamfers last).
- Make each physically separate component its own part, then position copies with
  place_instance to form an assembly. Reuse one part for repeated components.
- After creating or changing a part, read the returned volume and bounding box and check them
  against the request. If a tool returns an error, fix the code and try again.
- Fillets fail when the radius exceeds the adjacent edge length: keep them modest.
- Materials available: {', '.join(MATERIALS)}.
- Parts of kind plate/bracket/flange are built-in parametric families: change them with
  set_parameters, not code.
When done, reply with a short summary of what you built: parts, key dimensions, mass.
Do not claim features you did not build."""

TOOLS = [
    {'name': 'get_project', 'description': 'Return the current project: parts (id, name, kind, material, code or parameters, mass, bounding box) and instances (placement).',
     'input_schema': {'type': 'object', 'properties': {}}},
    {'name': 'create_part', 'description': 'Create a new part from CadQuery code and place one instance of it. Returns its id, volume, mass and bounding box, or the kernel error.',
     'input_schema': {'type': 'object', 'properties': {
         'name': {'type': 'string', 'description': 'Human-readable part name.'},
         'code': {'type': 'string', 'description': 'CadQuery code that assigns the final solid to `result`.'},
         'material': {'type': 'string', 'enum': list(MATERIALS)},
         'x': {'type': 'number'}, 'y': {'type': 'number'}, 'z': {'type': 'number'}},
         'required': ['name', 'code']}},
    {'name': 'update_part', 'description': 'Change a part: new CadQuery code, rename it, or change its material. Every instance of the part updates.',
     'input_schema': {'type': 'object', 'properties': {
         'part_id': {'type': 'string'}, 'code': {'type': 'string'}, 'name': {'type': 'string'},
         'material': {'type': 'string', 'enum': list(MATERIALS)}}, 'required': ['part_id']}},
    {'name': 'set_parameters', 'description': 'Change dimensions of a built-in plate/bracket/flange part. Fields: width, depth, height, thickness, radius, hole, margin, bore.',
     'input_schema': {'type': 'object', 'properties': {
         'part_id': {'type': 'string'}, 'params': {'type': 'object', 'additionalProperties': {'type': 'number'}}},
         'required': ['part_id', 'params']}},
    {'name': 'delete_part', 'description': 'Delete a part and all its instances.',
     'input_schema': {'type': 'object', 'properties': {'part_id': {'type': 'string'}}, 'required': ['part_id']}},
    {'name': 'place_instance', 'description': 'Add an instance of a part, or move an existing instance when instance_id is given. angle rotates about Z in degrees. stack_on places it on top of another instance plus gap.',
     'input_schema': {'type': 'object', 'properties': {
         'part_id': {'type': 'string'}, 'instance_id': {'type': 'string'},
         'x': {'type': 'number'}, 'y': {'type': 'number'}, 'z': {'type': 'number'}, 'angle': {'type': 'number'},
         'stack_on': {'type': ['string', 'null']}, 'gap': {'type': 'number'}}, 'required': ['part_id']}},
    {'name': 'remove_instance', 'description': 'Remove one placed instance (the part definition stays if other instances use it).',
     'input_schema': {'type': 'object', 'properties': {'instance_id': {'type': 'string'}}, 'required': ['instance_id']}},
    {'name': 'rename_project', 'description': 'Rename the project.',
     'input_schema': {'type': 'object', 'properties': {'name': {'type': 'string'}}, 'required': ['name']}},
]


class ToolError(Exception):
    pass


def _next_id(prefix, existing):
    n = 1
    while f'{prefix}_{n}' in existing:
        n += 1
    return f'{prefix}_{n}'


class Session:
    """A working copy of the project that tools edit; every edit is validated."""

    def __init__(self, doc: dict, lock: threading.RLock):
        self.doc = copy.deepcopy(doc)
        self.lock = lock
        self.actions: list[dict] = []

    def _part(self, part_id):
        part = next((p for p in self.doc['parts'] if p['id'] == part_id), None)
        if not part:
            raise ToolError(f'No part with id {part_id}. Call get_project for valid ids.')
        return part

    def _commit(self, candidate: dict, part_ids=()):
        try:
            validated = Document.model_validate(candidate)
        except ValidationError as exc:
            raise ToolError('; '.join(e['msg'] for e in exc.errors())) from exc
        stats = {}
        with self.lock:
            for pid in part_ids:
                part = next(p for p in validated.parts if p.id == pid)
                try:
                    shape = make_part(part)
                except Exception as exc:
                    raise ToolError(f'Kernel rejected part {pid}: {exc}') from exc
                b = shape.BoundingBox()
                stats[pid] = {'volume_mm3': round(shape.Volume(), 2), 'mass_g': round(shape.Volume() * DENSITY[part.material], 2),
                              'bounding_box_mm': [round(b.xlen, 2), round(b.ylen, 2), round(b.zlen, 2)],
                              'solids': len(shape.Solids()), 'faces': len(shape.Faces())}
        self.doc = validated.model_dump()
        return stats

    def call(self, name: str, args: dict) -> dict:
        args = args or {}
        doc = copy.deepcopy(self.doc)
        part_ids = [p['id'] for p in doc['parts']]
        inst_ids = [i['id'] for i in doc['instances']]
        if name == 'get_project':
            return {'project': doc['name'], 'parts': [{k: v for k, v in p.items() if not (k == 'params' and p['kind'] == 'script')}
                                                        for p in doc['parts']], 'instances': doc['instances']}
        if name == 'create_part':
            pid = _next_id('part', part_ids)
            doc['parts'].append({'id': pid, 'name': args['name'][:80], 'kind': 'script', 'code': args['code'],
                                 'material': args.get('material') or 'Aluminum 6061'})
            iid = _next_id('component', inst_ids)
            doc['instances'].append({'id': iid, 'part': pid, 'x': args.get('x', 0), 'y': args.get('y', 0), 'z': args.get('z', 0),
                                     'angle': 0, 'stack_on': None, 'gap': 0})
            stats = self._commit(doc, [pid])
            result = {'part_id': pid, 'instance_id': iid, **stats[pid]}
        elif name == 'update_part':
            part = next(p for p in doc['parts'] if p['id'] == self._part(args['part_id'])['id'])
            if args.get('code'):
                if part['kind'] != 'script':
                    raise ToolError('Built-in family parts take set_parameters; create a new part for custom geometry.')
                part['code'] = args['code']
            for key in ('name', 'material'):
                if args.get(key):
                    part[key] = args[key][:80]
            result = self._commit(doc, [part['id']])[part['id']]
        elif name == 'set_parameters':
            part = next(p for p in doc['parts'] if p['id'] == self._part(args['part_id'])['id'])
            if part['kind'] == 'script':
                raise ToolError('Scripted parts change through update_part with new code.')
            part['params'].update(args['params'])
            result = self._commit(doc, [part['id']])[part['id']]
        elif name == 'delete_part':
            self._part(args['part_id'])
            if len(doc['parts']) == 1:
                raise ToolError('A project needs at least one part; create the replacement first.')
            doc['parts'] = [p for p in doc['parts'] if p['id'] != args['part_id']]
            gone = {i['id'] for i in doc['instances'] if i['part'] == args['part_id']}
            doc['instances'] = [i for i in doc['instances'] if i['id'] not in gone]
            for i in doc['instances']:
                if i['stack_on'] in gone:
                    i['stack_on'] = None
            self._commit(doc)
            result = {'deleted': args['part_id']}
        elif name == 'place_instance':
            self._part(args['part_id'])
            inst = next((i for i in doc['instances'] if i['id'] == args.get('instance_id')), None)
            if inst is None:
                inst = {'id': _next_id('component', inst_ids), 'part': args['part_id'], 'x': 0, 'y': 0, 'z': 0, 'angle': 0, 'stack_on': None, 'gap': 0}
                doc['instances'].append(inst)
            inst['part'] = args['part_id']
            for key in ('x', 'y', 'z', 'angle', 'stack_on', 'gap'):
                if key in args:
                    inst[key] = args[key]
            self._commit(doc)
            result = {'instance_id': inst['id']}
        elif name == 'remove_instance':
            if len(doc['instances']) == 1:
                raise ToolError('A project needs at least one instance.')
            doc['instances'] = [i for i in doc['instances'] if i['id'] != args['instance_id']]
            for i in doc['instances']:
                if i['stack_on'] == args['instance_id']:
                    i['stack_on'] = None
            self._commit(doc)
            result = {'removed': args['instance_id']}
        elif name == 'rename_project':
            doc['name'] = args['name'][:80]
            self._commit(doc)
            result = {'project': doc['name']}
        else:
            raise ToolError(f'Unknown tool {name}')
        self.actions.append({'tool': name, 'args': {k: v for k, v in args.items() if k != 'code'},
                             'code': args.get('code'), 'result': result})
        return result

    def run_tool(self, name, args) -> tuple[str, bool]:
        try:
            return json.dumps(self.call(name, args)), False
        except (ToolError, KeyError, TypeError) as exc:
            self.actions.append({'tool': name, 'args': {k: v for k, v in (args or {}).items() if k != 'code'},
                                 'code': (args or {}).get('code'), 'error': str(exc)})
            return f'Error: {exc}', True


def anthropic_available() -> bool:
    return bool(os.environ.get('ANTHROPIC_API_KEY') or os.environ.get('ANTHROPIC_AUTH_TOKEN')
                or (Path.home() / '.config' / 'anthropic').exists())


def run_anthropic(session: Session, history: list[dict], prompt: str, model: str) -> str:
    import anthropic
    client = anthropic.Anthropic()
    messages = [*history, {'role': 'user', 'content': prompt}]
    for _ in range(MAX_STEPS):
        response = client.beta.messages.create(
            model=model, max_tokens=16000, system=SYSTEM, tools=TOOLS, messages=messages,
            output_config={'effort': 'high'},
            betas=['server-side-fallback-2026-07-01'], fallbacks='default')
        if response.stop_reason == 'refusal':
            return 'The model declined this request.'
        messages.append({'role': 'assistant', 'content': response.content})
        uses = [b for b in response.content if b.type == 'tool_use']
        if response.stop_reason != 'tool_use' or not uses:
            return ''.join(b.text for b in response.content if b.type == 'text').strip() or 'Done.'
        results = []
        for block in uses:
            text, failed = session.run_tool(block.name, block.input)
            results.append({'type': 'tool_result', 'tool_use_id': block.id, 'content': text, 'is_error': failed})
        messages.append({'role': 'user', 'content': results})
    return f'Stopped after {MAX_STEPS} steps; review the changes so far.'


def run_ollama(session: Session, history: list[dict], prompt: str, model: str) -> str:
    tools = [{'type': 'function', 'function': {'name': t['name'], 'description': t['description'], 'parameters': t['input_schema']}} for t in TOOLS]
    messages = [{'role': 'system', 'content': SYSTEM}, *history, {'role': 'user', 'content': prompt}]
    for _ in range(MAX_STEPS):
        r = httpx.post('http://127.0.0.1:11434/api/chat', json={'model': model, 'stream': False, 'messages': messages, 'tools': tools}, timeout=300)
        r.raise_for_status()
        msg = r.json()['message']
        messages.append(msg)
        calls = msg.get('tool_calls') or []
        if not calls:
            return re.sub(r'<think>.*?</think>', '', msg.get('content') or '', flags=re.S).strip() or 'Done.'
        for call in calls:
            fn = call['function']
            args = fn.get('arguments') or {}
            if isinstance(args, str):
                args = json.loads(args or '{}')
            text, _ = session.run_tool(fn['name'], args)
            messages.append({'role': 'tool', 'content': text, 'tool_name': fn['name']})
    return f'Stopped after {MAX_STEPS} steps; review the changes so far.'
