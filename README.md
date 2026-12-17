# FormaCAD

Local parametric CAD app with an AI agent that builds models for you. Describe a part ("a bracket with 4 mounting holes and fillets") and the agent writes CadQuery code, runs it in a sandbox, rebuilds the model, and shows it in a three.js viewer. You can edit parameters, review the agent's changes before applying them, and export STEP, STL and a 2D drawing.

```
Browser (Vite + three.js, src/)  --HTTP-->  FastAPI (server.py, 127.0.0.1:8741)
                                              |- cad.py        document model, features, mass, build (CadQuery / Open CASCADE)
                                              |- sandbox.py    AST allow-list + warm worker process (sandbox_runner.py), 60 s kill, BREP cache
                                              |- agent.py      tool loop: Anthropic (Claude) or local Ollama
```

## Features

- Parts are either declarative features (rectangle/circle profiles, extrusions, holes, fillets) or **script parts**: model-written CadQuery that is validated and run in a separate Python process.
- Instances reference part definitions (assemblies); parameters are bounded and named.
- Agent tools: `get_project`, `create_part`, `update_part`, `set_parameters`, `delete_part`, `place_instance`, `remove_instance`, `rename_project`. Changes happen on a validated working copy, shown as an Apply/Discard card; "apply without review" is opt-in.
- Backends: Anthropic (`claude-opus-5-5`, `claude-sonnet-5-5`, `claude-fable-5-2`) or any local Ollama model, selectable in the UI.
- Materials with densities for mass; STEP/STL export; 2D drawing (SVG) from the model.
- `standalone/`: a single-file HTML AI bot (`CAD-Automation.html`, OpenRouter/NVIDIA keys are pasted by the user, never stored in the repo) and a connector that drives SolidWorks. See `standalone/README.md`.
- `bridge/CONTRACT.md`: specification for a native SolidWorks writer (spec only, not implemented).

## Run

```powershell
.\Setup-FormaCAD.ps1      # creates .venv, installs requirements, builds the UI
.\Start-FormaCAD.ps1      # starts the engine on http://127.0.0.1:8741 and opens the browser
```

For the Claude agent set `ANTHROPIC_API_KEY` in your environment before starting. For Ollama, run `ollama serve` with a model pulled. Dev UI: `npm install && npm run dev`.

## Tests

```powershell
.venv\Scripts\python -m pytest tests -q      # test_cad.py, test_sandbox.py, test_agent.py
```

## Security

The sandbox is defence in depth, not a security boundary: it allows only `cadquery` and `math` imports, blocks underscore attributes, attribute assignment and dangerous builtins, and runs in an isolated child process with a 60 s timeout. Do not expose port 8741 to a network, and review model-written code for untrusted prompts. See [SECURITY.md](SECURITY.md).

## License

MIT, see [LICENSE](LICENSE).
