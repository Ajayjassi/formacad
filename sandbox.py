"""Runs AI-written CadQuery code in a separate, time-limited Python process.

Security: this is a guard rail, not a security boundary. The AST check and the
restricted builtins block the obvious escapes (imports, dunder access, file and
process APIs), and the child process isolates crashes, hangs and kernel faults
from the server. The code still runs with the user's account privileges, so the
assistant only runs code shown in the conversation, and the server only accepts
requests from this machine.
"""
from __future__ import annotations
import ast
import hashlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

import cadquery as cq

RUNNER = Path(__file__).with_name('sandbox_runner.py')
MAX_CODE = 20_000
TIMEOUT_S = 60
ALLOWED_MODULES = {'cadquery', 'math'}
BANNED_NAMES = {'open', 'exec', 'eval', 'compile', '__import__', 'getattr', 'setattr', 'delattr',
                'globals', 'locals', 'vars', 'input', 'breakpoint', 'memoryview', 'type', 'super',
                'help', 'exit', 'quit', 'os', 'sys', 'subprocess', 'importlib', 'builtins'}
_cache: OrderedDict[str, bytes] = OrderedDict()


class ScriptError(ValueError):
    pass


def check(code: str) -> None:
    if len(code) > MAX_CODE:
        raise ScriptError(f'Script exceeds {MAX_CODE} characters.')
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise ScriptError(f'Syntax error on line {exc.lineno}: {exc.msg}') from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad = [a.name for a in node.names if a.name.split('.')[0] not in ALLOWED_MODULES]
            if bad:
                raise ScriptError(f'Import not allowed: {", ".join(bad)}. Only cadquery and math are available.')
        elif isinstance(node, ast.ImportFrom):
            if (node.module or '').split('.')[0] not in ALLOWED_MODULES or node.level:
                raise ScriptError(f'Import not allowed: {node.module}. Only cadquery and math are available.')
        elif isinstance(node, ast.Attribute) and node.attr.startswith('_'):
            raise ScriptError(f'Access to private attribute "{node.attr}" is not allowed.')
        elif isinstance(node, ast.Name) and (node.id.startswith('__') or node.id in BANNED_NAMES):
            raise ScriptError(f'Name "{node.id}" is not allowed in CAD scripts.')
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            # Scripts share one worker process: assigning attributes could alter cadquery for later scripts.
            raise ScriptError(f'Assigning to attributes (".{node.attr} = ...") is not allowed in CAD scripts.')
        elif isinstance(node, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await)):
            raise ScriptError('Global, nonlocal and async code are not allowed.')


class _Worker:
    """One long-lived runner process, so CadQuery is imported once instead of per script.

    Killed and replaced after a timeout, a crash, or RECYCLE_AFTER scripts.
    """
    RECYCLE_AFTER = 100

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.replies: queue.Queue = queue.Queue()
        self.runs = 0
        self.tmp = tempfile.mkdtemp(prefix='forma-worker-')

    def _start(self):
        env = {k: os.environ[k] for k in ('SYSTEMROOT', 'PATH', 'TEMP', 'TMP', 'USERPROFILE', 'HOMEDRIVE',
                                         'HOMEPATH', 'APPDATA', 'LOCALAPPDATA', 'HOME') if k in os.environ}
        self.proc = subprocess.Popen([sys.executable, '-I', str(RUNNER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, cwd=self.tmp, env=env, bufsize=1,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.replies = queue.Queue()
        stream, replies = self.proc.stdout, self.replies
        threading.Thread(target=lambda: [replies.put(l) for l in stream] + [replies.put(None)], daemon=True).start()
        self.runs = 0
        self._reply(120)  # wait for {"ready": true}: the first CadQuery import is slow

    def _reply(self, timeout):
        try:
            line = self.replies.get(timeout=timeout)
        except queue.Empty:
            self.stop()
            raise ScriptError(f'Script took longer than {TIMEOUT_S} s and was stopped.')
        if line is None:
            self.stop()
            raise ScriptError('The CAD script process crashed; it has been restarted. Simplify the geometry and retry.')
        return json.loads(line)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        self.proc = None

    def run(self, code: str) -> bytes:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None or self.runs >= self.RECYCLE_AFTER:
                self.stop()
                self._start()
            out = Path(self.tmp) / 'result.brep'
            out.unlink(missing_ok=True)
            self.proc.stdin.write(json.dumps({'code': code, 'out': str(out)}) + '\n')
            self.proc.stdin.flush()
            self.runs += 1
            report = self._reply(TIMEOUT_S)
            if not report.get('ok') or not out.exists():
                raise ScriptError(report.get('error') or 'Script produced no geometry.')
            return out.read_bytes()


_worker = _Worker()


def warm_up() -> None:
    """Start the worker in the background so the first AI part does not wait for the CadQuery import."""
    threading.Thread(target=lambda: _worker.run('result = cq.Workplane().box(1, 1, 1)'), daemon=True).start()


def _run(code: str) -> bytes:
    return _worker.run(code)


def run_script(code: str) -> cq.Shape:
    """Return the solid produced by `code`; results are cached by code hash."""
    check(code)
    key = hashlib.sha256(code.encode()).hexdigest()
    data = _cache.get(key)
    if data is None:
        data = _run(code)
        _cache[key] = data
        if len(_cache) > 64:
            _cache.popitem(last=False)
    _cache.move_to_end(key)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'shape.brep'
        path.write_bytes(data)
        shape = cq.Shape.importBrep(str(path))
    if not shape.isValid() or not shape.Solids() or shape.Volume() <= 0:
        raise ScriptError('Script result is not a valid closed solid.')
    return shape
