"""Code-side checks on a written question (writer.py): its form, and for code questions the sandbox.

Whether the key is right is decided by the second model's blind answer (writer.py), not here. The sandbox also runs
students' code (grading.py, polyglot.py).
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import config as C
from .schemas import Item
from .taxonomy import JUDGED_FORMATS, LAYERS


def _num(x: Any) -> float | None:
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return float(x)
    m = re.search(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?", str(x or "").replace(",", ""))
    return float(m.group()) if m else None


def format_checks(item: Item) -> list[str]:
    """What is wrong with the item's form (SKILL.md Format rules); empty when nothing is."""
    bad: list[str] = []

    def need(ok: bool, problem: str) -> None:
        if not ok:
            bad.append(problem)

    need(20 <= len(item.stem) <= C.MAX_STEM_CHARS, f"stem is {len(item.stem)} characters (20-{C.MAX_STEM_CHARS})")
    need(all(ly.layer in LAYERS for ly in item.layers), "layers must be L1-L5")
    need(item.expected_time_s <= int(item.cell.get("max_item_time_s") or 10 ** 6), "expected_time_s over budget")
    fmt = item.format
    if fmt.startswith("mcq_"):
        k = int(fmt.split("_")[1])
        correct = [o for o in item.options if o.correct]
        need(len(item.options) == k and len({o.option_id for o in item.options}) == k, f"needs exactly {k} options")
        need(len(correct) == 1, "needs exactly one correct option")
        need(all(o.failed_layer in LAYERS and o.misconception_id for o in item.options if not o.correct),
             "every wrong option needs failed_layer and misconception_id")
        need(all(len(o.text) <= C.MAX_OPTION_CHARS for o in item.options), "an option is too long")
        if len(correct) == 1 and len(item.options) > 1:
            longest = max(len(o.text) for o in item.options if not o.correct)
            need(len(correct[0].text) <= C.MCQ_KEY_LENGTH_RATIO * longest + 5, "the correct option is the longest")
            need(len(correct[0].text) < 4 or correct[0].text.strip().lower() not in item.stem.lower(),
                 "the stem contains the correct option")
    elif fmt in ("numeric", "staged"):
        need(isinstance(item.answer_key, dict) and _num(item.answer_key.get("value")) is not None,
             "answer_key must be {value, unit, tolerance}")
    if fmt == "staged" or (item.bloom_level >= 3 and fmt in ("mcq_4", "numeric")):
        need(2 <= len(item.stages) <= 4 and all(s.answer_key and s.layer in LAYERS for s in item.stages),
             "needs 2-4 stages, each with a layer and an answer_key")
    if fmt == "code":
        need(bool(item.reference_solution) and len(item.unit_tests) >= 3, "needs a reference solution and 3+ tests")
    if fmt in JUDGED_FORMATS:
        need(len(item.rubric) >= (3 if fmt == "short_text" else 4), "too few rubric criteria")
        need(all(r.text and r.layer in LAYERS and r.anchor_pass and r.anchor_fail for r in item.rubric),
             "each criterion needs text, layer and both anchors")
        if fmt == "rubric_task":
            need(math.isclose(sum(r.weight for r in item.rubric), 10, abs_tol=0.01), "rubric weights must sum to 10")
        else:
            need(bool(str(item.answer_key or "").strip()), "short_text needs a model answer")
    return bad


# ---------------------------------------------------------------------------
# Code items: run reference solution against its unit tests (opt-in)
# ---------------------------------------------------------------------------

_RUNNER = r"""
import builtins as _builtins, io as _io, json, math, os as _os, sys
# The security boundary is the OS sandbox around this process (polyglot._isolate). The Python-level and audit-hook
# blocks below only give early, readable refusals: code in the same interpreter can undo them. Expected values are
# never sent in here; the parent compares the returned values.
src = open(sys.argv[1]).read()
tests = json.load(open(sys.argv[2]))
_SAFE_EVAL_BUILTINS = {k: getattr(_builtins, k) for k in (
    "abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list",
    "max", "min", "pow", "range", "round", "set", "sorted", "str", "sum", "tuple", "zip",
)}
def conv(a):
    # tests may pass callables as source strings, e.g. "lambda x: x**2 - 4"
    if isinstance(a, str) and a.strip().startswith("lambda"):
        return eval(a, {"math": math, "__builtins__": _SAFE_EVAL_BUILTINS})
    return a
_prepared_tests = [
    ([conv(a) for a in (t.get("input", []) if isinstance(t.get("input", []), list) else [t.get("input", [])])],
     t.get("expected"))
    for t in tests
]
_stdlib_roots = tuple(dict.fromkeys(
    p for r in (
        _os.path.dirname(_os.path.dirname(json.__file__)),
        _os.path.dirname(_os.__file__),
        getattr(sys, "_stdlib_dir", ""),
    ) if r for p in (_os.path.normpath(_os.path.abspath(r)), _os.path.realpath(r))
))
_normpath = _os.path.normpath
_join = _os.path.join
_isabs = _os.path.isabs
_cwd = _os.getcwd()
_write_flags = getattr(_os, "O_WRONLY", 1) | getattr(_os, "O_RDWR", 2) | getattr(_os, "O_CREAT", 64) | \
    getattr(_os, "O_APPEND", 1024) | getattr(_os, "O_TRUNC", 512)
_blocked_modules = {
    "socket", "_socket", "ssl", "_ssl", "urllib", "urllib.request", "http", "http.client",
    "ftplib", "smtplib", "ctypes", "_ctypes", "multiprocessing", "_posixsubprocess",
    "pathlib", "shutil", "glob", "tempfile", "fileinput", "fnmatch", "fcntl", "mmap",
    "pty", "tty", "termios", "signal", "resource", "sysconfig", "sqlite3",
    "webbrowser", "asyncio", "concurrent", "subprocess",
}
def _is_stdlib_readonly(path, mode_or_flags):
    if not isinstance(path, (str, bytes)):
        return False
    p = path.decode("utf-8", "surrogateescape") if isinstance(path, bytes) else path
    if isinstance(mode_or_flags, int):
        if mode_or_flags & _write_flags:
            return False
    elif isinstance(mode_or_flags, str):
        if any(c in mode_or_flags for c in ("w", "a", "x", "+")):
            return False
    else:
        return False
    ap = _normpath(p if _isabs(p) else _join(_cwd, p))
    return any(ap == r or ap.startswith(r + _os.sep) for r in _stdlib_roots)
def _audit_guard(event, args):
    if event == "open":
        if not _is_stdlib_readonly(args[0], args[1] if len(args) > 1 else args[2]):
            raise PermissionError("file access not allowed in the sandbox")
    elif event == "import":
        mod = str(args[0] or "")
        if mod in _blocked_modules or mod.split(".", 1)[0] in _blocked_modules:
            raise PermissionError("module not allowed in the sandbox")
    elif event in ("os.listdir", "os.scandir", "os.mkdir", "os.rmdir", "os.remove", "os.rename",
                   "os.chmod", "os.chown", "os.symlink", "os.link", "os.truncate", "os.chdir",
                   "os.fchdir", "os.system", "os.posix_spawn", "os.fork", "os.exec",
                   "subprocess.Popen", "socket.connect", "socket.getaddrinfo", "socket.bind",
                   "socket.__new__", "ctypes.dlopen", "ctypes.dlsym", "pty.fork", "fcntl.ioctl",
                   "webbrowser.open"):
        raise PermissionError("not allowed in the sandbox")
def _blocked(*_a, **_k):
    raise PermissionError("not allowed in the sandbox")
import socket as _socket
for _n in ("socket", "create_connection", "getaddrinfo", "socketpair", "fromfd"):
    setattr(_socket, _n, _blocked)
import subprocess as _subprocess
for _n in ("Popen", "run", "call", "check_call", "check_output", "getoutput", "getstatusoutput"):
    setattr(_subprocess, _n, _blocked)
_orig_stat = _os.stat
_orig_lstat = _os.lstat
def _guarded_stat(orig):
    def _fn(path, *a, **k):
        if not isinstance(path, (str, bytes)) or not _is_stdlib_readonly(path, "r"):
            raise PermissionError("not allowed in the sandbox")
        return orig(path, *a, **k)
    return _fn
for _mod in (_os, sys.modules.get("posix")):
    if _mod is None:
        continue
    for _n in ("system", "popen", "fork", "forkpty", "execv", "execve", "execvp", "execvpe", "execl", "execle", "execlp",
               "spawnv", "spawnve", "spawnl", "posix_spawn", "posix_spawnp", "kill", "killpg", "remove", "unlink",
               "rmdir", "removedirs", "rename", "replace", "chmod", "chown", "lchown", "symlink", "link", "utime",
               "truncate", "ftruncate", "chroot", "open", "openat", "listdir", "scandir", "walk", "fwalk",
               "readlink", "chdir", "fchdir", "mkdir", "makedirs", "access", "mknod", "mkfifo"):
        if hasattr(_mod, _n):
            setattr(_mod, _n, _blocked)
    if hasattr(_mod, "stat"):
        setattr(_mod, "stat", _guarded_stat(_orig_stat))
    if hasattr(_mod, "lstat"):
        setattr(_mod, "lstat", _guarded_stat(_orig_lstat))
for _m in _blocked_modules:
    sys.modules[_m] = None
sys.addaudithook(_audit_guard)
def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-3, abs_tol=1e-6)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b
ns = {}
exec(compile(src, "solution", "exec"), ns)
name = sys.argv[3] if len(sys.argv) > 3 else ""
fn =ns.get(name) if name and callable(ns.get(name)) else [v for k, v in ns.items()
                                                        if callable(v) and not k.startswith("_")][-1]
mode = sys.argv[4] if len(sys.argv) > 4 else "check"
def norm(o):
    if isinstance(o, tuple):
        return [norm(x) for x in o]
    if isinstance(o, list):
        return [norm(x) for x in o]
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return str(o)
    return o
res = []
for args, expected in _prepared_tests:
    try:
        out = fn(*args)
        res.append(norm(out) if mode == "compute" else same(norm(out), expected))
    except Exception as e:
        res.append({"error": type(e).__name__} if mode == "compute" else False)
print(json.dumps(res, default=str))
"""


def run_code_tests(item: Item) -> tuple[bool | None, str]:
    """Recompute expected outputs from the reference solution (the LLM's hand-computed values are
    not trusted), then check the reference passes them. Disabled unless ASSESS_ENABLE_CODE_EXEC=1."""
    if not C.ENABLE_CODE_EXEC:
        return None, "code execution disabled (set ASSESS_ENABLE_CODE_EXEC=1 to run unit tests)"
    from .polyglot import sandbox_available
    if not sandbox_available():
        return None, "no OS sandbox on this server, so unit tests were not run"
    fn = function_name(item.stem) or function_name(item.reference_solution)
    outs, err = _run(item.reference_solution, item.unit_tests, fn)
    if outs is None:
        return False, f"reference solution does not run: {err}"
    errors = [o for o in outs if isinstance(o, dict) and "error" in o]
    if errors:
        return False, f"reference raises on {len(errors)}/{len(outs)} tests"
    changed = 0
    for t, o in zip(item.unit_tests, outs):
        if t.get("expected") != o:
            t.setdefault("expected_llm", t.get("expected"))
            t["expected"] = o
            changed += 1
    return True, (f"{len(outs)} tests; expected values recomputed from reference "
                  f"({changed} differed from the LLM's hand-computed values)")


def function_name(src: str) -> str:
    m = re.search(r"def\s+([A-Za-z_]\w*)\s*\(", src or "")
    if m:
        return m.group(1)
    m = re.search(r"`([A-Za-z_]\w*)\s*\(", src or "")  # signature quoted in the stem
    return m.group(1) if m else ""


def _run(source: str, tests: list[dict[str, Any]], fn_name: str) -> tuple[list[Any] | None, str]:
    """Each test's return value (or {"error": ...}) from `source`, run in a separate interpreter inside the OS
    sandbox. Only the inputs go in, so submitted code cannot read the answers it is graded against."""
    from . import polyglot as PG
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.realpath(tmp)
        sol, tf, runner = Path(d, "sol.py"), Path(d, "tests.json"), Path(d, "run.py")
        sol.write_text(source or "")
        tf.write_text(json.dumps([{"input": t.get("input", [])} for t in tests]))
        runner.write_text(_RUNNER)
        try:
            python = os.path.realpath(sys.executable)
            out = PG._exec([python, "-I", "-S", str(runner), str(sol), str(tf), fn_name, "compute"], d, limits=True,
                           ro=(os.path.realpath(sys.base_prefix),))
            lines = out.stdout.strip().splitlines()
            if not lines:
                return None, (out.stderr.strip().splitlines() or ["no output"])[-1][:200]
            res = json.loads(lines[-1])
            if not isinstance(res, list) or len(res) != len(tests):
                return None, "the program's output could not be read"
            return res, ""
        except subprocess.TimeoutExpired:
            return None, "time limit exceeded"
        except Exception as e:
            return None, str(e)[:200]


def _limits() -> None:
    """OS limits for the sandboxed interpreter (POSIX): CPU seconds, memory, file size, open files, no new
    processes. A limit the platform refuses (macOS caps RLIMIT_AS) is skipped; the timeout still applies."""
    import resource
    cpu = int(C.CODE_EXEC_TIMEOUT_S)
    for name, value in (("RLIMIT_CPU", (cpu, cpu + 1)), ("RLIMIT_AS", (C.CODE_EXEC_MEMORY_MB << 20,) * 2),
                        ("RLIMIT_DATA", (C.CODE_EXEC_MEMORY_MB << 20,) * 2), ("RLIMIT_FSIZE", (1 << 20, 1 << 20)),
                        ("RLIMIT_NOFILE", (32, 32)), ("RLIMIT_NPROC", (0, 0)), ("RLIMIT_CORE", (0, 0))):
        lim = getattr(resource, name, None)
        if lim is None:
            continue
        try:
            resource.setrlimit(lim, value)
        except (ValueError, OSError):
            pass


def run_tests(source: str, tests: list[dict[str, Any]], fn_name: str = "") -> tuple[list[bool] | None, str]:
    """Pass/fail per test: `source` runs in the sandbox, the comparison happens here."""
    from .polyglot import same
    outs, err = _run(source, tests, fn_name)
    if outs is None:
        return None, err
    return [not (isinstance(o, dict) and "error" in o) and same(o, t.get("expected")) for o, t in zip(outs, tests)], ""


# ---------------------------------------------------------------------------
# Repeats
# ---------------------------------------------------------------------------

def _shingles(s: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", s.lower())
    return {" ".join(toks[i:i + 3]) for i in range(max(1, len(toks) - 2))}


def jaccard(a: str, b: str) -> float:
    """Word-trigram overlap of two stems: a new question this close to an existing one is a repeat."""
    x, y = _shingles(a), _shingles(b)
    return len(x & y) / len(x | y) if x | y else 0.0
