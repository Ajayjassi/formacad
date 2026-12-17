"""Bounded parametric B-Rep modeler. Model units are millimetres throughout."""
from __future__ import annotations
import math
from typing import Literal
import cadquery as cq
from pydantic import BaseModel, ConfigDict, Field, model_validator

from sandbox import run_script

DENSITY = {'Aluminum 6061': 0.0027, 'Steel': 0.00785, 'Stainless steel 304': 0.008, 'Brass': 0.0085,
           'Titanium Ti-6Al-4V': 0.00443, 'ABS': 0.00104, 'PLA': 0.00124, 'Nylon PA12': 0.00101}
MATERIALS = tuple(DENSITY)

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

class Parameters(Strict):
    width: float = Field(100, ge=10, le=1000)
    depth: float = Field(70, ge=10, le=1000)
    height: float = Field(60, ge=5, le=1000)
    thickness: float = Field(8, ge=1, le=100)
    radius: float = Field(4, ge=0, le=100)
    hole: float = Field(6, ge=0, le=100)
    margin: float = Field(14, ge=2, le=400)
    bore: float = Field(30, ge=0, le=800)

class Part(Strict):
    id: str = Field(min_length=1, max_length=60, pattern=r'^[a-zA-Z0-9_-]+$')
    name: str = Field(default='Mounting bracket', min_length=1, max_length=80)
    kind: Literal['bracket', 'plate', 'flange', 'script'] = 'bracket'
    material: Literal[MATERIALS] = 'Aluminum 6061'
    params: Parameters = Field(default_factory=Parameters)
    code: str | None = Field(default=None, max_length=20_000)

    @model_validator(mode='after')
    def geometrically_possible(self):
        if self.kind == 'script':
            if not self.code:
                raise ValueError('A scripted part needs CadQuery code.')
            return self
        p = self.params
        minimum = min(p.width, p.depth) if self.kind != 'flange' else p.width
        if p.thickness >= minimum / 2:
            raise ValueError('Thickness must be less than half the smallest footprint dimension.')
        if self.kind == 'bracket' and p.height <= p.thickness:
            raise ValueError('Bracket height must exceed base thickness.')
        if p.radius >= minimum / 2:
            raise ValueError('Corner radius must be less than half the footprint dimension.')
        if p.hole:
            if p.margin <= p.hole / 2 + 0.5 or p.margin >= minimum / 2 - p.hole / 2 - 0.5:
                raise ValueError('Hole margin leaves insufficient material or overlapping holes.')
            if self.kind != 'flange' and p.margin < p.radius:
                raise ValueError('Hole margin must be at least the corner radius.')
        if self.kind == 'bracket' and p.hole and p.depth - p.margin - p.hole / 2 <= p.thickness:
            raise ValueError('Base holes intersect the upright.')
        if self.kind == 'flange':
            if p.bore >= p.width - 2:
                raise ValueError('Bore must leave at least 1 mm of wall.')
            if p.hole and p.width/2-p.margin-p.hole/2 <= p.bore/2+0.5:
                raise ValueError('Bolt holes intersect the center bore.')
        return self

class Instance(Strict):
    id: str = Field(min_length=1, max_length=60, pattern=r'^[a-zA-Z0-9_-]+$')
    part: str
    x: float = Field(0, ge=-5000, le=5000)
    y: float = Field(0, ge=-5000, le=5000)
    z: float = Field(0, ge=-5000, le=5000)
    angle: float = Field(0, ge=-360, le=360)
    stack_on: str | None = None
    gap: float = Field(0, ge=0, le=1000)

class Document(Strict):
    schema_version: Literal[1] = 1
    name: str = Field('Precision mount', min_length=1, max_length=80)
    parts: list[Part] = Field(min_length=1, max_length=30)
    instances: list[Instance] = Field(min_length=1, max_length=60)

    @model_validator(mode='after')
    def references_valid(self):
        part_ids = [p.id for p in self.parts]
        ids = [i.id for i in self.instances]
        if len(set(part_ids)) != len(part_ids) or len(set(ids)) != len(ids):
            raise ValueError('Part and instance IDs must be unique.')
        for i in self.instances:
            if i.part not in part_ids:
                raise ValueError('Instance refers to a missing part.')
            visited = {i.id}
            node = i
            while node.stack_on:
                if node.stack_on not in ids or node.stack_on in visited:
                    raise ValueError('Stack mates must reference an existing instance without cycles.')
                visited.add(node.stack_on)
                node = next(v for v in self.instances if v.id == node.stack_on)
        return self

def make_part(part: Part) -> cq.Shape:
    if part.kind == 'script':
        return run_script(part.code)
    p = part.params
    w, d, t = p.width, p.depth, p.thickness
    if part.kind == 'flange':
        wp = cq.Workplane('XY').circle(w/2).extrude(t)
        if p.bore:
            wp = wp.cut(cq.Workplane('XY').circle(p.bore/2).extrude(t))
        centers = [(math.cos(a*math.pi/2)*(w/2-p.margin), math.sin(a*math.pi/2)*(w/2-p.margin)) for a in range(4)]
    else:
        wp = cq.Workplane('XY').rect(w, d).extrude(t)
        if p.radius:
            wp = wp.edges('|Z').fillet(p.radius)
        centers = [(sx*(w/2-p.margin), sy*(d/2-p.margin)) for sx in [-1, 1] for sy in [-1, 1]]
        if part.kind == 'bracket':
            # Rounded base plus overlapping upright yields one fused solid.
            upright = cq.Workplane('XY').box(w-2*p.radius, t, p.height, centered=(True, True, False)).translate((0, -d/2+t/2, 0))
            wp = wp.union(upright)
            centers = [(sx*(w/2-p.margin), d/2-p.margin) for sx in [-1, 1]]
    if p.hole:
        for x, y in centers:
            wp = wp.cut(cq.Workplane('XY').center(x,y).circle(p.hole/2).extrude(t))
    result = wp.val()
    if not result.isValid() or len(result.Solids()) != 1 or result.Volume() <= 0:
        raise ValueError('CAD kernel rejected this feature combination. Adjust the parameters.')
    return result

def features(part):
    if part.kind == 'script':
        return [{'name': 'AI-generated CadQuery solid', 'detail': f'{len(part.code.splitlines())} lines of code', 'field': None}]
    p = part.params
    rows = [{'name':'Circle profile' if part.kind=='flange' else 'Rectangle profile', 'detail':f'Ø {p.width:g} mm' if part.kind=='flange' else f'{p.width:g} × {p.depth:g} mm', 'field':'width'},
            {'name':'Base extrusion', 'detail':f'{p.thickness:g} mm', 'field':'thickness'}]
    if part.kind != 'flange' and p.radius:
        rows.append({'name':'Base corner fillets', 'detail':f'R {p.radius:g} mm', 'field':'radius'})
    if part.kind=='bracket':
        rows.append({'name':'Upright extrusion', 'detail':f'{p.height:g} mm', 'field':'height'})
    if part.kind=='flange' and p.bore:
        rows.append({'name':'Center bore', 'detail':f'Ø {p.bore:g} mm · through', 'field':'bore'})
    if p.hole:
        rows.append({'name':'Hole pattern', 'detail':f'{2 if part.kind=="bracket" else 4} × Ø {p.hole:g} mm · through', 'field':'hole'})
    return rows

def shapes_and_locations(doc):
    shapes = {p.id:make_part(p) for p in doc.parts}
    placements = {}
    def resolve(i):
        if i.id in placements:
            return placements[i.id]
        x,y,z,angle = i.x,i.y,i.z,i.angle
        if i.stack_on:
            parent = next(v for v in doc.instances if v.id==i.stack_on)
            px,py,pz,_ = resolve(parent)
            x,y,z = px,py,pz+shapes[parent.part].BoundingBox().zmax-shapes[i.part].BoundingBox().zmin+i.gap
        placements[i.id] = (x,y,z,angle)
        return placements[i.id]
    for i in doc.instances:
        resolve(i)
    return shapes,placements

def mesh(shape):
    vertices, triangles = shape.tessellate(0.12, 0.18)
    return {'vertices':[c for v in vertices for c in v.toTuple()], 'triangles':[v for tri in triangles for v in tri]}

def build(doc):
    shapes, locations = shapes_and_locations(doc)
    densities = DENSITY
    parts = []
    for p in doc.parts:
        s=shapes[p.id]
        b=s.BoundingBox()
        parts.append({'id':p.id, **mesh(s), 'volume':s.Volume(), 'mass':s.Volume()*densities[p.material],
                      'bounds':[b.xlen,b.ylen,b.zlen], 'features':features(p), 'valid':True})
    return {'parts':parts, 'locations':locations, 'kernel':'Open CASCADE / CadQuery', 'units':'mm'}

def assembly(doc):
    shapes, positions = shapes_and_locations(doc)
    assy = cq.Assembly(name='FormaCAD')
    for i in doc.instances:
        x,y,z,a = positions[i.id]
        assy.add(shapes[i.part], name=i.id, loc=cq.Location(cq.Vector(x,y,z), cq.Vector(0,0,1), a))
    return assy
