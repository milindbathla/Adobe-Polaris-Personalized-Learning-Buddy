"""Compile the UG rulebook and write the inspectable artifact.

    python -m recommendation_system.src.rulebook [--rules data/ug_rules.json] [--out data/kb/rules]

Writes ``ug_rulebook.compiled.json`` (every rule with status, data requirements, repair kind and the source hash)
and ``ug_rulebook.lint.md`` (a readable summary). Exits non-zero if any enabled rule fails to compile, so the
rulebook can be checked in CI before any engine loads it. The engines compile the source in-process at load time;
this artifact is for review, agents and change tracking, and is never read back as an input.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .loader import COMPILED, DEFAULT_RULEBOOK, LINT_ERROR, REPO_ROOT, load_rulebook


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rules", default=str(DEFAULT_RULEBOOK))
    ap.add_argument("--out", default=str(REPO_ROOT / "data" / "kb" / "rules"))
    a = ap.parse_args(argv)
    rb = load_rulebook(a.rules)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    art = rb.compiled_artifact()
    try:
        art["source_path"] = str(Path(rb.path).resolve().relative_to(REPO_ROOT))
    except ValueError:
        pass
    (out / "ug_rulebook.compiled.json").write_text(json.dumps(art, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")
    lint = rb.lint_report()
    lines = [f"# UG rulebook: compile report", "", f"Source: {rb.source}  ", f"sha256: `{rb.sha256}`", "",
             "| status | rules |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(lint["counts"].items())]
    lines += ["", f"Active: {lint['hard']} hard, {lint['soft']} soft.", "",
              "| rule | section | hard | weight | needs data | repair |", "|---|---|---|---|---|---|"]
    for r in rb.rules:
        if r.status == COMPILED:
            lines.append(f"| {r.id} | {r.section} | {'yes' if r.hard else 'no'} | {r.weight} | "
                         f"{', '.join(sorted(r.requires)) or '-'} | {r.repair or '-'} |")
    others = [r for r in rb.rules if r.status != COMPILED]
    if others:
        lines += ["", "## Not checked", "", "| rule | status | reason |", "|---|---|---|"]
        lines += [f"| {r.id} | {r.status} | {(r.reason or '').replace('|', '/')} |" for r in others]
    (out / "ug_rulebook.lint.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(lint, indent=2))
    return 1 if any(r.status == LINT_ERROR for r in rb.rules) else 0


if __name__ == "__main__":
    sys.exit(main())
