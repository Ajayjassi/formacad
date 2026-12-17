import math
from xml.etree import ElementTree as ET
import cadquery as cq
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from cad import Document, Instance, Part, Parameters, make_part, shapes_and_locations
from server import app

client=TestClient(app)

def project(kind='plate',**params):
    return Document(parts=[Part(id='p',kind=kind,params=Parameters(**params))],instances=[Instance(id='i',part='p')])

@pytest.mark.parametrize('kind',['plate','bracket','flange'])
def test_kernel_valid_single_solid(kind):
    s=make_part(project(kind).parts[0])
    assert s.isValid() and len(s.Solids())==1 and s.Volume()>0

def test_analytic_plate_volume_and_bounds():
    p=project('plate',radius=0).parts[0]
    s=make_part(p)
    assert s.Volume()==pytest.approx(100*70*8-4*math.pi*3**2*8,rel=1e-8)
    assert s.BoundingBox().xlen==pytest.approx(100)

def test_analytic_flange_volume():
    s=make_part(project('flange').parts[0])
    assert s.Volume()==pytest.approx(math.pi*(50**2-15**2)*8-4*math.pi*3**2*8,rel=1e-8)

def test_parameter_change_rebuilds_geometry():
    before=make_part(project().parts[0]);after=make_part(project(width=120).parts[0])
    assert after.BoundingBox().xlen==pytest.approx(120)
    assert after.Volume()>before.Volume()

@pytest.mark.parametrize('change',[{'thickness':60},{'hole':40},{'radius':40},{'width':float('nan')},{'width':-1}])
def test_invalid_dimensions_rejected(change):
    with pytest.raises(ValidationError):project(**change)

def test_hole_suppression_adds_material():
    assert make_part(project(hole=0).parts[0]).Volume()>make_part(project().parts[0]).Volume()

def test_stack_recomputes_after_parent_change():
    d=project()
    d.instances.append(Instance(id='second',part='p',stack_on='i',gap=3))
    assert shapes_and_locations(d)[1]['second'][2]==pytest.approx(11)
    d.parts[0].params.thickness=12
    assert shapes_and_locations(d)[1]['second'][2]==pytest.approx(15)

def test_cycles_rejected():
    d=project().model_dump()
    d['instances'][0]['stack_on']='second'
    d['instances'].append({'id':'second','part':'p','stack_on':'i'})
    with pytest.raises(ValidationError):Document.model_validate(d)

def test_dangling_part_rejected():
    d=project().model_dump();d['instances'][0]['part']='absent'
    assert client.post('/api/build',json=d).status_code==422

def test_step_roundtrip(tmp_path):
    d=project('bracket')
    r=client.post('/api/export/step',json={'document':d.model_dump(),'part_id':'p'})
    assert r.status_code==200
    assert b'ISO-10303-21' in r.content
    file=tmp_path/'part.step';file.write_bytes(r.content)
    shape=cq.importers.importStep(str(file)).val()
    assert shape.isValid()
    assert shape.Volume()==pytest.approx(make_part(d.parts[0]).Volume(),rel=1e-7)

def test_assembly_step_contains_positioned_solids(tmp_path):
    d=project();d.instances.append(Instance(id='second',part='p',x=150))
    r=client.post('/api/export/step',json={'document':d.model_dump()})
    assert r.status_code==200
    file=tmp_path/'assy.step';file.write_bytes(r.content)
    shape=cq.importers.importStep(str(file)).val()
    assert len(shape.Solids())==2
    assert shape.BoundingBox().xlen==pytest.approx(250,abs=1e-5)

def test_native_extension_never_faked():
    r=client.post('/api/export/sldprt',json={'document':project().model_dump()})
    assert r.status_code==400

def test_svg_valid_and_linked():
    def get(width):
        r=client.post('/api/drawing',json={'document':project(width=width).model_dump(),'part_id':'p'})
        assert r.status_code==200
        ET.fromstring(r.content)
        assert '<ns0:' not in r.text  # Inline HTML SVG must use unprefixed SVG tags.
        assert 'NOT TO SCALE' in r.text
        return r.text
    assert 'X 100.00' in get(100)
    assert 'X 120.00' in get(120)

def test_parser_plan_changes_without_mutating():
    d=project();r=client.post('/api/plan',json={'document':d.model_dump(),'part_id':'p','prompt':'width 12 cm, hole 8'})
    assert r.status_code==200
    data=r.json();assert data['part']['params']['width']==120
    assert d.parts[0].params.width==100
    assert 'not an AI' in data['provider']

def test_impossible_plan_rejected():
    r=client.post('/api/plan',json={'document':project().model_dump(),'part_id':'p','prompt':'hole 80'})
    assert r.status_code==422

def test_inactive_parameter_is_not_proposed():
    r=client.post('/api/plan',json={'document':project('plate').model_dump(),'part_id':'p','prompt':'height 80'})
    assert r.status_code==200 and r.json()['changes']==[]

def test_cross_origin_requests_blocked():
    assert client.post('/api/build',headers={'Origin':'https://untrusted.example'},json=project().model_dump()).status_code==403

def test_mesh_has_valid_triangle_indices():
    r=client.post('/api/build',json=project().model_dump())
    assert r.status_code==200
    p=r.json()['parts'][0]
    assert len(p['triangles'])%3==0 and max(p['triangles'])<len(p['vertices'])//3
