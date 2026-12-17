from __future__ import annotations
import html
import json
import re
import tempfile
import threading
from pathlib import Path
from xml.etree import ElementTree as ET

import cadquery as cq
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError

from cad import Strict, Document, Part, build, make_part, assembly
import agent as cad_agent
import sandbox

sandbox.warm_up()

ROOT = Path(__file__).parent
ET.register_namespace('', 'http://www.w3.org/2000/svg')
app = FastAPI(title='FormaCAD local engine', version='0.1.0')
kernel_lock = threading.RLock()

@app.middleware('http')
async def local_only(request: Request, call_next):
    host = request.headers.get('host','').split(':')[0]
    origin = request.headers.get('origin')
    allowed = {'http://127.0.0.1:8741','http://localhost:8741','http://127.0.0.1:5173','http://localhost:5173'}
    if host not in {'127.0.0.1','localhost','testserver'} or (origin and origin not in allowed):
        return Response('Local requests only',status_code=403)
    if int(request.headers.get('content-length','0')) > 2_000_000:
        return Response('Project exceeds 2 MB',status_code=413)
    return await call_next(request)

def operation(fn):
    try:
        with kernel_lock:
            return fn()
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, 'The geometry operation failed. Try smaller fillets or wider hole spacing.') from exc

@app.get('/api/health')
def health():
    return {'application':'FormaCAD','status':'ready','kernel':'Open CASCADE','native_solidworks':'unavailable', 'version':'0.1.0'}

@app.post('/api/build')
def regenerate(doc: Document):
    return operation(lambda:build(doc))

class ExportRequest(Strict):
    document: Document
    part_id: str | None = None

@app.post('/api/export/{fmt}')
def export(fmt: str, req: ExportRequest):
    if fmt not in {'step','stl'}:
        raise HTTPException(400,'Only STEP and STL are implemented. Native SolidWorks export requires the future office bridge.')
    def run():
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/f'model.{fmt}'
            if req.part_id:
                part = next((p for p in req.document.parts if p.id==req.part_id),None)
                if not part:
                    raise ValueError('Part not found')
                cq.exporters.export(make_part(part),str(path))
            elif fmt=='step':
                assembly(req.document).export(str(path))
            else:
                cq.exporters.export(assembly(req.document).toCompound(),str(path))
            return path.read_bytes()
    return Response(operation(run),media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="FormaCAD.{fmt}"'})

@app.post('/api/drawing')
def drawing(req: ExportRequest):
    part = next((p for p in req.document.parts if p.id==req.part_id), req.document.parts[0])
    def run():
        shape=make_part(part)
        b=shape.BoundingBox()
        # Hidden-line removal is performed on the actual B-Rep, not a template picture.
        views=[('TOP',(0,0,1),45,90),('ISOMETRIC',(1,1,1),475,90),('FRONT',(0,-1,0),45,345),('RIGHT',(1,0,0),475,345)]
        text=['<svg xmlns="http://www.w3.org/2000/svg" width="960" height="740" viewBox="0 0 960 740">',
              '<rect width="960" height="740" fill="white"/><rect x="20" y="20" width="920" height="700" fill="none" stroke="#25394b"/>',
              '<g font-family="Arial,sans-serif" fill="#25394b"><text x="42" y="52" font-size="19" font-weight="bold">FORMA / MODEL REVIEW SHEET</text>',
              '<text x="42" y="73" font-size="11">Third-angle arrangement · dimensions in mm · views fitted independently · NOT TO SCALE</text>']
        for label,direction,x,y in views:
            svg=cq.exporters.getSVG(shape,{'width':385,'height':210,'marginLeft':30,'marginTop':20,'projectionDir':direction,'showAxes':False,'showHidden':True,'strokeWidth':0.65,'strokeColor':(34,50,65),'hiddenColor':(170,180,190)})
            root=ET.fromstring(svg)
            inner=''.join(ET.tostring(child,encoding='unicode') for child in root)
            text.append(f'<g transform="translate({x},{y})">{inner}<text x="175" y="225" text-anchor="middle" font-size="11">{label}</text></g>')
        p=part.params
        scripted = part.kind=='script'
        detail = f'Envelope X {b.xlen:.2f} × Y {b.ylen:.2f} × Z {b.zlen:.2f} mm' + ('' if scripted else f' | Base thickness {p.thickness:g} mm')
        hole_note = f'AI-generated CadQuery solid · volume {shape.Volume():.0f} mm³' if scripted else f'Base holes: {2 if part.kind=="bracket" else 4} × Ø{p.hole:g} THRU; '+(f'PCD Ø{p.width-2*p.margin:g}; 90° spacing' if part.kind=='flange' else f'X = ±{p.width/2-p.margin:g}; Y = '+(f'{p.depth/2-p.margin:g}' if part.kind=='bracket' else f'±{p.depth/2-p.margin:g}')+' from footprint center') if p.hole else 'No bolt holes'
        text.extend([f'<text x="42" y="601" font-size="12">{html.escape(detail)}</text>',f'<text x="42" y="623" font-size="12">{html.escape(hole_note)}</text>',
            '<path d="M20 640 H940 M600 640 V720" stroke="#25394b" fill="none"/>',
            f'<text x="42" y="668" font-size="17">{html.escape(part.name)}</text><text x="42" y="692" font-size="12">{html.escape(part.material)} · '+('Scripted geometry' if scripted else f'Bore Ø{p.bore:g} mm' if part.kind=='flange' else f'Base corner radius R{p.radius:g} mm')+'</text>',
            '<text x="620" y="668" font-size="12">REVIEW ONLY · Sheet 1 / 1</text><text x="620" y="691" font-size="10">No tolerances / GD&amp;T / manufacturing approval</text></g></svg>'])
        return ''.join(text)
    return Response(operation(run),media_type='image/svg+xml')

@app.get('/api/ai/models')
def models():
    try:
        r=httpx.get('http://127.0.0.1:11434/api/tags',timeout=2)
        r.raise_for_status()
        # Avoid cloud model routing: only already installed local models are offered.
        names=[m['name'] for m in r.json().get('models',[]) if m.get('size',0)>0 and 'cloud' not in m['name'].lower() and not m.get('remote_host')]
        return {'models':names,'connected':True,'anthropic':cad_agent.anthropic_available()}
    except Exception:
        return {'models':[],'connected':False,'anthropic':cad_agent.anthropic_available()}

ANTHROPIC_MODELS = {'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-fable-5-2'}

class AgentTurn(Strict):
    role: str = Field(pattern='^(user|assistant)$')
    content: str = Field(max_length=8000)

class AgentRequest(Strict):
    document: Document
    prompt: str = Field(min_length=1, max_length=4000)
    provider: str = Field(pattern='^(anthropic|ollama)$')
    model: str = Field(max_length=120)
    history: list[AgentTurn] = Field(default_factory=list, max_length=40)

@app.post('/api/agent')
def run_agent(req: AgentRequest):
    session = cad_agent.Session(req.document.model_dump(), kernel_lock)
    history = [t.model_dump() for t in req.history]
    try:
        if req.provider == 'anthropic':
            if req.model not in ANTHROPIC_MODELS:
                raise HTTPException(400, 'Unknown Claude model.')
            if not cad_agent.anthropic_available():
                raise HTTPException(400, 'No Anthropic credentials. Set ANTHROPIC_API_KEY before starting FormaCAD.')
            message = cad_agent.run_anthropic(session, history, req.prompt, req.model)
        else:
            if req.model not in models()['models']:
                raise HTTPException(400, 'Select an installed local Ollama model.')
            message = cad_agent.run_ollama(session, history, req.prompt, req.model)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f'AI provider error: {type(exc).__name__}: {str(exc)[:300]}') from exc
    changed = session.doc != req.document.model_dump()
    return {'message': message, 'actions': session.actions, 'document': session.doc if changed else None}

class PlanRequest(Strict):
    document: Document
    part_id: str
    prompt: str = Field(min_length=1,max_length=2000)
    model: str | None = None

class Change(Strict):
    field: str
    value: float

class AIReply(Strict):
    message: str = Field(max_length=3000)
    changes: list[Change] = Field(default_factory=list,max_length=8)

@app.post('/api/plan')
def plan(req: PlanRequest):
    part=next((p for p in req.document.parts if p.id==req.part_id),None)
    if not part:
        raise HTTPException(404,'Part not found')
    allowed=({'width','thickness','bore','hole','margin'} if part.kind=='flange' else
             {'width','depth','thickness','radius','hole','margin'} | ({'height'} if part.kind=='bracket' else set()))
    if req.model:
        if req.model not in models()['models']:
            raise HTTPException(400,'Select an installed local Ollama model. No cloud model will be started.')
        instruction=('You are a CAD parameter assistant. Return JSON with message:string and changes:[{field:string,value:number}]. '
                     'Only change dimensions explicitly requested by the user. All dimensions in millimeters. '
                     'Supported part types are plate, bracket, flange; you cannot change the type, add geometry, run code, or promise FEA. '
                     'Editable fields: '+', '.join(sorted(allowed))+'. '
                     'Explain unsupported requests with an empty changes list. Current selected part: '+part.model_dump_json())
        try:
            r=httpx.post('http://127.0.0.1:11434/api/chat',json={'model':req.model,'stream':False,'format':AIReply.model_json_schema(),'messages':[{'role':'system','content':instruction},{'role':'user','content':req.prompt}]},timeout=90)
            r.raise_for_status()
            reply=AIReply.model_validate_json(r.json()['message']['content'])
        except Exception as exc:
            raise HTTPException(502,'Local AI did not return a valid plan. Try again or select the offline command parser.') from exc
        provider='Local AI · '+req.model
    else:
        changes=[]
        for key in allowed:
            found=re.search(r'\b'+key+r'\s*(?:to|=|:|of)?\s*(-?\d+(?:\.\d+)?)\s*(mm|cm|inches|inch|in)?\b',req.prompt,re.I)
            if found:
                unit=(found.group(2) or 'mm').lower()
                changes.append(Change(field=key,value=float(found.group(1))*({'cm':10,'inches':25.4,'inch':25.4,'in':25.4}.get(unit,1))))
        reply=AIReply(message='Review these parameter changes before applying.' if changes else 'Offline commands support explicit dimensions, for example: width 120, thickness 10, hole 8. Select a local Ollama model for AI conversation. Freeform sketching, general mates, and native SolidWorks writing are not implemented.',changes=changes)
        provider='Offline command parser · not an AI model'
    raw=part.model_dump()
    changes=[]
    for change in reply.changes:
        if change.field not in allowed:
            raise HTTPException(422,'AI proposed an unsupported parameter.')
        changes.append({'field':change.field,'before':getattr(part.params,change.field),'after':change.value})
        raw['params'][change.field]=change.value
    try:
        candidate=Part.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(422,'Proposed dimensions are invalid: '+str(exc)) from exc
    if changes:
        operation(lambda:make_part(candidate))
    return {'message':reply.message,'changes':changes,'part':candidate.model_dump(),'provider':provider}

if (ROOT/'dist').exists():
    app.mount('/',StaticFiles(directory=ROOT/'dist',html=True),name='workbench')
