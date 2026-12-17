"""Headless run of the CAD-Automation.html agent loop (same system prompt + tools, exported from the page).

  set OPENROUTER_API_KEY=...   (never stored by this script)
  python agent_harness.py MODEL "PROMPT" OUTDIR [effort]
Policy is "always". ask_user is answered with "skip". Writes transcript.json and captured views to OUTDIR.
"""
import base64, json, os, sys, time, urllib.request

MODEL, PROMPT, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
EFFORT = sys.argv[4] if len(sys.argv) > 4 else "medium"
PROVIDER = os.environ.get("PROVIDER", "openrouter")
KEY = os.environ["NVIDIA_API_KEY" if PROVIDER == "nvidia" else "OPENROUTER_API_KEY"]
TOKEN = os.environ.get("CAD_CONNECTOR_TOKEN", "TEST1234")
HERE = os.path.dirname(os.path.abspath(__file__))
page = json.load(open(os.path.join(HERE, "build", "page_prompt.json"), encoding="utf-8"))
os.makedirs(OUT, exist_ok=True)


def post(url, body, headers, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        return json.load(urllib.request.urlopen(req, timeout=timeout))
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


def connector(path, body=None):
    if body is None:
        req = urllib.request.Request("http://127.0.0.1:8765" + path, headers={"X-Connector-Token": TOKEN})
        return json.load(urllib.request.urlopen(req, timeout=90))
    return post("http://127.0.0.1:8765" + path, body, {"X-Connector-Token": TOKEN}, 330)


messages = [{"role": "user", "content": PROMPT}]
log, t0, shot = [], time.time(), 0
for step in range(80):
    body = {"model": MODEL, "messages": [{"role": "system", "content": page["sys"]}] + messages,
            "tools": page["tools"], "tool_choice": "auto", "max_tokens": 16000, "reasoning": {"effort": EFFORT}}
    if PROVIDER == "nvidia":  # same path as the page: through the connector's /llm relay, retry when busy
        body.pop("reasoning"); body.update(max_tokens=16384, stream=False, reasoning_effort=EFFORT)
        for attempt in range(6):
            r = post("http://127.0.0.1:8765/llm", {"provider": "nvidia", "key": KEY, "payload": body}, {"X-Connector-Token": TOKEN}, 650)
            if r.get("code") not in (503, 429) and r.get("type") != "Overloaded":
                break
            time.sleep(8 * (attempt + 1))
    else:
        r = post("https://openrouter.ai/api/v1/chat/completions", body,
                 {"Authorization": "Bearer " + KEY, "X-Title": "CAD Automation"}, 600)
    if "choices" not in r:
        print("API ERROR", json.dumps(r)[:600]); break
    msg = r["choices"][0]["message"]
    keep = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        keep["tool_calls"] = [{"id": c["id"], "type": "function", "function": c["function"]} for c in msg["tool_calls"]]
    if msg.get("reasoning_details"):
        keep["reasoning_details"] = msg["reasoning_details"]
    messages.append(keep)
    if keep["content"].strip():
        print(f"[{time.time()-t0:5.0f}s] AI:", keep["content"].strip()[:1500])
    if not keep.get("tool_calls"):
        break
    images = []
    for tc in keep["tool_calls"]:
        name, args = tc["function"]["name"], json.loads(tc["function"].get("arguments") or "{}")
        if name == "write_todos":
            res = {"ok": True}
            print(f"[{time.time()-t0:5.0f}s] TODOS:", " | ".join(f"{t['status'][0]}:{t['content']}" for t in args.get("todos", [])))
        elif name == "ask_user":
            res = {"ok": True, "skipped": True, "note": "The user skipped; continue on your best assumption."}
            print("ASK:", args)
        elif name == "execute_in_cad":
            res = connector("/run", {"code": args["code"], "fresh": bool(args.get("fresh")), "timeout": 300})
            status = "ERR " + str(res.get("error"))[:200] if (not res.get("ok") or res.get("error")) else "ok"
            print(f"[{time.time()-t0:5.0f}s] RUN {args.get('purpose')}: {status} ({res.get('seconds')} s)")
        elif name == "get_cad_state":
            res = connector("/state")
            print(f"[{time.time()-t0:5.0f}s] STATE:", json.dumps(res)[:300])
        elif name == "capture_cad_views":
            res = connector("/capture", {"views": args.get("views") or ["isometric"]})
            if res.get("ok"):
                for im in res["images"]:
                    shot += 1
                    open(os.path.join(OUT, f"view{shot:02d}_{im['view']}.png"), "wb").write(base64.b64decode(im["png_base64"]))
                    images.append(im)
                res = {"ok": True, "note": "images follow in the next message"}
            print(f"[{time.time()-t0:5.0f}s] CAPTURE {args.get('views')}: {res.get('ok')}")
        else:
            res = connector("/status")
        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res)[:24000]})
    if images:
        messages.append({"role": "user", "content": [{"type": "text", "text": "Views from capture_cad_views. Compare them with your design."}] +
                         [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + im["png_base64"]}} for im in images]})
        # keep only the latest image message to bound cost
        for m in messages[:-1]:
            if isinstance(m.get("content"), list):
                m["content"] = [p for p in m["content"] if p["type"] == "text"] or "(older images removed)"
    usage = r.get("usage") or {}
    print(f"        tokens in/out {usage.get('prompt_tokens')}/{usage.get('completion_tokens')} cost {usage.get('cost')}")
json.dump([{k: v for k, v in m.items() if k != "reasoning_details"} for m in messages if not isinstance(m.get("content"), list)],
          open(os.path.join(OUT, "transcript.json"), "w"), indent=1)
print(f"DONE in {time.time()-t0:.0f}s, {shot} views captured")
