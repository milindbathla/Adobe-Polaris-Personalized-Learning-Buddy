"""Pure-JSON persistence: loaders for KB / student state and atomic writes.

Layout::

    <root>/kb/structure.json  kb/competency.json  kb/rules.json  kb/content.json
    <students_dir>/{id}/profile.json goals.json mastery.json preferences.json plans.json

The calendar is not here: the Calendar Object owns it (``calendar_source``, D36).

``students_dir`` defaults to ``<root>/students``. The shipped sample student (S1024) lives with the other
student files in ``data/student_state/samples/recommendation`` (see DEFAULT_STUDENTS_DIR).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from .models import (
    Competency,
    Content,
    Goals,
    Mastery,
    SkillSet,
    PlansFile,
    Preferences,
    Profile,
    Rules,
    SkillMastery,
    Structure,
)


def atomic_write_json(path: str | os.PathLike, data: Any, indent: int = 2) -> None:
    """Write JSON to ``path.tmp`` then ``os.replace`` it over ``path``.

    A crash mid-write leaves the original file untouched.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, BaseModel):
        data = data.model_dump(mode="json")
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=indent, ensure_ascii=False, default=str)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_json(path: str | os.PathLike, default: Any = None) -> Any:
    path = Path(path)
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


@dataclass
class KnowledgeBase:
    structure: Structure
    competency: Competency
    content: Content
    rules: Rules
    # what each derived source added and what it dropped (PgStore only; src/kb_sources.py, D30)
    sources: dict[str, Any] = field(default_factory=dict)


@dataclass
class StudentState:
    profile: Profile
    goals: Goals
    mastery: Mastery
    preferences: Preferences
    plans: PlansFile
    calendar: Optional[dict]
    skill_set: Optional[SkillSet] = None  # None reads as "no confirmed courses"


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KB_ROOT = REPO_ROOT / "recommendation_system" / "data"
DEFAULT_STUDENTS_DIR = REPO_ROOT / "data" / "student_state" / "samples" / "recommendation"


class JSONStore:
    """Reads and writes all recommendation-system JSON files: the KB under ``root/kb``, students under
    ``students_dir`` (default ``root/students``)."""

    def __init__(self, root: str | os.PathLike, students_dir: str | os.PathLike | None = None):
        self.root = Path(root)
        self.kb_dir = self.root / "kb"
        self.students_dir = Path(students_dir) if students_dir else self.root / "students"

    # -- knowledge base ----------------------------------------------------
    def load_kb(self, copy: bool = True) -> KnowledgeBase:  # copy: PgStore only (its cache); a file read is fresh
        structure = read_json(self.kb_dir / "structure.json")
        competency = read_json(self.kb_dir / "competency.json")
        if structure is None or competency is None:
            raise FileNotFoundError(f"KB files missing under {self.kb_dir}")
        return KnowledgeBase(
            structure=Structure.model_validate(structure),
            competency=Competency.model_validate(competency),
            content=Content.model_validate(read_json(self.kb_dir / "content.json", {})),
            rules=Rules.model_validate(read_json(self.kb_dir / "rules.json", {})),
        )

    # -- student state -----------------------------------------------------
    # -- what other engines own (D36) ----------------------------------------
    # calendar_source: the Calendar Object, the only calendar (``load(student_id) -> dict | None`` and
    #   ``commit_plan(student_id, plan, now) -> dict``). RecommendationService attaches it in every mode.
    # mastery_source: the assessment engine, the one mastery value for tested skills
    #   (``tested(student_id) -> {skill_id: p_mastery}``). Set by the Agent Gateway.
    calendar_source: Any = None
    mastery_source: Any = None

    def student_dir(self, student_id: str) -> Path:
        if student_id in ("", ".", "..") or "/" in student_id or "\\" in student_id:
            raise ValueError(f"invalid student id {student_id!r}")
        return self.students_dir / student_id

    def load_inputs(self, student_id: str) -> StudentState:
        """The documents the recommender itself stores (no calendar, mastery without the tested overlay)."""
        d = self.student_dir(student_id)
        profile = read_json(d / "profile.json")
        if profile is None:
            raise FileNotFoundError(f"profile.json missing for student {student_id}")
        return StudentState(
            profile=Profile.model_validate(profile),
            goals=Goals.model_validate(read_json(d / "goals.json", {"student_id": student_id})),
            mastery=Mastery.model_validate(read_json(d / "mastery.json", {"student_id": student_id})),
            preferences=Preferences.model_validate(
                read_json(d / "preferences.json", {"student_id": student_id})
            ),
            plans=PlansFile.model_validate(read_json(d / "plans.json", {"student_id": student_id})),
            calendar=None,
            skill_set=SkillSet.model_validate(read_json(d / "skill_set.json", {"student_id": student_id})),
        )

    def load_student(self, student_id: str) -> StudentState:
        return with_calendar(self.load_inputs(student_id), self.calendar_source, student_id, self.mastery_source)

    def load_goals(self, student_id: str) -> Optional[Goals]:
        """Goals only (None when the student has none stored). Cheap: never touches the calendar."""
        raw = read_json(self.student_dir(student_id) / "goals.json")
        return None if raw is None else Goals.model_validate(raw)

    def list_students(self) -> list[str]:
        d = self.students_dir
        return sorted(p.name for p in d.iterdir() if (p / "profile.json").exists()) if d.exists() else []

    def overlay(self) -> "OverlayStore":
        return OverlayStore(self)

    def save_profile(self, student_id: str, profile: Profile) -> None:
        atomic_write_json(self.student_dir(student_id) / "profile.json", profile)

    def save_preferences(self, student_id: str, preferences: Preferences) -> None:
        atomic_write_json(self.student_dir(student_id) / "preferences.json", preferences)

    def save_plans(self, student_id: str, plans: PlansFile) -> None:
        atomic_write_json(self.student_dir(student_id) / "plans.json", plans)

    def save_goals(self, student_id: str, goals: Goals) -> None:
        atomic_write_json(self.student_dir(student_id) / "goals.json", goals)

    def save_mastery(self, student_id: str, mastery: Mastery) -> None:
        atomic_write_json(self.student_dir(student_id) / "mastery.json", mastery)

    def save_skill_set(self, student_id: str, skill_set: SkillSet) -> None:
        atomic_write_json(self.student_dir(student_id) / "skill_set.json", skill_set)


def with_calendar(st: StudentState, calendar_source: Any, student_id: str,
                  mastery_source: Any = None) -> StudentState:
    """The student as the engine plans for them: the stored documents plus what other engines own.

    - calendar: the Calendar Object's calendar (D36: the recommender keeps no copy of its own).
    - mastery: for every skill the assessment engine has tested, its BKT value replaces the stored p_mastery
      (D36: one mastery value). The stored document keeps only the recommender's own estimate (grades, survey,
      self-study), which is also the assessment engine's prior, so the two never feed each other. In memory only:
      saves go through ``load_inputs``, so a tested value is never written back as a second copy.
    """
    if calendar_source is not None:
        st.calendar = calendar_source.load(student_id)
    if mastery_source is not None:
        counts_fn = getattr(mastery_source, "tested_counts", None)
        counts = (counts_fn(student_id) or {}) if callable(counts_fn) else {}
        from .shrinkage import shrink
        for sid_, p in (mastery_source.tested(student_id) or {}).items():
            cur = st.mastery.skills.get(sid_) or SkillMastery()
            if sid_ in counts and sid_ in st.mastery.skills:
                # a handful of answers moves the stored estimate part of the way (RC5)
                p = shrink(float(p), cur.p_mastery, counts[sid_])
            # a quiz result replaces the stored prior, up or down: the gap engine reads the same value
            st.mastery.skills[sid_] = cur.model_copy(update={"p_mastery": float(p), "has_practice": True})
    return st


class OverlayStore:
    """A write-in-memory view over another store (JSON or Postgres): reads fall through to the base, writes stay
    here. The orchestrator's dry runs ("what would this change do?") run the real engine on one of these, so
    nothing they do reaches the real store. It reads the base's calendar and mastery sources but never writes the
    calendar: a committed plan's study blocks are dropped (``ReadOnlyCalendar``)."""

    _PARTS = ("profile", "goals", "mastery", "preferences", "plans", "skill_set")

    def __init__(self, base: Any):
        self.base = base
        real = getattr(base, "calendar_source", None)
        self.calendar_source: Any = ReadOnlyCalendar(real) if real is not None else None
        self.mastery_source: Any = getattr(base, "mastery_source", None)
        self._written: dict[str, dict[str, Any]] = {}

    def load_kb(self, copy: bool = True) -> KnowledgeBase:  # copy: PgStore only (its cache); a file read is fresh
        return self.base.load_kb()

    def load_inputs(self, student_id: str) -> StudentState:
        st = self.base.load_inputs(student_id)
        for part, value in self._written.get(student_id, {}).items():
            setattr(st, part, value.model_copy(deep=True) if isinstance(value, BaseModel) else
                    json.loads(json.dumps(value, default=str)))
        return st

    def load_student(self, student_id: str) -> StudentState:
        return with_calendar(self.load_inputs(student_id), self.calendar_source, student_id, self.mastery_source)

    def load_goals(self, student_id: str) -> Optional[Goals]:
        g = self._written.get(student_id, {}).get("goals")
        return g.model_copy(deep=True) if g is not None else self.base.load_goals(student_id)

    def list_students(self) -> list[str]:
        return self.base.list_students()

    def overlay(self) -> "OverlayStore":
        return OverlayStore(self)

    def _save(self, student_id: str, part: str, value: Any) -> None:
        self._written.setdefault(student_id, {})[part] = (
            value.model_copy(deep=True) if isinstance(value, BaseModel) else json.loads(json.dumps(value, default=str)))

    def save_profile(self, student_id: str, profile: Profile) -> None:
        self._save(student_id, "profile", profile)

    def save_preferences(self, student_id: str, preferences: Preferences) -> None:
        self._save(student_id, "preferences", preferences)

    def save_plans(self, student_id: str, plans: PlansFile) -> None:
        self._save(student_id, "plans", plans)

    def save_goals(self, student_id: str, goals: Goals) -> None:
        self._save(student_id, "goals", goals)

    def save_mastery(self, student_id: str, mastery: Mastery) -> None:
        self._save(student_id, "mastery", mastery)

    def save_skill_set(self, student_id: str, skill_set: SkillSet) -> None:
        self._save(student_id, "skill_set", skill_set)


class ReadOnlyCalendar:
    """A dry run's view of the shared calendar: reads the real one, never writes (commit is a no-op)."""

    def __init__(self, real: Any):
        self.real = real.real if isinstance(real, ReadOnlyCalendar) else real

    def load(self, student_id: str) -> Optional[dict[str, Any]]:
        return self.real.load(student_id)

    def commit_plan(self, student_id: str, plan: Any, now: Any) -> dict[str, Any]:
        return {"synced": False, "dry_run": True}
