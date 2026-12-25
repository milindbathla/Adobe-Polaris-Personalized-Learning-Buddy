"""Compile and lint the UG rulebook (VeriPlan's "verify the rules before using them" step).

Every enabled rule is parsed into an AST and its identifiers are checked against the rulebook's own vocabulary
(parameters, durations, plan facts, course and semester attributes) plus the names the plan model derives. A rule
that does not parse or names something undefined is LINT_ERROR and is never evaluated, so a typo in the rulebook
can never turn into a silent PASS.
"""
from __future__ import annotations

import functools
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .annotations import MESSAGES, REPAIR, REQUIRES
from .dsl import FUNCTIONS, Node, ParseError, free_names, parse

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RULEBOOK = REPO_ROOT / "data" / "ug_rules.json"  # seed source only; runtime reads kb.rule (D35)
THRESHOLDS = REPO_ROOT / "config" / "thresholds.yaml"

# names the plan model provides beyond the rulebook vocabulary
DERIVED_NAMES = {"courses", "semesters", "categories", "total_required_credits", "category_min_credits",
                 "minor_credits", "minor_dept", "english_course", "comprehensive_exam"}

COMPILED, DISABLED, UNFORMALIZED, LINT_ERROR = "COMPILED", "DISABLED", "UNFORMALIZED", "LINT_ERROR"


@dataclass
class CompiledRule:
    id: str
    text: str
    formula: Optional[str]
    hard: bool
    weight: int
    per_instance: bool
    section: str
    source: str
    scope: str
    waivable_by_sugc: bool
    assumptions: list[str]
    status: str
    reason: Optional[str] = None
    ast: Optional[Node] = None
    names: set[str] = field(default_factory=set)
    requires: set[str] = field(default_factory=set)
    repair: Optional[str] = None
    message: Optional[str] = None

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "section": self.section, "source": self.source, "text": self.text,
                "formula": self.formula, "hard": self.hard, "weight": self.weight, "per_instance": self.per_instance,
                "scope": self.scope, "waivable_by_sugc": self.waivable_by_sugc, "status": self.status,
                "reason": self.reason, "requires": sorted(self.requires), "repair": self.repair,
                "assumptions": self.assumptions}


@dataclass
class Rulebook:
    source: str
    vocabulary: dict[str, Any]
    rules: list[CompiledRule]
    sha256: str
    path: str

    @property
    def parameters(self) -> dict[str, Any]:
        return dict(self.vocabulary.get("parameters", {}))

    @property
    def durations(self) -> dict[str, dict[str, int]]:
        return dict(self.vocabulary.get("durations", {}))

    def by_id(self, rule_id: str) -> Optional[CompiledRule]:
        return next((r for r in self.rules if r.id == rule_id), None)

    def active(self) -> list[CompiledRule]:
        return [r for r in self.rules if r.status == COMPILED]

    def lint_report(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for r in self.rules:
            counts[r.status] = counts.get(r.status, 0) + 1
        return {"source": self.source, "sha256": self.sha256, "counts": counts,
                "hard": sum(1 for r in self.active() if r.hard), "soft": sum(1 for r in self.active() if not r.hard),
                "lint_errors": [{"id": r.id, "reason": r.reason} for r in self.rules if r.status == LINT_ERROR]}

    def compiled_artifact(self) -> dict[str, Any]:
        return {"source": self.source, "source_path": self.path, "source_sha256": self.sha256,
                "vocabulary": self.vocabulary, "lint": self.lint_report(),
                "rules": [r.summary() for r in self.rules]}


def lint(rule: CompiledRule, vocab: dict[str, Any]) -> Optional[str]:
    known = (set(vocab.get("parameters", {})) | set(vocab.get("durations", {})) | set(vocab.get("plan_facts", {}))
             | set(vocab.get("plan_fact_defaults", {})) | DERIVED_NAMES)
    attrs = set(vocab.get("course_attributes", [])) | set(vocab.get("semester_attributes", []))
    names, used_attrs, fns = free_names(rule.ast)
    problems = [f"unknown name {n!r}" for n in sorted(names - known)]
    problems += [f"unknown attribute .{a}" for a in sorted(used_attrs - attrs)]
    problems += [f"unknown function {f}()" for f in sorted(fns - FUNCTIONS)]
    if not rule.hard and rule.weight <= 0:
        problems.append("soft rule without a positive weight")
    rule.names = names
    return "; ".join(problems) or None


def compile_rulebook(data: dict[str, Any], sha256: str, path: str) -> Rulebook:
    """Compile and lint one rulebook document (``{source, vocabulary, rules}``), wherever it was read from."""
    vocab = data.get("vocabulary", {})
    rules: list[CompiledRule] = []
    seen: set[str] = set()
    for r in data.get("rules", []):
        meta = r.get("metadata", {}) or {}
        cr = CompiledRule(
            id=r["id"], text=r.get("text", ""), formula=r.get("formula"), hard=bool(r.get("hard", True)),
            weight=int(r.get("weight", 1)), per_instance=bool(r.get("per_instance", False)),
            section=str(meta.get("section", "")), source=r.get("source", ""), scope=meta.get("scope", "plan"),
            waivable_by_sugc=bool(meta.get("waivable_by_sugc", False)), assumptions=list(meta.get("assumptions", [])),
            status=COMPILED, requires=set(REQUIRES.get(r["id"], set())), repair=REPAIR.get(r["id"]),
            message=MESSAGES.get(r["id"]))
        if cr.id in seen:
            cr.status, cr.reason = LINT_ERROR, "duplicate rule id"
        elif not cr.formula:
            cr.status, cr.reason = UNFORMALIZED, r.get("unformalized_reason") or "no formula"
        elif not r.get("enabled", True):
            cr.status, cr.reason = DISABLED, meta.get("disabled_reason") or "disabled in the rulebook"
        else:
            try:
                cr.ast = parse(cr.formula)
                problem = lint(cr, vocab)
                if problem:
                    cr.status, cr.reason = LINT_ERROR, problem
            except ParseError as e:
                cr.status, cr.reason = LINT_ERROR, f"parse error: {e}"
        seen.add(cr.id)
        rules.append(cr)
    return Rulebook(source=str(data.get("source", "")), vocabulary=vocab, rules=rules, sha256=sha256, path=path)


def load_rulebook(path: Optional[Path | str] = None) -> Rulebook:
    """Compile a rulebook *file*: the seed source (``data/ug_rules.json``) for the lint CLI and build checks.
    The engines never read the file at runtime; they use ``cached_rulebook()``, which reads ``kb.rule`` (D35)."""
    p = Path(path) if path else DEFAULT_RULEBOOK
    raw = p.read_bytes()
    return compile_rulebook(json.loads(raw), hashlib.sha256(raw).hexdigest(), str(p))


# ---------------------------------------------------------------- the runtime rulebook: kb.rule (D35)
RULEBOOK_ID = "ug"
DB_PATH = "kb.rule"  # Rulebook.path of a rulebook read from the database


class RulebookUnavailable(RuntimeError):
    """No database to read kb.rule from, or the rulebook has not been loaded (``make reference``)."""


def _rulebook_url() -> str:
    try:
        from backend.app.db.database import kb_database_url  # KB_DATABASE_URL, DATABASE_URL, else the dev Postgres
        return kb_database_url()
    except Exception as e:  # noqa: BLE001
        raise RulebookUnavailable(f"no database for kb.rule (set KB_DATABASE_URL or DATABASE_URL): "
                                  f"{type(e).__name__}: {e}") from e


_FINGERPRINT_SQL = """
SELECT (SELECT count(*) FROM kb.rule WHERE rulebook_id = %(b)s) AS n_rule,
       (SELECT coalesce(sum(version), 0) FROM kb.rule WHERE rulebook_id = %(b)s) AS v_rule,
       (SELECT count(*) FROM kb.rule WHERE rulebook_id = %(b)s AND invalid_at IS NOT NULL) AS x_rule,
       (SELECT count(*) FROM kb.rule_vocabulary WHERE rulebook_id = %(b)s) AS n_voc,
       (SELECT coalesce(sum(version), 0) FROM kb.rule_vocabulary WHERE rulebook_id = %(b)s) AS v_voc,
       (SELECT count(*) FROM kb.rule_vocabulary WHERE rulebook_id = %(b)s AND invalid_at IS NOT NULL) AS x_voc,
       (SELECT coalesce(sum(version), 0) FROM kb.rulebook WHERE rulebook_id = %(b)s) AS v_book
"""


def _connect(url: str):
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(url, row_factory=dict_row, autocommit=True)


def rulebook_document(conn, rulebook_id: str = RULEBOOK_ID) -> dict[str, Any]:
    """The live rows of one rulebook in the document shape the compiler reads (the seed file's shape)."""
    book = conn.execute("SELECT title FROM kb.rulebook WHERE rulebook_id = %s AND invalid_at IS NULL",
                        (rulebook_id,)).fetchone()
    if book is None:
        raise RulebookUnavailable(f"rulebook {rulebook_id!r} is not loaded (run `make reference`)")
    vocab = {r["key"]: r["value"] for r in conn.execute(
        "SELECT key, value FROM kb.rule_vocabulary WHERE rulebook_id = %s AND invalid_at IS NULL ORDER BY ord, key",
        (rulebook_id,)).fetchall()}
    rules = []
    for r in conn.execute(
            "SELECT rule_id, text, formula, hard, weight, per_instance, enabled, unformalized_reason, source, "
            "metadata, extra FROM kb.rule WHERE rulebook_id = %s AND invalid_at IS NULL ORDER BY ord, rule_id",
            (rulebook_id,)).fetchall():
        rules.append({**(r["extra"] or {}), "id": r["rule_id"], "text": r["text"], "formula": r["formula"],
                      "hard": r["hard"], "weight": r["weight"], "per_instance": r["per_instance"],
                      "enabled": r["enabled"], "unformalized_reason": r["unformalized_reason"],
                      "source": r["source"], "metadata": r["metadata"] or {}})
    return {"source": book["title"], "vocabulary": vocab, "rules": rules}


def _compile_doc(doc: dict[str, Any]) -> Rulebook:
    sha = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return compile_rulebook(doc, sha, DB_PATH)


def rulebook_from_db(url: Optional[str] = None, rulebook_id: str = RULEBOOK_ID) -> Rulebook:
    with _connect(url or _rulebook_url()) as c:
        return _compile_doc(rulebook_document(c, rulebook_id))


@functools.lru_cache(maxsize=2)
def _thresholds_at(mtime_ns: int) -> dict[str, Any]:
    import yaml
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8")) or {}


def _refresh_s() -> float:
    try:
        # parsed once per file change: this runs on every replan and the file is 37 KB of YAML (about 60 ms to parse)
        cfg = _thresholds_at(THRESHOLDS.stat().st_mtime_ns)
        return float(((cfg.get("recommender") or {}).get("rulebook") or {}).get("refresh_s", 5))
    except Exception:  # noqa: BLE001  missing file or key: the default
        return 5.0


_CACHE: dict[str, tuple[Any, float, Rulebook]] = {}  # url -> (fingerprint, checked_at, rulebook)


def cached_rulebook() -> Rulebook:
    """The UG rulebook from ``kb.rule``, compiled once per content. Recompiled when a rule row changes (an admin or
    Adminer edit, a re-ingest), checked at most every ``recommender.rulebook.refresh_s`` seconds."""
    url = _rulebook_url()
    now = time.monotonic()
    hit = _CACHE.get(url)
    if hit is not None and now - hit[1] < _refresh_s():
        return hit[2]
    try:
        with _connect(url) as c:
            fp = tuple(c.execute(_FINGERPRINT_SQL, {"b": RULEBOOK_ID}).fetchone().values())
            if hit is not None and hit[0] == fp:
                _CACHE[url] = (fp, now, hit[2])
                return hit[2]
            rb = _compile_doc(rulebook_document(c, RULEBOOK_ID))
    except RulebookUnavailable:
        raise
    except Exception as e:  # noqa: BLE001  unreachable database, or kb.rule missing (migration 0015 not applied)
        raise RulebookUnavailable(f"cannot read kb.rule: {type(e).__name__}: {e}") from e
    _CACHE[url] = (fp, now, rb)
    return rb
