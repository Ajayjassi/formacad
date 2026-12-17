"""Try variants of the failing calls in a throwaway part. python probe.py TOKEN"""
import json, sys, urllib.request

CODE = r'''
cad.part(); t = cad.doc.GetTitle; made = [t() if callable(t) else t]
cad.var('W', 100)
with cad.sketch('Top Plane', 'Sk_Base') as s:
    s.rect(0, 0, 100, 60, var_w='W')
cad.extrude(10, 'Base')
with cad.sketch('Top Plane', 'Sk_Boss') as s:
    s.circle(0, 0, 30)
cad.extrude(30, 'Boss')
fm = cad.doc.FeatureManager
def tryit(label, fn):
    try:
        r = fn(); print(label, 'OK' if r is not None else 'None')
        return r
    except Exception as e:
        print(label, 'EXC', e)
# --- cut variants
with cad.sketch('Top Plane', 'Sk_H1') as s:
    s.circle(40, 20, 8)
def cutv(sd, flip, dr, t1, t2):
    cad._select_sketch('Sk_H1')
    return fm.FeatureCut4(sd, flip, dr, t1, t2, 0.01, 0.01, False, False, False, False, 0, 0,
        False, False, False, False, False, True, True, True, True, False, 0, 0, False, False)
for v in [(False, False, False, 1, 1), (True, False, True, 0, 0)]:
    f = tryit('cut %s' % (v,), lambda: cutv(*v))
    if f is not None:
        print('  works:', v); break
# --- fillet: select boss circular edges with mark 1
import win32com.client as wc
feat = cad.doc.FeatureByName('Boss')
sm = cad.doc.SelectionManager
sd = sm.CreateSelectData; sd.Mark = 1
cad.doc.ClearSelection2(True)
n = 0
for face in feat.GetFaces:
    for e in wc.Dispatch(face).GetEdges:
        n += bool(wc.Dispatch(e).Select4(True, sd))
print('edges selected', n, sm.GetSelectedObjectCount2(-1))
tryit('fillet3', lambda: fm.FeatureFillet3(195, 0.002, 0, 0, 0, 0, 0, None, None, None, None, None, None, None))
print([f[0] for f in cad.features()][-4:])
# --- variable update
eqm = cad.doc.GetEquationMgr
for i in range(eqm.GetCount):
    print(i, eqm.Equation(i))
try:
    eqm.Delete(0); print('add', eqm.Add2(0, '"W" = 120mm', True)); cad.doc.EditRebuild3
except Exception as e:
    print('upd EXC', e)
print(cad.mass())
for t in made: sw.CloseDoc(t)
'''
req = urllib.request.Request("http://127.0.0.1:8765/run", json.dumps({"code": CODE, "fresh": True}).encode(),
                             {"X-Connector-Token": sys.argv[1], "Content-Type": "application/json"})
r = json.load(urllib.request.urlopen(req, timeout=330))
print(r.get("stdout"), r.get("error") or "", r.get("trace") or "")
