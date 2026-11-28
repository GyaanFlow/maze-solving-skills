"""Run small model-written calculation programs safely.

Task text comes from the game and the code comes from a model, so both are untrusted. Three layers:
a static check of the syntax tree, a restricted set of builtins and imports, and an audit hook in a separate
process with an empty environment that blocks files, processes and the network.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys

ALLOWED_MODULES = ("math", "statistics", "fractions", "decimal", "itertools", "functools", "collections", "re", "string", "datetime", "calendar",
                   "json", "hashlib", "base64", "binascii", "heapq", "bisect", "csv", "zlib", "textwrap", "unicodedata", "random", "operator", "time")
BLOCKED_NAMES = {"open", "exec", "eval", "compile", "__import__", "getattr", "setattr", "delattr", "globals", "locals", "vars", "input", "breakpoint",
                 "help", "exit", "quit", "memoryview", "super", "type", "object", "dir", "classmethod", "staticmethod", "property"}
BLOCKED_ATTRS = {"sys", "os", "builtins", "modules", "importlib", "subprocess", "socket", "shutil", "pathlib", "io", "open", "system", "popen",
                 "ctypes", "codecs", "types", "inspect", "gc", "signal", "threading", "multiprocessing", "pickle", "marshal", "format_map", "mro"}
MAX_OUTPUT = 20_000

_CHILD = r'''
import sys, sysconfig, builtins
ALLOWED = %r
mods = {name: __import__(name) for name in ALLOWED}
import _strptime, encodings.idna, encodings.utf_8, encodings.latin_1, encodings.ascii
source = sys.stdin.buffer.read().decode("utf-8")
LIB = tuple({p.lower().replace("\\", "/") for p in (sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib"), sys.base_prefix) if p})
def _inside(path):
    return isinstance(path, str) and path.lower().replace("\\", "/").startswith(LIB)
def _hook(event, args):
    if event == "open":
        mode = args[1] if len(args) > 1 else "r"
        if not (_inside(args[0]) and (mode is None or not any(c in str(mode) for c in "wax+"))):
            raise PermissionError("file access is not allowed")
    elif event in ("os.listdir", "os.scandir"):
        if not _inside(args[0] if args else None):
            raise PermissionError("directory access is not allowed")
    elif event.split(".")[0] in ("os", "socket", "subprocess", "ctypes", "winreg", "shutil", "urllib", "http", "ftplib", "smtplib", "webbrowser", "mmap", "msvcrt", "_winapi", "glob", "tempfile", "pty", "signal", "resource", "syslog"):
        raise PermissionError("blocked: " + event)
def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED + ("_strptime",):  # datetime.strptime imports it for itself
        raise ImportError("module not allowed: " + name)
    return __import__(name, globals, locals, fromlist, level)
safe = {k: getattr(builtins, k) for k in dir(builtins) if not k.startswith("_") and k not in %r}
safe["__import__"] = _import
safe["__build_class__"] = builtins.__build_class__
safe["object"] = object
safe["type"] = type
safe["super"] = super
code = compile(source, "<task>", "exec")
sys.addaudithook(_hook)
exec(code, {"__builtins__": safe, "__name__": "__main__"})
''' % (ALLOWED_MODULES, tuple(sorted(BLOCKED_NAMES)))


class Rejected(ValueError):
    pass


def check_code(source: str) -> None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError) as e:
        raise Rejected(f"not valid Python: {e}") from None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_MODULES:
                    raise Rejected(f"import not allowed: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in ALLOWED_MODULES:
                raise Rejected(f"import not allowed: {node.module}")
            for alias in node.names:
                if alias.name == "*" or alias.name.startswith("_") or alias.name in BLOCKED_ATTRS:
                    raise Rejected(f"name not allowed: {alias.name}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in BLOCKED_ATTRS:
                raise Rejected(f"attribute not allowed: {node.attr}")
        elif isinstance(node, ast.Name):
            if node.id.startswith("__") and node.id != "__name__":
                raise Rejected(f"name not allowed: {node.id}")
            if node.id in BLOCKED_NAMES - {"type", "object", "super"}:
                raise Rejected(f"name not allowed: {node.id}")


def run_code(source: str, timeout: float = 10.0) -> tuple[bool, str]:
    """(True, printed output) or (False, why it failed)."""
    try:
        check_code(source)
    except Rejected as e:
        return False, str(e)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "SystemRoot", "WINDIR") if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        done = subprocess.run([sys.executable, "-I", "-S", "-c", _CHILD], input=source.encode("utf-8"), capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return False, "the program took too long"
    except OSError as e:
        return False, f"could not start Python: {e}"
    out = done.stdout.decode("utf-8", "replace")[:MAX_OUTPUT]
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        return False, lines[-1][:300] if lines else f"exit {done.returncode}"
    return True, out.strip()
