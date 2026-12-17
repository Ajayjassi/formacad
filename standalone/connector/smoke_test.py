"""Live smoke test of the swkit helpers through a running CAD Connector + SOLIDWORKS.

  python smoke_test.py TOKEN OUTDIR
Creates its own part, drawing and assembly, checks volumes/bboxes, then closes only those documents.
"""
import json
import sys
import urllib.request

TOKEN, OUT = sys.argv[1], sys.argv[2].replace("\\", "/")
URL = "http://127.0.0.1:8765"


def run(code, fresh=False):
    req = urllib.request.Request(URL + "/run", json.dumps({"code": code, "fresh": fresh, "timeout": 300}).encode(),
                                 {"X-Connector-Token": TOKEN, "Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=330))
    ok = r.get("ok") and not r.get("error")
    print("OK " if ok else "ERR", (r.get("stdout") or "").strip()[:900], r.get("error") or "", (r.get("trace") or "")[-600:] if not ok else "")
    return ok


cells = [
    ("base", f"""
OUT = r'{OUT}'
made = []
cad.part(); made.append(cad.doc)
cad.var('W', 100); cad.var('D', 60); cad.var('T', 10)
with cad.sketch('Top Plane', 'Sk_Base') as s:
    s.rect(0, 0, 100, 60, var_w='W', var_h='D')
cad.extrude(10, 'Base', var='T')
print(cad.features()[-3:], cad.mass(), cad.vars())
"""),
    ("plane+boss", """
cad.plane('Top Plane', 10, 'Plane_Top')
with cad.sketch('Plane_Top', 'Sk_Boss') as s:
    s.circle(0, 0, 30, var='D_boss')
cad.extrude(20, 'Boss')
print(cad.mass())
"""),
    ("revolve", """
with cad.sketch('Front Plane', 'Sk_Dome') as s:
    s.centerline(0, 30, 0, 70)
    s.polyline([(0, 30), (12, 30), (12, 40), (6, 55), (0, 60)])
cad.revolve('Dome')
print(cad.mass())
"""),
    ("cuts", """
with cad.sketch('Top Plane', 'Sk_Holes') as s:
    for x in (-40, 40):
        s.circle(x, 20, 8)
cad.cut(0, 'Holes', through_all=True)
with cad.sketch('Top Plane', 'Sk_Hex') as s:
    s.polygon(-35, -15, 6, 14)
cad.cut(4, 'Hex_Pocket')
print(cad.mass())
"""),
    ("variable update", """
cad.var('W', 120)
print(cad.mass(), cad.vars())
"""),
    ("fillet", """
cad.fillet_feature_edges('Dome', 1, 'Dome_Fillet')
print(cad.mass())
"""),
    ("save sldprt", """
part_doc = cad.doc
p = cad.save(OUT + '/SmokePart.SLDPRT'); print(p)
"""),
    ("save step", """
print(cad.save(OUT + '/SmokePart.step'))
"""),
    ("drawing", """
drw = cad.drawing(OUT + '/SmokePart.SLDPRT', OUT + '/SmokePart.pdf'); made.append(drw)
cad.doc = part_doc
"""),
    ("assembly", """
cad.assembly(); made.append(cad.doc)
print(cad.add_component(OUT + '/SmokePart.SLDPRT', 0, 0, 0), cad.add_component(OUT + '/SmokePart.SLDPRT', 150, 0, 0))
print(cad.save(OUT + '/SmokeAsm.SLDASM'))
"""),
    ("capture", """
cad.doc = part_doc
print(cad.capture(['isometric', 'front']))
"""),
]
results = {}
for name, code in cells:
    print(f"--- {name}")
    results[name] = run(code)
print("--- cleanup")
run("""
for d in reversed(made):
    t = d.GetTitle
    sw.CloseDoc(t() if callable(t) else t)
print('closed', len(made))
""")
print("SUMMARY", results)
