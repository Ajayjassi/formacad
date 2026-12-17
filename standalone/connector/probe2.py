import json, sys, urllib.request
CODE = r'''
import pythoncom
cad.part(); t = cad.doc.GetTitle; made = [t() if callable(t) else t]
cad.var('W', 100)
with cad.sketch('Top Plane', 'Sk_Base') as s:
    s.rect(0, 0, 100, 60, var_w='W')
cad.extrude(10, 'Base')
eqm = cad.doc.GetEquationMgr
r1 = eqm.SetEquationAndConfigurationOption(0, '"W" = 120mm', 0, None)
cad.doc.EditRebuild3
print('setopt', r1, eqm.Equation(0), cad.mass())
dispid = eqm._oleobj_.GetIDsOfNames('Equation')
eqm._oleobj_.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYPUT, 0, 0, '"W" = 140mm')
cad.doc.EditRebuild3
print('put', eqm.Equation(0), cad.mass())
for t in made: sw.CloseDoc(t)
'''
req = urllib.request.Request("http://127.0.0.1:8765/run", json.dumps({"code": CODE, "fresh": True}).encode(),
                             {"X-Connector-Token": sys.argv[1], "Content-Type": "application/json"})
r = json.load(urllib.request.urlopen(req, timeout=330))
print(r.get("stdout"), r.get("error") or "", r.get("trace") or "")
