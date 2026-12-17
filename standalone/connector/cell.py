"""Run one code cell on the connector: python cell.py TOKEN FILE.py"""
import json, sys, urllib.request
code = open(sys.argv[2], encoding="utf-8").read()
req = urllib.request.Request("http://127.0.0.1:8765/run", json.dumps({"code": code}).encode(),
                             {"X-Connector-Token": sys.argv[1], "Content-Type": "application/json"})
r = json.load(urllib.request.urlopen(req, timeout=330))
print(r.get("stdout"), r.get("error") or "", r.get("trace") or "")
