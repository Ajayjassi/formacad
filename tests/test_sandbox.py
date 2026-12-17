import time

import pytest
import sandbox
from sandbox import run_script, ScriptError

FLANGE = '''
r = cq.Workplane("XY").circle(60).extrude(10).faces(">Z").workplane().hole(12)
for i in range(6):
    a = i * math.pi / 3
    r = r.cut(cq.Workplane("XY").center(40 * math.cos(a), 40 * math.sin(a)).circle(5).extrude(10))
result = r
'''


def test_script_builds_valid_solid():
    shape = run_script(FLANGE)
    expected = 3.14159 * (60**2 - 6**2 - 6 * 5**2) * 10
    assert shape.isValid() and abs(shape.Volume() - expected) < 50


def test_warm_worker_is_fast_and_survives_errors():
    run_script('result = cq.Workplane().box(5, 5, 5)')  # ensure the worker is up
    with pytest.raises(ScriptError):
        run_script('result = cq.Workplane().box(10,10,10).edges().fillet(50)')
    start = time.perf_counter()
    shape = run_script('result = cq.Workplane().box(7, 8, 9)')
    assert abs(shape.Volume() - 504) < 1e-6 and time.perf_counter() - start < 5


def test_hung_script_is_stopped_and_worker_restarts(monkeypatch):
    monkeypatch.setattr(sandbox, 'TIMEOUT_S', 3)
    with pytest.raises(ScriptError, match='longer than'):
        run_script('x = 0\nfor i in range(10**12):\n    x = x + i\nresult = x')
    assert run_script('result = cq.Workplane().box(2, 2, 2)').Volume() == pytest.approx(8)


@pytest.mark.parametrize('code', ['import os\nresult = 1', 'result = ().__class__',
                                  "result = open('x')", 'x = 1', 'result = cq.Workplane().box(1,1,1)._objects',
                                  'import cadquery as c\nc.Workplane = None\nresult = 1',
                                  'from cadquery import Workplane as W\nW.box = None\nresult = 1'])
def test_unsafe_or_empty_scripts_rejected(code):
    with pytest.raises(ScriptError):
        run_script(code)
