# CAD Automation: AI agent for SOLIDWORKS

Two files:

- `CAD-Automation.html` is the chat panel. It is one self-contained file, so you can open it from any folder in Chrome or Edge.
- `connector\dist\CAD-Connector.exe` is the local connector. It attaches to the SOLIDWORKS (or Inventor) that is already running on this PC.

You type a request such as "make a Taj Mahal model, 200 x 200 mm base". The agent describes the design, writes a Task Progress plan, and then builds the model step by step in SOLIDWORKS. It names every feature, drives the key sizes with global variables, reviews screenshots of its own work, fixes errors, and saves the part to `Documents\CAD Automation`.

## Start

1. Open SOLIDWORKS.
2. Run `CAD-Connector.exe`. Its window prints the address (`http://127.0.0.1:8765`) and a pairing token. Keep the window open while you work.
3. Open `CAD-Automation.html`. In Settings, paste your OpenRouter API key, the connector address and the token, then press **Test connection**.
4. Type a request. "Ask first" shows each CAD step for approval, "Always allow" runs without asking, and "Read only" only inspects.

Instead of OpenRouter you can pick **NVIDIA** in Settings and paste an `nvapi-…` key from build.nvidia.com, or save it once on the PC as the user environment variable `NVIDIA_API_KEY` and leave the field empty (the page then switches to NVIDIA by itself); the default model is `moonshotai/kimi-k3.1-pro`. NVIDIA's API refuses calls made straight from a web page, so those requests go through CAD Connector (keep it running). The free NVIDIA endpoint is often busy, so the page retries automatically.

The Mode menu (Light / Medium / High / Max) picks the model and how hard it thinks. The defaults are the newest Claude Haiku, Sonnet, Sonnet and Opus on OpenRouter; you can change each one in Settings. Use **+** to attach photos or drawings to model from, or the pen button to **mark up the CAD screen**: it grabs the SOLIDWORKS window so you can circle or point at what you mean, and adds the picture to your message. Files the agent saves during a reply are listed under it ("Files from this reply"). The agent can look up exact SOLIDWORKS API signatures from your installed version, and if you stop it in the middle of a CAD step it tells you to check the model before continuing.

## Security

The connector runs Python code that the AI writes, with your Windows user's rights. It listens only on 127.0.0.1 and refuses requests without the pairing token. Do not share the token, and review steps in "Ask first" mode when you are unsure. API keys are kept only in this browser's local storage. An OpenRouter key is sent only to openrouter.ai; an NVIDIA key goes through your local connector to integrate.api.nvidia.com and nowhere else.

## Options

`CAD-Connector.exe --port 8765 --token MYTOKEN --workdir "D:\CAD"` sets a fixed port, a fixed token, or a different folder for saved files.

## Developer notes

- `connector\cad_connector.py` is the HTTP server. Its endpoints are `/status`, `/state`, `/run`, `/capture`, `/screen` (CAD window grab), `/docs` (SOLIDWORKS API reference from the installed type libraries), `/files` (work-folder files changed since a time) and `/llm` (relays chat requests to NVIDIA only).
- `connector\swkit.py` holds the millimetre-based SOLIDWORKS helpers the agent calls as `cad.*`.
- `connector\smoke_test.py TOKEN OUTDIR` checks every helper against a running SOLIDWORKS. It creates and then closes its own documents.
- `connector\agent_harness.py MODEL "PROMPT" OUTDIR` runs the same agent loop without the page. The key comes from the `OPENROUTER_API_KEY` environment variable, or set `PROVIDER=nvidia` and `NVIDIA_API_KEY` to go through the connector's NVIDIA relay.
- To rebuild the exe: `connector\.venv\Scripts\python -m PyInstaller --onefile --console --name CAD-Connector --distpath connector\dist --workpath connector\build --specpath connector\build --hidden-import win32timezone connector\cad_connector.py`
