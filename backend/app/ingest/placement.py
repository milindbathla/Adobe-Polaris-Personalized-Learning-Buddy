"""The placement_insights KB partition ("Placement Insights Ingestion Tables, Schema and Use in the Learning
Buddy.md").

    python -m backend.app.ingest.placement build            # source .md + annotations -> the eight seed CSVs
    python -m backend.app.ingest.placement build --check    # fail if the committed CSVs are stale
    python -m backend.app.ingest.placement load             # CSVs -> Postgres (one ingest run)
    python -m backend.app.ingest.placement load --dry-run

Two steps, so the reviewed CSVs are the seed (CLAUDE.md section 3: repository CSV is seed input only):

* ``build`` parses the placement cell's document (``data/raw/placement_insights.md``) into tracks and sentences
  and joins the hand-assigned layer in ``data/seed/placement_insights/annotations.json`` (skills, rounds,
  companies, resources). It refuses to write if a sentence is not verbatim in the source, a skill tag is outside
  the vocabulary, or a track / resource / override reference dangles.
* ``load`` validates the CSVs with the Pydantic models below and upserts them by natural key: ``track_id`` for
  tracks, ``text_hash`` for sentences (``insight_id`` is a display id that shifts when the source is reordered).
  A sentence missing from a new export gets ``invalid_at``, so old citations still resolve. References to KB skills
  and goal profiles that do not exist yet are stored and reported as ``pending_reference`` (CLAUDE.md 9.1).

The source labels its citation lines with the office's own name; nothing we write carries it (CLAUDE.md section
2): the partition is labelled ``placement_cell``.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError, field_validator

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

REPO = Path(__file__).resolve().parents[3]
SEED_DIR = REPO / "data" / "seed" / "placement_insights"
ANNOTATIONS = SEED_DIR / "annotations.json"
PARTITION = "placement_insights"
SOURCE_TYPE = "institute"   # CLAUDE.md 9.2 enum; the finer label "placement_cell" is the track's `source` column
SEP = "|"                   # multi-valued CSV cells

Kind = Literal["interview_evidence", "prep_advice", "practice_drill", "resource_mention"]
Claim = Literal["single_account", "multiple_accounts", "synthesised_advice"]
SourceStatus = Literal["direct", "shared_block", "missing"]
RoundType = Literal["online_assessment", "coding_dsa_interview", "technical_core_interview",
                    "implementation_debugging", "design_round", "case_interview", "guesstimate", "group_discussion",
                    "take_home_or_deck", "portfolio_review", "dataset_presentation", "live_demo", "puzzles",
                    "aptitude_test", "project_or_thesis_deep_dive", "hr_behavioral"]
TRACK_ID = r"^[A-Z]{2,4}-\d{2}$"
SOURCE_ID = r"^((P|I)\d{2}|POST)-\d{3}$"
# tracks that are general advice and legitimately name no skill (design doc, quality checks)
NO_CORE_SKILL_OK = {"ALL-02", "ALL-03"}


# ====================================================================== contracts (one per CSV)
class _Row(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": False}

    @field_validator("*", mode="before")
    @classmethod
    def _split_lists(cls, v: Any, info: Any) -> Any:
        f = cls.model_fields[info.field_name]
        if isinstance(v, str) and getattr(f.annotation, "__origin__", None) is list:
            return [x for x in v.split(SEP) if x != ""]
        return v


class RoleFamily(_Row):
    family_id: str = Field(pattern=r"^[A-Z]{2,4}$")
    family_name: str = Field(min_length=1)
    order: int = Field(ge=1)


class RoleTrack(_Row):
    track_id: str = Field(pattern=TRACK_ID)
    family_id: str
    track_name: str = Field(min_length=1)
    example_roles: str = ""                     # verbatim from the source
    example_companies: list[str] = []
    core_skills: list[str] = []                 # mirrors track_skills.csv; checked, not stored twice
    supporting_skills: list[str] = []
    round_types: list[RoundType] = []           # mirrors track_round_types.csv
    source_ids: list[str] = []
    source_status: SourceStatus
    recruiting_cycles: list[str] = []
    goal_profile_ids: list[str] = []
    source: str = "placement_cell"
    as_of: str = ""


class TrackInsight(_Row):
    insight_id: str = Field(pattern=r"^[A-Z]{2,4}-\d{2}-\d{3}$")
    text_hash: str = Field(pattern=r"^[0-9a-f]{12}$")
    track_id: str
    bullet_index: int = Field(ge=1)
    bullet_lead: str = ""
    kind: Kind
    claim_strength: Claim
    companies: list[str] = []
    text: str = Field(min_length=1)
    source_ids: list[str] = []
    source_status: SourceStatus


class TrackSkill(_Row):
    track_id: str
    skill_tag: str
    emphasis: Literal["core", "supporting"]


class SkillVocab(_Row):
    skill_tag: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    domain: str = Field(min_length=1)
    label: str = Field(min_length=1)
    skill_kind: Literal["course", "interview"] = "course"   # interview skills map to mocks, never to courses
    kb_skill_id: str = ""


class TrackRound(_Row):
    track_id: str
    round_type: RoundType


class Resource(_Row):
    resource_id: str = Field(pattern=r"^R\d{2}$")
    name: str = Field(min_length=1)
    match_text: str = Field(min_length=1)
    resource_type: str = Field(min_length=1)
    track_id: str
    url: str = ""        # blank until someone checks it: chat-only, never placed in a plan
    licence: str = ""


class Source(_Row):
    source_id: str = Field(pattern=SOURCE_ID)
    prefix: Literal["P", "I", "POST"]
    recruiting_cycle: str = ""
    track_ids: list[str] = []


# file -> (model, columns in order)
CSVS: dict[str, type[_Row]] = {
    "role_families.csv": RoleFamily, "role_tracks.csv": RoleTrack, "track_insights.csv": TrackInsight,
    "track_skills.csv": TrackSkill, "skill_vocab.csv": SkillVocab, "track_round_types.csv": TrackRound,
    "resources.csv": Resource, "sources.csv": Source,
}


def text_hash(track_id: str, text: str) -> str:
    return hashlib.sha1(f"{track_id}\n{text}".encode("utf-8")).hexdigest()[:12]


# ====================================================================== parsing the source
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!&|<>])")
_FAMILY = re.compile(r"^\d+\.\s*#\s*\*\*(.+?)\*\*\s*$")
_TRACK = re.compile(r"^#{1,2}\s*\*\*(.+?)\*\*\s*$")      # one track uses a top-level heading in the source
_EXAMPLES = re.compile(r"^\*\*Company and role examples?\*\*\s*·\s*(.+?)\s*$")
_SOURCES = re.compile(r"^\*\*\w+ sources\*\*\s*(.+?)\s*$")
_BULLET = re.compile(r"^·\s*(.*?)\s*$")
_LEAD = re.compile(r"^\*\*(.+?)\*\*\s*")
_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"])")
# abbreviations whose ". " is not a sentence end
_NO_SPLIT = ("D. E. Shaw", "J.P. Morgan")
_GUARD = "⁣"


def unescape(s: str) -> str:
    return _MD_ESCAPE.sub(r"\1", s)


def sentences(text: str) -> list[str]:
    for a in _NO_SPLIT:
        text = text.replace(a, a.replace(" ", _GUARD))
    return [s.replace(_GUARD, " ").strip() for s in _SENT_END.split(text) if s.strip()]


@dataclass
class ParsedTrack:
    track_id: str
    family_id: str
    track_name: str
    example_roles: str = ""
    source_ids: list[str] = field(default_factory=list)
    bullets: list[tuple[str, str]] = field(default_factory=list)   # (lead, body)


def parse_source(md: str, family_ids: list[str]) -> tuple[list[tuple[str, str]], list[ParsedTrack]]:
    """Families (id, name) and tracks, in source order."""
    families: list[tuple[str, str]] = []
    tracks: list[ParsedTrack] = []
    per_family: dict[str, int] = defaultdict(int)
    for raw in md.splitlines():
        line = unescape(raw).strip()
        if not line or line == "#":
            continue
        if m := _FAMILY.match(line):
            if len(families) >= len(family_ids):
                raise ValueError(f"more role families in the source than in annotations: {m[1]!r}")
            families.append((family_ids[len(families)], m[1].strip()))
            continue
        if m := _TRACK.match(line):
            if not families:
                continue                            # the document title
            fid = families[-1][0]
            per_family[fid] += 1
            tracks.append(ParsedTrack(f"{fid}-{per_family[fid]:02d}", fid, m[1].strip()))
            continue
        if not tracks:
            continue
        t = tracks[-1]
        if m := _EXAMPLES.match(line):
            t.example_roles = m[1]
        elif m := _SOURCES.match(line):
            t.source_ids = [s.strip() for s in m[1].split(",") if s.strip()]
        elif m := _BULLET.match(line):
            body = m[1]
            lead = ""
            if lm := _LEAD.match(body):
                lead, body = lm[1].strip(), body[lm.end():]
            t.bullets.append((lead, body.strip()))
        else:
            t.bullets.append(("", line))           # a plain paragraph (the cross-role tracks)
    return families, tracks


# ====================================================================== classification rules
# Wording rules from the design doc. They are a first pass; corrections go in annotations' insight_overrides.
# A drill must stand on its own as a plan item, so follow-on sentences ("State stakeholders, ...") stay advice.
_DRILL = re.compile(r"\bmocks?\b|^(Simulate|Drill|Derive|Draw|Sketch|Upsolve|Alternate|Solve|Predict|Pick (a|one)|"
                    r"Use a (timed|small)|Build a mixed|Run a|In a practice|A practice task|One practice case|"
                    r"Practice (a|an|one|giving|switching|selecting|explaining|breaking|describing|reading|defending|"
                    r"implementing|drawing))\b")
_EVIDENCE = re.compile(r"\b(account|accounts|report|reports|reported)\b", re.I)
_ADVICE_START = re.compile(r"^(For|Prepare|Use|If|Ask|Check|Verify|Treat|Keep|Bring|Explain|Practice|In a)\b")
# several accounts: a plural noun ("IMC's accounts", "KBR reports describe"), not the verb ("an account reports")
_MULTIPLE = re.compile(r"\baccounts\b|(?<!account )\breports\b|^Two\b", re.I)


class Companies:
    def __init__(self, canonical: list[str], aliases: dict[str, str]):
        names = {c: c for c in canonical}
        names.update(aliases)
        self._pats = [(re.compile(rf"(?<!\w){re.escape(n)}(?!\w)"), c)
                      for n, c in sorted(names.items(), key=lambda x: -len(x[0]))]

    def find(self, text: str) -> list[str]:
        hits: list[tuple[int, str]] = []
        for pat, canon in self._pats:          # longest name first; a matched span is masked
            for m in pat.finditer(text):
                hits.append((m.start(), canon))
                text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]
        out: list[str] = []
        for _, c in sorted(hits):
            if c not in out:
                out.append(c)
        return out


def classify(text: str, companies: list[str], resource_texts: list[str]) -> tuple[str, str]:
    if any(r in text for r in resource_texts):
        return "resource_mention", "synthesised_advice"
    # evidence before drills: "Accounts mention ... mocks ..." reports what happened, it is not an exercise
    if (companies or _EVIDENCE.search(text)) and not _ADVICE_START.match(text):
        return "interview_evidence", "multiple_accounts" if _MULTIPLE.search(text) else "single_account"
    if _DRILL.search(text):
        return "practice_drill", "synthesised_advice"
    return "prep_advice", "synthesised_advice"


# ====================================================================== build: source + annotations -> CSV rows
class BuildError(ValueError):
    pass


def build_rows(md: str, ann: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    errors: list[str] = []
    fam_ids = [f["family_id"] for f in ann["families"]]
    families, parsed = parse_source(md, fam_ids)
    if len(families) != len(fam_ids):
        errors.append(f"source has {len(families)} role families, annotations {len(fam_ids)}")
    ann_tracks = {t["track_id"]: t for t in ann["tracks"]}
    got_ids = [t.track_id for t in parsed]
    for tid in sorted(set(got_ids) ^ set(ann_tracks)):
        errors.append(f"track {tid} is in {'the source' if tid in got_ids else 'annotations'} only")
    vocab = {v["skill_tag"]: v for v in ann["skill_vocab"]}
    resources = ann["resources"]
    flat = unescape(md)
    # shared blocks: the codes printed under one track cover several
    inherited: dict[str, str] = {}
    for owner, members in ann.get("shared_source_blocks", {}).items():
        for m in members:
            inherited[m] = owner
    codes = {t.track_id: t.source_ids for t in parsed}
    canonical = [c for t in ann["tracks"] for c in t["example_companies"]]
    comp = Companies(canonical, ann.get("company_aliases", {}))
    overrides = list(ann.get("insight_overrides", []))
    used_override: set[int] = set()

    rows: dict[str, list[dict[str, Any]]] = {f: [] for f in CSVS}
    fam_order = {f["family_id"]: f["order"] for f in ann["families"]}
    for fid, name in families:
        rows["role_families.csv"].append({"family_id": fid, "family_name": name, "order": fam_order[fid]})
    src_tracks: dict[str, list[str]] = defaultdict(list)
    for t in parsed:
        a = ann_tracks.get(t.track_id)
        if a is None:
            continue
        if a["track_name"] != t.track_name:
            errors.append(f"{t.track_id}: annotations name {a['track_name']!r}, source {t.track_name!r}")
        for s in a["core_skills"] + a["supporting_skills"]:
            if s not in vocab:
                errors.append(f"{t.track_id}: skill tag {s!r} is not in the vocabulary")
        if len(set(a["core_skills"] + a["supporting_skills"])) != len(a["core_skills"] + a["supporting_skills"]):
            errors.append(f"{t.track_id}: a skill tag is listed twice")
        if t.track_id in inherited and inherited[t.track_id] != t.track_id:
            if t.source_ids:
                errors.append(f"{t.track_id}: has its own source codes but is in a shared block")
            sids, status = codes.get(inherited[t.track_id], []), "shared_block"
        elif t.track_id in inherited:
            sids, status = t.source_ids, "shared_block"
        else:
            sids, status = t.source_ids, ("direct" if t.source_ids else "missing")
        for s in sids:
            if not re.match(SOURCE_ID, s):
                errors.append(f"{t.track_id}: malformed source code {s!r}")
            if t.track_id not in src_tracks[s]:
                src_tracks[s].append(t.track_id)
        cycles = sorted({_cycle(s) for s in sids} - {""})
        rows["role_tracks.csv"].append({
            "track_id": t.track_id, "family_id": t.family_id, "track_name": t.track_name,
            "example_roles": t.example_roles, "example_companies": a["example_companies"],
            "core_skills": a["core_skills"], "supporting_skills": a["supporting_skills"],
            "round_types": a["round_types"], "source_ids": sids, "source_status": status,
            "recruiting_cycles": cycles, "goal_profile_ids": a.get("goal_profile_ids", []),
            "source": ann.get("source_label", "placement_cell"), "as_of": ann.get("as_of", "")})
        for emph in ("core", "supporting"):
            for s in a[f"{emph}_skills"]:
                rows["track_skills.csv"].append({"track_id": t.track_id, "skill_tag": s, "emphasis": emph})
        for r in a["round_types"]:
            rows["track_round_types.csv"].append({"track_id": t.track_id, "round_type": r})
        n = 0
        res_texts = [r["match_text"] for r in resources]
        for bi, (lead, body) in enumerate(t.bullets, start=1):
            for s in sentences(body):
                n += 1
                if s not in flat:
                    errors.append(f"{t.track_id}: sentence not verbatim in the source: {s[:60]!r}")
                cs = comp.find(s)
                kind, claim = classify(s, cs, res_texts)
                for i, o in enumerate(overrides):
                    if o["track_id"] == t.track_id and s.startswith(o["starts_with"]):
                        kind, claim = o.get("kind", kind), o.get("claim_strength", claim)
                        used_override.add(i)
                rows["track_insights.csv"].append({
                    "insight_id": f"{t.track_id}-{n:03d}", "text_hash": text_hash(t.track_id, s),
                    "track_id": t.track_id, "bullet_index": bi, "bullet_lead": lead, "kind": kind,
                    "claim_strength": claim, "companies": cs, "text": s, "source_ids": sids,
                    "source_status": status})
    for i, o in enumerate(overrides):
        if i not in used_override:
            errors.append(f"insight override matches no sentence: {o}")
    hashes = [r["text_hash"] for r in rows["track_insights.csv"]]
    if len(hashes) != len(set(hashes)):
        errors.append("two sentences in one track are identical (text_hash collision)")
    for v in ann["skill_vocab"]:
        rows["skill_vocab.csv"].append({k: v.get(k, "") for k in SkillVocab.model_fields})
    for r in resources:
        if r["track_id"] not in ann_tracks:
            errors.append(f"resource {r['resource_id']}: unknown track {r['track_id']}")
        if r["match_text"] not in flat:
            errors.append(f"resource {r['resource_id']}: match_text {r['match_text']!r} not in the source")
        rows["resources.csv"].append({k: r.get(k, "") for k in Resource.model_fields})
    for sid in sorted(src_tracks, key=_source_sort):
        rows["sources.csv"].append({"source_id": sid, "prefix": sid.split("-")[0].rstrip("0123456789"),
                                    "recruiting_cycle": _cycle(sid), "track_ids": src_tracks[sid]})
    for rs in rows.values():
        for r in rs:
            for k, v in r.items():
                if isinstance(v, list) and any(SEP in str(x) for x in v):
                    errors.append(f"value in {k} contains the list separator {SEP!r}: {v}")
    if errors:
        raise BuildError("refusing to write the placement CSVs:\n  " + "\n  ".join(errors))
    return rows


def _cycle(source_id: str) -> str:
    """P25-100 -> 2025. POST codes carry no year (assumed meaning; design doc, open items)."""
    m = re.match(r"^[PI](\d{2})-", source_id)
    return f"20{m[1]}" if m else ""


def _source_sort(sid: str) -> tuple[int, str]:
    return ({"P": 0, "I": 1}.get(sid[0], 2) if not sid.startswith("POST") else 2, sid)


def to_csv(model: type[_Row], rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    cols = list(model.model_fields)
    w.writerow(cols)
    for r in rows:
        w.writerow([SEP.join(map(str, r[c])) if isinstance(r[c], list) else r[c] for c in cols])
    return buf.getvalue()


def build(ann_path: Path = ANNOTATIONS, out_dir: Path = SEED_DIR, check: bool = False) -> dict[str, Any]:
    ann = json.loads(ann_path.read_text(encoding="utf-8"))
    md = (REPO / ann["source"]).read_text(encoding="utf-8")
    rows = build_rows(md, ann)
    stale = []
    for fname, model in CSVS.items():
        text = to_csv(model, rows[fname])
        p = out_dir / fname
        if check:
            if not p.exists() or p.read_text(encoding="utf-8") != text:
                stale.append(fname)
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="")
    return {"counts": {f: len(r) for f, r in rows.items()}, "stale": stale, "rows": rows}


# ====================================================================== load: CSVs -> Postgres
S, J = "scalar", "jsonb"


def _ent(table: str, key: str, **cols: str) -> Entity:
    return Entity(table, BaseModel, key, dict(cols))


FAMILY = _ent("kb.placement_role_family", "family_id", family_name=S)
TRACK = _ent("kb.placement_role_track", "track_id", family_id=S, track_name=S, example_roles=S,
             example_companies=J, source_ids=J, source_status=S, recruiting_cycles=J, goal_profile_ids=J,
             source=S, as_of=S)
INSIGHT = _ent("kb.placement_track_insight", "text_hash", insight_id=S, track_id=S, bullet_index=S, bullet_lead=S,
               kind=S, claim_strength=S, companies=J, text=S, source_ids=J, source_status=S)
TRACK_SKILL = _ent("kb.placement_track_skill", "track_id,skill_tag", emphasis=S)
VOCAB = _ent("kb.placement_skill_vocab", "skill_tag", domain=S, label=S, skill_kind=S, kb_skill_id=S)
ROUND = _ent("kb.placement_track_round", "track_id,round_type")
RESOURCE = _ent("kb.placement_resource", "resource_id", name=S, match_text=S, resource_type=S, track_id=S, url=S,
                licence=S)
SOURCE = _ent("kb.placement_source", "source_id", prefix=S, recruiting_cycle=S, track_ids=J)
TABLE_OF = {"role_families.csv": FAMILY, "role_tracks.csv": TRACK, "track_insights.csv": INSIGHT,
            "track_skills.csv": TRACK_SKILL, "skill_vocab.csv": VOCAB, "track_round_types.csv": ROUND,
            "resources.csv": RESOURCE, "sources.csv": SOURCE}


def read_csvs(seed_dir: Path) -> tuple[dict[str, list[tuple[int, _Row]]], list[dict[str, Any]]]:
    """Parsed rows per file (with their CSV line numbers) and rejects for rows that fail their contract."""
    out: dict[str, list[tuple[int, _Row]]] = {}
    rejects: list[dict[str, Any]] = []
    for fname, model in CSVS.items():
        p = seed_dir / fname
        out[fname] = []
        if not p.exists():
            rejects.append({"row": None, "key": fname, "reason": f"missing seed file {_rel(p)}"})
            continue
        with p.open(encoding="utf-8", newline="") as f:
            for i, rec in enumerate(csv.DictReader(f), start=2):
                try:
                    out[fname].append((i, model.model_validate(rec)))
                except ValidationError as e:
                    msg = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
                    rejects.append({"row": i, "key": f"{fname}", "reason": msg})
    return out, rejects


def check_rows(parsed: dict[str, list[tuple[int, _Row]]], kb_skills: set[str], goal_profiles: set[str]
               ) -> tuple[dict[str, list[_Row]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Reference checks. Returns accepted rows, rejects (row not loaded) and warnings (row loaded)."""
    rej: list[dict[str, Any]] = []
    warn: list[dict[str, Any]] = []

    def reject(f: str, line: int, why: str) -> None:
        rej.append({"row": line, "key": f, "reason": why})

    def note(key: str, why: str) -> None:
        warn.append({"row": None, "key": key, "reason": why})

    fams = {r.family_id for _, r in parsed["role_families.csv"]}
    ok: dict[str, list[_Row]] = {f: [] for f in CSVS}
    ok["role_families.csv"] = [r for _, r in parsed["role_families.csv"]]
    for line, r in parsed["role_tracks.csv"]:
        if r.family_id not in fams:
            reject("role_tracks.csv", line, f"{r.track_id}: unknown family {r.family_id}")
        else:
            ok["role_tracks.csv"].append(r)
    tracks = {r.track_id: r for r in ok["role_tracks.csv"]}
    vocab = {r.skill_tag: r for _, r in parsed["skill_vocab.csv"]}
    ok["skill_vocab.csv"] = list(vocab.values())

    def need_track(f: str, line: int, tid: str, what: str) -> bool:
        if tid in tracks:
            return True
        reject(f, line, f"{what}: unknown track {tid}")
        return False

    for line, r in parsed["track_insights.csv"]:
        if not need_track("track_insights.csv", line, r.track_id, r.insight_id):
            continue
        if r.text_hash != text_hash(r.track_id, r.text):
            reject("track_insights.csv", line, f"{r.insight_id}: text_hash does not match the text (the text is "
                                               "read-only: correct the source document and re-ingest)")
            continue
        ok["track_insights.csv"].append(r)
    for line, r in parsed["track_skills.csv"]:
        if need_track("track_skills.csv", line, r.track_id, r.skill_tag):
            if r.skill_tag not in vocab:
                reject("track_skills.csv", line, f"{r.track_id}: skill tag {r.skill_tag} is not in the vocabulary")
            else:
                ok["track_skills.csv"].append(r)
    for line, r in parsed["track_round_types.csv"]:
        if need_track("track_round_types.csv", line, r.track_id, r.round_type):
            ok["track_round_types.csv"].append(r)
    for line, r in parsed["resources.csv"]:
        if need_track("resources.csv", line, r.track_id, r.resource_id):
            ok["resources.csv"].append(r)
    for line, r in parsed["sources.csv"]:
        bad = [t for t in r.track_ids if t not in tracks]
        if bad:
            reject("sources.csv", line, f"{r.source_id}: unknown tracks {bad}")
        else:
            ok["sources.csv"].append(r)

    # the CSV's denormalised skill / round columns must agree with the link tables, which are what we store
    skills: dict[str, dict[str, list[str]]] = defaultdict(lambda: {"core": [], "supporting": []})
    for r in ok["track_skills.csv"]:
        skills[r.track_id][r.emphasis].append(r.skill_tag)
    rounds: dict[str, list[str]] = defaultdict(list)
    for r in ok["track_round_types.csv"]:
        rounds[r.track_id].append(r.round_type)
    for t in tracks.values():
        if sorted(t.core_skills) != sorted(skills[t.track_id]["core"]) or \
                sorted(t.supporting_skills) != sorted(skills[t.track_id]["supporting"]):
            note(t.track_id, "role_tracks.csv skill columns differ from track_skills.csv (track_skills wins)")
        if sorted(t.round_types) != sorted(rounds[t.track_id]):
            note(t.track_id, "role_tracks.csv round_types differ from track_round_types.csv (the latter wins)")
        # quality checks for the Data Quality page (design doc)
        if not skills[t.track_id]["core"] and t.track_id not in NO_CORE_SKILL_OK:
            note(t.track_id, "quality: track has no core skill")
        if t.source_status == "missing":
            note(t.track_id, "quality: source gave no citation codes (source_status = missing)")
        for g in t.goal_profile_ids:
            if g not in goal_profiles:
                note(t.track_id, f"pending_reference: goal profile {g} is not in kb.goal_profile")
    used = {r.skill_tag for r in ok["track_skills.csv"]}
    for v in vocab.values():
        if v.kb_skill_id and v.kb_skill_id not in kb_skills:
            note(v.skill_tag, f"pending_reference: kb_skill_id {v.kb_skill_id} is not in kb.skill")
        elif not v.kb_skill_id and v.skill_kind == "course" and v.skill_tag in used:
            note(v.skill_tag, "pending_reference: no kb_skill_id yet (the recommender skips this tag)")
    for r in ok["resources.csv"]:
        if not (r.url and r.licence):
            note(r.resource_id, "quality: no url / licence yet (chat only, kept out of plans)")
    return ok, rej, warn


def _db_row(ent: Entity, r: _Row, ord_: int) -> dict[str, Any]:
    d = r.model_dump()
    row = {k: d[k] for k in ent.key.split(",")}
    row.update({c: d[c] for c in ent.columns})
    row["extra"], row["ord"] = {}, ord_
    return row


def _ids(store: PgStore, table: str) -> set[str]:
    return {r["id"] for r in store.conn().execute(f"SELECT id FROM {table} WHERE invalid_at IS NULL")}


def load(store: PgStore, seed_dir: Path = SEED_DIR, dry_run: bool = False) -> dict[str, Any]:
    files = [seed_dir / f for f in CSVS if (seed_dir / f).exists()]
    run = Run(store, PARTITION, _rel(seed_dir), file_hash(files), dry_run, origin="ingest")
    parsed, rejects = read_csvs(seed_dir)
    run.rows_read = sum(len(v) for v in parsed.values()) + sum(1 for r in rejects if r["row"] is not None)
    missing = [r for r in rejects if r["row"] is None]
    if missing:
        run.rejects.extend(rejects)
        return run.finish(WriteCounts(), failed="seed files missing: " + ", ".join(r["key"] for r in missing))
    ok, ref_rejects, warnings = check_rows(parsed, _ids(store, "kb.skill"), _ids(store, "kb.goal_profile"))
    run.rejects.extend(rejects + ref_rejects + warnings)
    counts = WriteCounts()
    c = store.conn()
    fam_order = {r.family_id: r.order for r in ok["role_families.csv"]}
    with c.transaction(force_rollback=dry_run):
        for fname, ent in TABLE_OF.items():
            rows = [_db_row(ent, r, o) for r, o in zip(ok[fname], _ords(fname, ok[fname], fam_order))]
            # the partition owns these tables, so a full load invalidates rows missing from the CSVs
            store._upsert(c, ent, rows, counts, origin="ingest", run_id=run.id, source_type=SOURCE_TYPE, full=True)
    out = run.finish(counts)
    # one change event per run per affected scope (CLAUDE.md 9.2); emitted once backend/ has a bus
    out["kb_rebuilt"] = {"partition": PARTITION, "track_ids": _changed_tracks(counts, ok)} if counts.changed else None
    return out


def _ords(fname: str, rows: list[_Row], fam_order: dict[str, int]) -> list[int]:
    """Display order, local to the row's parent, so one added or dropped row does not renumber (and re-version)
    every row after it in other tracks."""
    if fname == "role_families.csv":
        return [r.order for r in rows]               # "order" is reserved in SQL; it lives in `ord`
    if fname == "role_tracks.csv":
        return [fam_order.get(r.family_id, 99) * 100 + int(r.track_id.rsplit("-", 1)[1]) for r in rows]
    if fname == "sources.csv":
        return [0] * len(rows)                       # listed by source_id
    if rows and hasattr(rows[0], "track_id"):
        seen: dict[str, int] = defaultdict(int)
        out = []
        for r in rows:
            out.append(seen[r.track_id])
            seen[r.track_id] += 1
        return out
    return list(range(len(rows)))


def _changed_tracks(counts: WriteCounts, ok: dict[str, list[_Row]]) -> list[str]:
    # coarse until the bus lands: every track of the partition when anything changed
    return sorted({r.track_id for r in ok["role_tracks.csv"]}) if counts.changed else []


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


# ====================================================================== CLI
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="backend.app.ingest.placement")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="parse the source document into the seed CSVs")
    b.add_argument("--check", action="store_true", help="only report whether the committed CSVs are current")
    ld = sub.add_parser("load", help="load the seed CSVs into Postgres")
    ld.add_argument("--dry-run", action="store_true")
    ld.add_argument("--dir", help="seed folder (default data/seed/placement_insights)")
    ld.add_argument("--warnings", type=int, default=8, help="warnings to print")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        try:
            out = build(check=a.check)
        except BuildError as e:
            print(e)
            return 1
        for f, n in out["counts"].items():
            print(f"{f:24} {n:4} rows")
        rows = out["rows"]["track_insights.csv"]
        for k in ("kind", "claim_strength"):
            tally: dict[str, int] = defaultdict(int)
            for r in rows:
                tally[r[k]] += 1
            print(f"{k}: " + ", ".join(f"{x} {n}" for x, n in sorted(tally.items())))
        if a.check:
            print("stale: " + (", ".join(out["stale"]) or "none"))
            return 1 if out["stale"] else 0
        print(f"written to {_rel(SEED_DIR)}")
        return 0

    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    url = database_url()
    migrate(url)
    store = PgStore(url)
    try:
        r = load(store, Path(a.dir) if a.dir else SEED_DIR, dry_run=a.dry_run)
    finally:
        store.close()
    print(f"{PARTITION} run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''}: read {r['rows_read']}  "
          f"+{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} conflicts {r['conflicts']} "
          f"issues {r['rejected']}")
    by_kind: dict[str, int] = defaultdict(int)
    for x in r["rejects"]:
        by_kind[x["reason"].split(":")[0] if x["row"] is None else "rejected row"] += 1
    for k, n in sorted(by_kind.items()):
        print(f"     {k}: {n}")
    for x in [x for x in r["rejects"] if x["row"] is not None][:a.warnings]:
        print(f"     rejected {x['key']} line {x['row']}: {x['reason']}")
    return 1 if r["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
