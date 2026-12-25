"""Run a code answer written in C, C++ or R against a code item's unit tests.

Code items are written once, in Python: a function signature in the stem and JSON unit tests (`input` is the list of
arguments, `expected` the return value). For the other languages the argument and return types are read off the test
values (numbers, strings, booleans, flat lists of numbers or strings), a typed starter is offered to the student, and a
generated harness calls the student's function on each test and prints the results as JSON. The Python grader then
compares them with the same tolerance as the Python sandbox. An item whose tests use other shapes (nested lists,
dicts, lambdas) is offered in Python only.

Sandbox (CLAUDE.md section 2, no outbound calls): all submitted code, Python included, runs under an OS sandbox
(`sandbox-exec` on macOS, `bwrap` on Linux) with no network and no repository or home files, plus rlimits and a
timeout, in an empty temporary directory with an empty environment. With neither present the code is refused.
"""
from __future__ import annotations

import functools
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import config as C

LANGUAGES = ("python", "c", "cpp", "r")
LABELS = {"python": "Python", "c": "C", "cpp": "C++", "r": "R"}

# No network; no reading home directories, other volumes, temp directories, the repository or any .env; reads in the
# run's temp dir (which may sit under one of those) and writes only there. The last matching rule wins.
_MAC_PROFILE = ('(version 1)(allow default)(deny network*)'
                '(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp")'
                ' (subpath "/private/var/folders") (subpath (param "REPO_DIR")))'
                '(allow file-read* (subpath (param "RUN_DIR")))'
                '(deny file-write*)(allow file-write* (subpath (param "RUN_DIR")) (literal "/dev/null"))')
_MAC_DENY_ENV = '(deny file-read* (regex #"/\\.env[^/]*$"))'  # appended last, so no allow above can reopen it
_REPO_DIR = os.path.realpath(Path(__file__).resolve().parent.parent)


def same(a: Any, b: Any) -> bool:
    """The Python runner's comparison: floats to 1e-3 relative, lists element by element, ints equal to floats."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-3, abs_tol=1e-6)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def run_tests(source: str, language: str, stem: str, tests: list[dict[str, Any]]) -> tuple[list[bool] | None, str]:
    """Pass/fail per test for a C, C++ or R answer (the counterpart of validator.run_tests)."""
    outs, err = run(source, language, stem, tests)
    if outs is None:
        return None, err
    return [not (isinstance(o, dict) and "error" in o) and same(o, t.get("expected")) for o, t in zip(outs, tests)], ""


# ---------------------------------------------------------------------------- types from test values

def _kind(v: Any) -> str | None:
    """bool | int | float | str | list[int] | list[float] | list[str] | list[?] (empty) | None (unsupported)."""
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else "float"
    if isinstance(v, str):
        return None if v.strip().startswith("lambda") else "str"
    if isinstance(v, list):
        inner = {_kind(x) for x in v}
        if not inner:
            return "list[?]"
        if inner <= {"int"}:
            return "list[int]"
        if inner <= {"int", "float"}:
            return "list[float]"
        if inner == {"str"}:
            return "list[str]"
    return None


def _merge(a: str | None, b: str | None) -> str | None:
    if a is None or b is None:
        return None
    if a == b:
        return a
    pair = {a, b}
    if pair == {"int", "float"}:
        return "float"
    if pair == {"list[int]", "list[float]"}:
        return "list[float]"
    if "list[?]" in pair and all(k.startswith("list") for k in pair):
        return (pair - {"list[?]"}).pop()
    return None


def signature(stem: str, tests: list[dict[str, Any]]) -> dict[str, Any] | None:
    """{name, params: [(name, kind)], ret: kind} read off the stem's Python signature and the tests; None when a
    value has a shape the other languages can't take."""
    m = re.search(r"def\s+([A-Za-z_]\w*)\s*\(([^)]*)\)", stem or "") or re.search(r"`([A-Za-z_]\w*)\s*\(([^)]*)\)", stem or "")
    if not m or not tests:
        return None
    names = [p.split(":")[0].split("=")[0].strip() for p in m.group(2).split(",") if p.strip()]
    names = [n for n in names if n not in ("self", "*", "/") and not n.startswith("*")]
    kinds: list[str | None] = []
    ret: str | None = None
    for i, t in enumerate(tests):
        args = t.get("input", [])
        args = args if isinstance(args, list) else [args]
        if i == 0:
            kinds = [_kind(a) for a in args]
        elif len(args) != len(kinds):
            return None
        else:
            kinds = [_merge(k, _kind(a)) for k, a in zip(kinds, args)]
        ret = _kind(t.get("expected")) if i == 0 else _merge(ret, _kind(t.get("expected")))
    kinds = ["list[float]" if k == "list[?]" else k for k in kinds]
    ret = "list[float]" if ret == "list[?]" else ret
    if ret is None or any(k is None for k in kinds):
        return None
    if len(names) != len(kinds):
        names = [f"arg{i + 1}" for i in range(len(kinds))]
    return {"name": m.group(1), "params": list(zip(names, kinds)), "ret": ret}


# ---------------------------------------------------------------------------- per-language types and literals

_C = {"bool": "int", "int": "long long", "float": "double", "str": "const char*"}
_CPP = {"bool": "bool", "int": "long long", "float": "double", "str": "std::string",
        "list[int]": "std::vector<long long>", "list[float]": "std::vector<double>", "list[str]": "std::vector<std::string>"}


def _c_params(params: list[tuple[str, str]]) -> str | None:
    out = []
    for n, k in params:
        if k in _C:
            out.append(f"{_C[k]} {n}")
        elif k == "list[int]":
            out += [f"const long long* {n}", f"int {n}_len"]
        elif k == "list[float]":
            out += [f"const double* {n}", f"int {n}_len"]
        else:
            return None
    return ", ".join(out) or "void"


def starters(stem: str, tests: list[dict[str, Any]]) -> dict[str, str]:
    """Starter code per language the item can be answered in (Python always; the others when the types allow)."""
    from .validator import function_name
    out: dict[str, str] = {}
    sig = signature(stem, tests)
    if not sig:
        return out
    name, params, ret = sig["name"], sig["params"], sig["ret"]
    cp = _c_params(params)
    if cp is not None and ret in _C:
        out["c"] = f"#include <stddef.h>\n\n{_C[ret]} {name}({cp}) {{\n    /* your code here */\n    return 0;\n}}\n"
    out["cpp"] = (f"#include <string>\n#include <vector>\n\n{_CPP[ret]} {name}("
                  f"{', '.join(f'{_CPP[k]} {n}' for n, k in params)}) {{\n    // your code here\n    return {{}};\n}}\n")
    out["r"] = f"{name} <- function({', '.join(n for n, _ in params)}) {{\n  # your code here\n}}\n"
    return out if function_name(stem) or name else {}


def _lit_c(v: Any, k: str) -> str:
    if k == "bool":
        return "1" if v else "0"
    if k == "str":
        return json.dumps(v)
    if k == "float":
        return repr(float(v))
    return str(int(v)) + "LL" if k == "int" else str(v)


def _lit_cpp(v: Any, k: str) -> str:
    if k.startswith("list["):
        inner = k[5:-1]
        return f"{_CPP[k]}{{{', '.join(_lit_cpp(x, inner) for x in v)}}}"
    if k == "bool":
        return "true" if v else "false"
    if k == "str":
        return f"std::string({json.dumps(v)})"
    return _lit_c(v, k)


def _lit_r(v: Any, k: str) -> str:
    if k.startswith("list["):
        inner = k[5:-1]
        if not v:
            return {"int": "integer(0)", "float": "numeric(0)", "str": "character(0)"}[inner]
        return f"c({', '.join(_lit_r(x, inner) for x in v)})"
    if k == "bool":
        return "TRUE" if v else "FALSE"
    if k == "str":
        return json.dumps(v)
    if k == "int":
        return f"{int(v)}L"
    return repr(float(v))


# ---------------------------------------------------------------------------- harnesses

_CPP_EMIT = r"""
#include <cmath>
#include <cstdio>
#include <string>
#include <vector>
#include <exception>
static void emit(bool v) { std::printf(v ? "true" : "false"); }
static void emit(long long v) { std::printf("%lld", v); }
static void emit(int v) { std::printf("%d", v); }
static void emit(double v) { if (std::isfinite(v)) std::printf("%.17g", v); else std::printf("\"%s\"", std::isnan(v) ? "nan" : v > 0 ? "inf" : "-inf"); }
static void emit(const std::string& s) {
  std::putchar('"');
  for (unsigned char c : s) { if (c == '"' || c == '\\') std::printf("\\%c", c); else if (c < 0x20) std::printf("\\u%04x", c); else std::putchar(c); }
  std::putchar('"');
}
static void emit(const char* s) { emit(std::string(s ? s : "")); }
template <class T> static void emit(const std::vector<T>& v) {
  std::putchar('['); for (size_t i = 0; i < v.size(); ++i) { if (i) std::putchar(','); emit(v[i]); } std::putchar(']');
}
"""

_C_EMIT = r"""
#include <math.h>
#include <stdio.h>
static void emit_bool(int v) { printf(v ? "true" : "false"); }
static void emit_int(long long v) { printf("%lld", v); }
static void emit_float(double v) { if (isfinite(v)) printf("%.17g", v); else printf("\"%s\"", isnan(v) ? "nan" : v > 0 ? "inf" : "-inf"); }
static void emit_str(const char* s) {
  putchar('"');
  for (const unsigned char* p = (const unsigned char*)(s ? s : ""); *p; ++p) {
    if (*p == '"' || *p == '\\') printf("\\%c", *p); else if (*p < 0x20) printf("\\u%04x", *p); else putchar(*p);
  }
  putchar('"');
}
"""


def _c_harness(sig: dict[str, Any], tests: list[dict[str, Any]]) -> str:
    lines = ["int main(void) {", '  printf("[");']
    for i, t in enumerate(tests):
        args = t.get("input", [])
        args = args if isinstance(args, list) else [args]
        call: list[str] = []
        for j, ((_, k), v) in enumerate(zip(sig["params"], args)):
            if k.startswith("list["):
                ctype = "long long" if k == "list[int]" else "double"
                arr = f"a{i}_{j}"
                vals = ", ".join(_lit_c(x, k[5:-1]) for x in v) or "0"
                lines.append(f"  {ctype} {arr}[] = {{{vals}}};")
                call += [arr, str(len(v))]
            else:
                call.append(_lit_c(v, k))
        if i:
            lines.append('  printf(",");')
        lines.append(f"  emit_{sig['ret']}({sig['name']}({', '.join(call)}));")
    lines += ['  printf("]\\n");', "  return 0;", "}"]
    return "\n".join(lines)


def _cpp_harness(sig: dict[str, Any], tests: list[dict[str, Any]]) -> str:
    lines = ["int main() {", '  std::printf("[");']
    for i, t in enumerate(tests):
        args = t.get("input", [])
        args = args if isinstance(args, list) else [args]
        call = ", ".join(_lit_cpp(v, k) for (_, k), v in zip(sig["params"], args))
        if i:
            lines.append('  std::printf(",");')
        lines.append(f'  try {{ emit({sig["name"]}({call})); }} catch (const std::exception& e) {{ std::printf("{{\\"error\\":\\"exception\\"}}"); }}'
                     f' catch (...) {{ std::printf("{{\\"error\\":\\"exception\\"}}"); }}')
    lines += ['  std::printf("]\\n");', "  return 0;", "}"]
    return "\n".join(lines)


_R_EMIT = r"""
.emit <- function(x) {
  if (is.null(x)) return("null")
  if (is.list(x)) return(paste0("[", paste(vapply(x, .emit, ""), collapse = ","), "]"))
  one <- function(v) {
    if (is.na(v)) return("null")
    if (is.logical(v)) return(if (v) "true" else "false")
    if (is.numeric(v)) return(if (is.finite(v)) sprintf("%.17g", v) else if (is.nan(v)) '"nan"' else if (v > 0) '"inf"' else '"-inf"')
    paste0('"', gsub('(["\\\\])', '\\\\\\1', as.character(v)), '"')
  }
  if (length(x) == 1) return(one(x))
  paste0("[", paste(vapply(as.list(x), one, ""), collapse = ","), "]")
}
"""


def _r_harness(sig: dict[str, Any], tests: list[dict[str, Any]]) -> str:
    calls = []
    for t in tests:
        args = t.get("input", [])
        args = args if isinstance(args, list) else [args]
        call = ", ".join(_lit_r(v, k) for (_, k), v in zip(sig["params"], args))
        calls.append(f'tryCatch(.emit({sig["name"]}({call})), error = function(e) "{{\\"error\\":\\"error\\"}}")')
    return "\n".join([_R_EMIT, f'cat("[", paste(c({", ".join(calls)}), collapse = ","), "]\\n", sep = "")'])


# ---------------------------------------------------------------------------- sandboxed run

_SYSTEM_RO = ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/etc/alternatives", "/etc/ld.so.cache", "/etc/ld.so.conf",
              "/etc/ld.so.conf.d", "/etc/R")


@functools.lru_cache(maxsize=1)
def _bwrap_works() -> bool:
    """bwrap can be installed and still be refused (a container or AppArmor without user namespaces)."""
    if not shutil.which("bwrap"):
        return False
    try:
        return subprocess.run(_bwrap(["/usr/bin/true"]), capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _bwrap(cmd: list[str], run_dir: str | None = None, ro: tuple[str, ...] = ()) -> list[str]:
    """Only the system directories (read-only) and the run directory exist inside; no network, own process ids, so
    neither the repository, home directories, .env nor the server's /proc entries can be reached."""
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    for p in dict.fromkeys((*_SYSTEM_RO, *ro)):
        if os.path.exists(p):
            args += ["--ro-bind", p, p]
    if run_dir is not None:
        rd = os.path.realpath(run_dir)
        args += ["--bind", rd, rd, "--chdir", rd]
    return [*args, "--", *cmd]


def _isolate(cmd: list[str], run_dir: str | None = None, ro: tuple[str, ...] = ()) -> list[str] | None:
    """The command wrapped in an OS sandbox (no network, no repository or home files); None when this host has none,
    and the code is then not run. There is deliberately no `unshare` fallback: a process in its own user namespace
    can unmount whatever was mounted over the secrets."""
    if shutil.which("sandbox-exec"):
        rd = os.path.realpath(run_dir or "/tmp")
        profile = _MAC_PROFILE + "".join(f"(allow file-read* (subpath {json.dumps(p)}))" for p in ro)
        return ["sandbox-exec", "-D", f"RUN_DIR={rd}", "-D", f"REPO_DIR={_REPO_DIR}", "-p", profile + _MAC_DENY_ENV, *cmd]
    if _bwrap_works():
        return _bwrap(cmd, run_dir, ro)
    return None


def sandbox_available() -> bool:
    return _isolate(["true"]) is not None


def available(language: str) -> bool:
    if language == "python":
        return True
    tool = {"c": "cc", "cpp": "c++", "r": "Rscript"}.get(language)
    return bool(tool and shutil.which(tool) and sandbox_available())


def _limits_forking() -> None:
    """The sandbox rlimits, but processes may fork (Rscript starts R through a shell script); the network deny and
    the timeout still hold."""
    import resource
    cpu = int(C.CODE_EXEC_TIMEOUT_S) * 2  # R's start-up takes a second of CPU before the student's code runs
    for name, value in (("RLIMIT_CPU", (cpu, cpu + 1)), ("RLIMIT_DATA", (C.CODE_EXEC_MEMORY_MB << 20,) * 2),
                        ("RLIMIT_FSIZE", (1 << 20, 1 << 20)), ("RLIMIT_CORE", (0, 0))):
        lim = getattr(resource, name, None)
        if lim is None:
            continue
        try:
            resource.setrlimit(lim, value)
        except (ValueError, OSError):
            pass


def _exec(cmd: list[str], cwd: str, limits: bool, fork: bool = False, ro: tuple[str, ...] = ()) -> subprocess.CompletedProcess:
    from .validator import _limits
    mac = bool(shutil.which("sandbox-exec"))
    pre = None
    if limits and not mac:
        # bwrap itself must fork, so the no-new-processes and open-file limits are set inside the sandbox
        if not fork:
            cmd = ["/usr/bin/prlimit", "--nproc=0", "--nofile=32", f"--as={C.CODE_EXEC_MEMORY_MB << 20}", "--", *cmd]
        pre = _limits_forking
    elif limits:
        pre = _limits_forking if fork else _limits
    wrapped = _isolate(cmd, cwd, ro)
    if wrapped is None:
        raise RuntimeError("no OS sandbox on this server, so the code was not run")
    return subprocess.run(wrapped, cwd=cwd, capture_output=True, text=True, timeout=C.CODE_EXEC_TIMEOUT_S * 3,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": cwd, "TMPDIR": cwd,
                               "PYTHONHASHSEED": "0"},
                          preexec_fn=pre if os.name == "posix" else None)


def run(source: str, language: str, stem: str, tests: list[dict[str, Any]]) -> tuple[list[Any] | None, str]:
    """Each test's return value (or {"error": ...}) from the student's C, C++ or R code; (None, reason) when it
    does not compile or run."""
    sig = signature(stem, tests)
    if language not in ("c", "cpp", "r"):
        return None, f"unsupported language {language!r}"
    if not sig or (language == "c" and (_c_params(sig["params"]) is None or sig["ret"] not in _C)):
        return None, f"this question can't be answered in {LABELS[language]}"
    if not available(language):
        return None, f"{LABELS[language]} is not available in this server's sandbox"
    with tempfile.TemporaryDirectory() as d:
        try:
            if language == "r":
                Path(d, "main.R").write_text(f"{source}\n{_r_harness(sig, tests)}\n")
                out = _exec([shutil.which("Rscript") or "Rscript", "--vanilla", "main.R"], d, limits=True, fork=True)
            else:
                cpp = language == "cpp"
                main = Path(d, "main.cpp" if cpp else "main.c")
                main.write_text((_CPP_EMIT if cpp else _C_EMIT) + "\n" + source + "\n"
                                + (_cpp_harness(sig, tests) if cpp else _c_harness(sig, tests)) + "\n")
                compiler = shutil.which("c++" if cpp else "cc") or ("c++" if cpp else "cc")
                build = _exec([compiler, *(["-std=c++17"] if cpp else ["-std=c11"]), "-O1", "-w", "-o", "prog", main.name, "-lm"],
                              d, limits=False)  # the compiler forks its linker; the program itself runs limited
                if build.returncode != 0:
                    err = next((ln for ln in build.stderr.splitlines() if "error" in ln), "compile error")
                    return None, "compile error: " + err.split("error:", 1)[-1].strip()[:180]
                out = _exec(["./prog"], d, limits=True)
            line = (out.stdout.strip().splitlines() or [""])[-1]
            if not line.startswith("["):
                if out.returncode < 0:
                    return None, "stopped: time or memory limit exceeded"
                return None, (out.stderr.strip().splitlines() or ["the program printed nothing"])[-1][:200]
            res = json.loads(line)
            # R returns length-1 vectors for one-element lists; read them back as lists where a list is expected
            if language == "r":
                res = [[r] if isinstance(t.get("expected"), list) and not isinstance(r, (list, dict)) else r
                       for r, t in zip(res, tests)]
                res = [[] if isinstance(t.get("expected"), list) and r is None else r for r, t in zip(res, tests)]
            return res, ""
        except subprocess.TimeoutExpired:
            return None, "time limit exceeded"
        except Exception as e:  # noqa: BLE001 - reported to the student as the run's error
            return None, str(e)[:200]
