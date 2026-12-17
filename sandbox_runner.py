"""Worker process: executes checked CadQuery scripts and writes each solid as BREP.

Protocol: one JSON request per stdin line {"code": str, "out": path}; one JSON reply
per stdout line {"ok": bool, "error"?: str}. CadQuery is imported once, so later
scripts start instantly. Every script gets a fresh scope.
"""
import builtins
import json
import math
import sys

import cadquery as cq

SAFE = {n: getattr(builtins, n) for n in (
    'abs', 'all', 'any', 'bool', 'dict', 'enumerate', 'float', 'int', 'isinstance', 'len', 'list',
    'map', 'max', 'min', 'pow', 'print', 'range', 'reversed', 'round', 'set', 'sorted', 'str',
    'sum', 'tuple', 'zip', 'filter', 'ValueError', 'Exception', 'True', 'False', 'None')
    if hasattr(builtins, n)}


def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split('.')[0] not in ('cadquery', 'math') or level:
        raise ImportError(f'Import of {name} is not allowed')
    return builtins.__import__(name, globals, locals, fromlist, level)


def to_shape(result):
    if isinstance(result, cq.Workplane):
        solids = [o for o in result.vals() if isinstance(o, cq.Shape)]
        return solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)
    if isinstance(result, cq.Assembly):
        return result.toCompound()
    if isinstance(result, cq.Shape):
        return result
    raise ValueError('Assign the final Workplane, Shape or Assembly to a variable named `result`.')


def run_one(code, out):
    scope = {'__builtins__': {**SAFE, '__import__': guarded_import, 'print': lambda *a, **k: None}, 'cq': cq, 'math': math}
    try:
        exec(compile(code, 'part.py', 'exec'), scope)
        if 'result' not in scope:
            raise ValueError('The script must assign the final solid to a variable named `result`.')
        to_shape(scope['result']).exportBrep(out)
        return {'ok': True}
    except Exception as exc:
        line = ''
        tb = exc.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename == 'part.py':
                line = f' (line {tb.tb_lineno})'
            tb = tb.tb_next
        return {'ok': False, 'error': f'{type(exc).__name__}{line}: {exc}'[:1500]}


def main():
    reply = sys.stdout
    sys.stdout = sys.stderr  # stray library output must not corrupt the reply channel
    reply.write(json.dumps({'ready': True}) + '\n')
    reply.flush()
    for raw in sys.stdin:
        req = json.loads(raw)
        reply.write(json.dumps(run_one(req['code'], req['out'])) + '\n')
        reply.flush()


if __name__ == '__main__':
    main()
