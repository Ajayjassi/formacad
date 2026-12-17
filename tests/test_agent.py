import threading
from fastapi.testclient import TestClient

import agent
from server import app

START = {'schema_version': 1, 'name': 'Test', 'parts': [{'id': 'part_1', 'name': 'Plate', 'kind': 'plate', 'material': 'Steel',
         'params': {'width': 100, 'depth': 70, 'height': 60, 'thickness': 8, 'radius': 4, 'hole': 6, 'margin': 14, 'bore': 30}}],
         'instances': [{'id': 'component_1', 'part': 'part_1', 'x': 0, 'y': 0, 'z': 0, 'angle': 0, 'stack_on': None, 'gap': 0}]}
SHAFT = 'shaft_d = 20\nlength = 80\nresult = cq.Workplane("XY").circle(shaft_d/2).extrude(length).edges(">Z").chamfer(1)'


def test_tools_build_an_assembly():
    s = agent.Session(START, threading.RLock())
    made = s.call('create_part', {'name': 'Shaft', 'code': SHAFT, 'material': 'Brass'})
    assert made['part_id'] == 'part_2' and made['bounding_box_mm'][2] == 80.0
    s.call('place_instance', {'part_id': 'part_2', 'instance_id': made['instance_id'], 'stack_on': 'component_1'})
    s.call('place_instance', {'part_id': 'part_2', 'x': 30})
    s.call('update_part', {'part_id': 'part_2', 'name': 'Drive shaft', 'material': 'Steel'})
    s.call('set_parameters', {'part_id': 'part_1', 'params': {'width': 140}})
    assert [p['name'] for p in s.doc['parts']] == ['Plate', 'Drive shaft']
    assert len(s.doc['instances']) == 3 and s.doc['parts'][0]['params']['width'] == 140


def test_bad_code_is_reported_not_applied():
    s = agent.Session(START, threading.RLock())
    text, failed = s.run_tool('create_part', {'name': 'Bad', 'code': 'result = cq.Workplane().box(10,10,10).edges().fillet(50)'})
    assert failed and 'Kernel rejected' in text and len(s.doc['parts']) == 1


def test_agent_endpoint_rejects_unknown_model():
    r = TestClient(app).post('/api/agent', json={'document': START, 'prompt': 'hi', 'provider': 'anthropic', 'model': 'gpt-x'})
    assert r.status_code == 400
