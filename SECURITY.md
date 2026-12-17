# Security

- The server binds to `127.0.0.1:8741`. Do not expose it to a network: it runs model-written CadQuery code.
- `sandbox.py` validates code with an AST allow-list and runs it in a separate Python process with restricted builtins and a 60 s kill timeout. It reduces risk but is not a hardened sandbox.
- API keys are read from the environment (`ANTHROPIC_API_KEY`) or pasted into the standalone page at runtime. Never commit keys.

Report issues through a GitHub issue (no secrets in it).
