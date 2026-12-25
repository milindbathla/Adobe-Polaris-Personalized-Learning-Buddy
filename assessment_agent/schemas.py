"""Item bank schema (assessment-design doc, "Item schema" and rubric criteria tables).

Field ownership follows the doc: the LLM proposes content fields; the engine
owns item_id, version, guess_c, difficulty_*, discrimination_a, rapid_guess_s,
status and gen_meta, and real responses can overwrite those.
"""
from __future__ import annotations

import hashlib
import random
import re
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from . import config as C
from . import catalog as CAT
from .taxonomy import BLOOM, LAYERS, guess_c

STATUSES = ("draft", "validated", "live", "calibrated", "retired", "rejected")


@dataclass
class RubricCriterion:
    criterion_id: str
    version: int
    text: str                    # one checkable statement, judged pass/fail
    source_ref: str              # required
    layer: str
    skill_id: str
    bloom_level: int
    weight: float
    anchor_pass: str
    anchor_fail: str
    author: str = "llm"
    validated_by: str = ""


@dataclass
class Option:
    option_id: str
    text: str
    correct: bool
    misconception_id: str | None = None   # distractor_tags: option -> misconception + failed layer
    failed_layer: str | None = None
    rationale: str = ""


@dataclass
class Stage:
    stage_id: str
    prompt: str
    layer: str
    answer_key: str


@dataclass
class LayerSpec:
    layer: str
    skill_id: str
    description: str = ""


@dataclass
class Item:
    item_id: str
    version: int
    stem: str
    format: str
    skill_primary: str
    skill_secondary: str | None
    layers: list[LayerSpec]
    bloom_level: int
    options: list[Option] = field(default_factory=list)
    answer_key: Any = None          # option id, numeric {value, unit, tolerance}, text, or None
    stages: list[Stage] = field(default_factory=list)
    rubric: list[RubricCriterion] = field(default_factory=list)
    unit_tests: list[dict[str, Any]] = field(default_factory=list)
    reference_solution: str = ""
    hints: list[str] = field(default_factory=list)
    explanation: str = ""
    course_code: str = ""
    module_id: str = ""
    source_ref: str = ""
    topic: str = ""                    # syllabus topic as the LLM cited it
    topic_matched: str = ""            # engine: the syllabus topic it matched (deterministic)
    textbook_ref: str = ""             # reference book the key follows (topic-only KB)
    # engine-owned
    guess_c: float = 0.0
    difficulty_label: str = "medium"   # LLM's own estimate, kept for generator-health Brier
    difficulty_b0: float = 0.0
    difficulty_b: float = 0.0
    n_responses: int = 0
    discrimination_a: float = 1.0
    expected_time_s: float = 60.0
    rapid_guess_s: float = 6.0
    status: str = "draft"
    gen_meta: dict[str, Any] = field(default_factory=dict)
    # blueprint cell this item was requested for
    cell: dict[str, Any] = field(default_factory=dict)

    @property
    def skill_ids(self) -> list[str]:
        return [s for s in (self.skill_primary, self.skill_secondary) if s]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_item_id(skill: str, bloom: int, fmt: str, stem: str) -> str:
    h = hashlib.sha1(stem.strip().lower().encode()).hexdigest()[:10]
    return f"{skill}-b{bloom}-{fmt}-{h}"


class SchemaError(ValueError):
    pass


def _req(d: dict[str, Any], key: str, typ: type | tuple[type, ...]) -> Any:
    if key not in d or d[key] is None:
        raise SchemaError(f"missing field '{key}'")
    if not isinstance(d[key], typ):
        raise SchemaError(f"field '{key}' has type {type(d[key]).__name__}")
    return d[key]


def item_from_llm(d: dict[str, Any], cell: dict[str, Any], gen_meta: dict[str, Any]) -> Item:
    """Parse the generator's JSON into an Item. Raises SchemaError on any structural problem.

    The blueprint cell fixes skill, format and requested Bloom level: the LLM never
    picks the topic or level (doc step 1), so those come from the cell, not the output.
    """
    stem = _req(d, "stem", str).strip()
    fmt = cell["format"]
    skill = cell["skill"]
    sec = (d.get("skill_ids") or {}).get("secondary") if isinstance(d.get("skill_ids"), dict) else None
    cat = CAT.get()
    if sec is not None and (not cat.has(sec) or sec == skill):
        sec = None
    bloom = d.get("bloom_level", cell["bloom_level"])
    if not isinstance(bloom, int) or bloom not in BLOOM:
        raise SchemaError("bloom_level must be an int 1..6")

    layers = []
    for ly in _req(d, "layers", list):
        if isinstance(ly, str) and ly.strip() in LAYERS:
            # a bare layer id ("L1") for {"layer": "L1"}: unambiguous, not worth a regeneration call (the most
            # frequent shape error in the simulation and the acceptance A/B)
            ly = {"layer": ly.strip()}
        if not isinstance(ly, dict) or ly.get("layer") not in LAYERS:
            raise SchemaError(f"bad layer entry {ly!r}")
        sid = ly.get("skill_id") or skill
        if not cat.has(sid):
            sid = skill  # a layer on a skill the catalogue lacks counts towards the item's own skill
        layers.append(LayerSpec(ly["layer"], sid, str(ly.get("description", ""))))
    if not layers:
        raise SchemaError("at least one layer is required")

    # the link to the source chunk is engine-owned (the generator fills a missing or unknown one from the grounding
    # chunk), so a draft that leaves it out is not worth a regeneration
    source_ref = str(d.get("source_ref") or "").strip()

    options = []
    for o in d.get("options") or []:
        options.append(Option(
            option_id=str(o.get("id") or o.get("option_id")),
            text=str(o.get("text", "")),
            correct=bool(o.get("correct")),
            misconception_id=o.get("misconception_id"),
            failed_layer=o.get("failed_layer"),
            rationale=str(o.get("rationale", "")),
        ))
    if options:
        # Engine-owned option order: LLMs put the key first far too often (15/15 in the ChE runs).
        # Shuffle deterministically by stem, relabel A-D, and remap the key; tags move with options.
        rng = random.Random(hashlib.sha1(stem.encode()).hexdigest())
        old_key = next((o.option_id for o in options if o.correct), None)
        rng.shuffle(options)
        letter_map: dict[str, str] = {}
        for new_id, o in zip("ABCDEFGH", options):
            letter_map[o.option_id.strip().upper()[:1]] = new_id
            o.option_id = new_id
        gen_meta["_letter_map"] = letter_map
        if old_key is not None:
            d = dict(d)
            d["answer_key"] = next(o.option_id for o in options if o.correct)
            gen_meta["option_order"] = f"shuffled; LLM key was {old_key}"

    stages = [Stage(str(s.get("stage_id", f"S{i + 1}")), str(s.get("prompt", "")), str(s.get("layer", "")),
                    str(s.get("answer_key", ""))) for i, s in enumerate(d.get("stages") or [])]

    item_id = make_item_id(skill, bloom, fmt, stem)
    rubric = []
    for i, r in enumerate(d.get("rubric") or []):
        rubric.append(RubricCriterion(
            criterion_id=f"{item_id}-c{i + 1}",
            version=1,
            text=str(r.get("text", "")).strip(),
            source_ref=str(r.get("source_ref") or "").strip(),
            layer=str(r.get("layer", "")),
            skill_id=str(r.get("skill_id") or skill),
            bloom_level=int(r.get("bloom_level") or bloom),
            weight=float(r.get("weight") or 1),
            anchor_pass=str(r.get("anchor_pass", "")),
            anchor_fail=str(r.get("anchor_fail", "")),
            author=f"llm:{gen_meta.get('model', '?')}",
        ))

    try:
        expected = float(d.get("expected_time_s") or 60)
    except (TypeError, ValueError):
        expected = 60.0
    hints = [str(h) for h in (d.get("hints") or [])][: C.MAX_HINTS]
    dl = str(d.get("difficulty_estimate", cell.get("difficulty_band", "medium"))).lower()

    item = Item(
        item_id=item_id, version=1, stem=stem, format=fmt, skill_primary=skill, skill_secondary=sec,
        layers=layers, bloom_level=bloom, options=options, answer_key=d.get("answer_key"), stages=stages,
        rubric=rubric, unit_tests=list(d.get("unit_tests") or []),
        reference_solution=str(d.get("reference_solution") or ""), hints=hints,
        explanation=str(d.get("explanation") or ""), course_code=str(d.get("course_code") or ""),
        module_id=str(d.get("module_id") or ""), source_ref=source_ref,
        topic=str(d.get("topic") or "").strip(), textbook_ref=str(d.get("textbook_ref") or "").strip(),
        guess_c=guess_c(fmt), difficulty_label=dl if dl in C.DIFFICULTY_BAND_LOGIT else "medium",
        expected_time_s=expected, rapid_guess_s=round(C.RAPID_GUESS_FRACTION * expected, 1),
        gen_meta=gen_meta, cell=cell,
    )
    lm = gen_meta.pop("_letter_map", None)
    if lm:
        # SKILL.md forbids option letters in text, but repair any that slip through so the shown
        # explanation never names a pre-shuffle letter ("Option A is correct" when the key is now C).
        fixes = 0

        def remap(t: str) -> str:
            nonlocal fixes
            def sub(m: re.Match) -> str:
                nonlocal fixes
                new = lm.get(m.group(2).upper())
                if new and new != m.group(2).upper():
                    fixes += 1
                return f"{m.group(1)}{new or m.group(2)}" if new else m.group(0)
            return _LETTER_REF.sub(sub, t)
        item.explanation = remap(item.explanation)
        item.reference_solution = remap(item.reference_solution)
        item.hints = [remap(h) for h in item.hints]
        for o in item.options:
            o.rationale = remap(o.rationale)
        for st in item.stages:
            st.prompt, st.answer_key = remap(st.prompt), remap(st.answer_key)
        if fixes:
            gen_meta["option_letters_remapped"] = fixes
    if fmt.startswith("mcq_") and bloom <= 2 and item.stages:
        # Bloom 1-2 MCQs have no checkpoints (SKILL.md); a one-step stage just restates the question.
        gen_meta["stages_removed"] = len(item.stages)
        item.stages = []
    return item


_LETTER_REF = re.compile(r"(\b(?:[Oo]ption|[Cc]hoice|[Aa]nswer)\s+\(?)([A-Da-d])\b")


def item_to_json(item: Item) -> str:
    return json.dumps(item.to_dict(), ensure_ascii=False)


def item_from_dict(d: dict[str, Any]) -> Item:
    """Inverse of Item.to_dict (bank persistence)."""
    d = dict(d)
    d["layers"] = [LayerSpec(**x) for x in d.get("layers") or []]
    d["options"] = [Option(**x) for x in d.get("options") or []]
    d["stages"] = [Stage(**x) for x in d.get("stages") or []]
    d["rubric"] = [RubricCriterion(**x) for x in d.get("rubric") or []]
    known = set(Item.__dataclass_fields__)
    return Item(**{k: v for k, v in d.items() if k in known})


def student_view(item: Item) -> dict[str, Any]:
    """What a student (or an agent relaying to one) may see: no keys, tags, tests or rationales."""
    return {
        "item_id": item.item_id, "version": item.version, "format": item.format, "stem": item.stem,
        "skill": item.skill_primary, "bloom_level": item.bloom_level, "topic": item.topic_matched or item.topic,
        "course_code": item.course_code, "expected_time_s": item.expected_time_s,
        "options": [{"option_id": o.option_id, "text": o.text} for o in item.options],
        "stages": [{"stage_id": s.stage_id, "prompt": s.prompt} for s in item.stages],
        "n_hints": len(item.hints),
        "answer_unit": item.answer_key.get("unit", "") if isinstance(item.answer_key, dict) else "",
        "rubric_criteria": [r.text for r in item.rubric],  # criteria are shown; anchors and weights are not
        "sample_tests": sample_tests(item),
        "starters": code_starters(item),
    }


def code_starters(item: Item) -> dict[str, str]:
    """Starter code for each other language this code item can be answered in (C, C++, R), read off its tests.
    Python's starter is built from the stem by the caller, as before."""
    if item.format != "code":
        return {}
    from .polyglot import available, starters
    return {k: v for k, v in starters(item.stem, item.unit_tests).items() if available(k)}


def sample_tests(item: Item) -> list[dict[str, Any]]:
    """The first few unit tests of a code item, shown to the student as worked examples; the rest stay hidden."""
    from .config import VISIBLE_CODE_TESTS
    if item.format != "code":
        return []
    return [{"input": t.get("input", []), "expected": t.get("expected")} for t in item.unit_tests[:VISIBLE_CODE_TESTS]]
