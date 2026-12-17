"""Generate actual sample deliverables and read them back through the CAD kernel."""
import json
from pathlib import Path
import cadquery as cq
from cad import Document,Part,Parameters,Instance,assembly
from server import ExportRequest,drawing

root=Path(__file__).parent/'samples'
root.mkdir(exist_ok=True)
doc=Document(name='Bracket and base',parts=[
    Part(id='base',name='Base plate',kind='plate',params=Parameters(width=140,depth=100,thickness=10,radius=6,margin=18)),
    Part(id='bracket',name='Mounting bracket',kind='bracket')
],instances=[Instance(id='base_component',part='base'),Instance(id='bracket_component',part='bracket',stack_on='base_component')])
(root/'Bracket-and-base.forma.json').write_text(doc.model_dump_json(indent=2),encoding='utf-8')
assembly(doc).export(str(root/'Bracket-and-base.step'))
sheet=drawing(ExportRequest(document=doc,part_id='bracket'))
(root/'Mounting-bracket-review.svg').write_bytes(sheet.body)
imported=cq.importers.importStep(str(root/'Bracket-and-base.step')).val()
result={'step_reopened':True,'valid':imported.isValid(),'solid_count':len(imported.Solids()),'volume_mm3':imported.Volume(),
        'units':'mm','native_solidworks_verified':False,'drawing_status':'model-review-only'}
(root/'validation.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
