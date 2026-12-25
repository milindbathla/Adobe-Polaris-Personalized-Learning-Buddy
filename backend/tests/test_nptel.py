"""The NPTEL open-course catalogue (backend/app/ingest/nptel.py, migration 0011, DECISIONS D29).

Most tests load a small hand-made catalogue (the full file has ~32k lectures and loads row by row); one test parses
the real file without writing it, and one loads it end to end."""
from __future__ import annotations

import json

import psycopg
import pytest

from backend.app.ingest import nptel as N
from backend.tests.test_career_exploration import fake_embedder

CFG = json.loads(N.CONFIG.read_text(encoding="utf-8"))
SRC = N.REPO / CFG["file"]
needs_source = pytest.mark.skipif(not SRC.exists(), reason="NPTEL catalogue not present")


def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


def lecture(n: int, title: str, summary: str, link: str = "", concepts=("x",), dur: str = "10:05") -> dict:
    return {"lecture_number": n, "video_title": title, "video_link": link or f"https://www.youtube.com/watch?v=v{n}",
            "duration": dur, "lecture_summary": summary, "key_concepts": list(concepts)}


def catalogue() -> list[dict]:
    fluid = [lecture(1, "Pipe flow", "Darcy Weisbach friction factor and the Moody diagram for pipe flow.",
                     concepts=("moody diagram", "friction factor")),
             lecture(2, "Boundary layers", "Boundary layer thickness over a flat plate.", dur="1:02:03"),
             lecture(3, "Pumps", "Centrifugal pump characteristics.", link="https://nptel.ac.in/courses/103102211")]
    algo = [lecture(1, "Sorting", "Merge sort and quick sort with recurrence analysis."),
            lecture(2, "Graphs", "Breadth first search and shortest paths in graphs."),
            lecture(3, "Graphs II", "Lecture covering Algorithms."), lecture(4, "Graphs III", "Lecture covering Algorithms.")]
    return [
        {"course_id": "103102211", "course_title": "Fluid Mechanics", "department": "CHE",
         "course_description": "Fluid statics and dynamics, pipe flow and boundary layers.",
         "course_prerequisites": ["Calculus"], "course_level_topics": ["Module 1: Pipe flow"], "total_lectures": 3,
         "estimated_video_hours": 1.5, "lectures": fluid,
         "skills_acquired": [{"skill": "Pipe network sizing", "description": "Size pipes.", "relevant_lectures": [1, 9],
                              "video_links": ["https://nptel.ac.in/courses/103102211"]}]},
        {"course_id": "PL3690D679B876DE6A", "course_title": "Design and Analysis of Algorithms", "department": "Computer Sc",
         "course_description": "Sorting, searching and graph algorithms.", "course_prerequisites": [],
         "course_level_topics": ["Sorting", "Graphs"], "total_lectures": 4, "estimated_video_hours": 3.0,
         "lectures": algo, "skills_acquired": []},
        {"course_id": "PLbMVogVj5nJQs3xbwDHH9Zzg0q85U55K8", "course_title": "NOC Feedback", "department": "NPTEL",
         "course_description": "", "course_prerequisites": [], "course_level_topics": [], "total_lectures": 1,
         "estimated_video_hours": 0.1, "lectures": [lecture(1, "f", "feedback")], "skills_acquired": []},
        {"course_id": "999000111", "course_title": "Underwater Basket Weaving", "department": "Crafts",
         "course_description": "Weaving.", "course_prerequisites": [], "course_level_topics": [], "total_lectures": 1,
         "estimated_video_hours": 0.5, "lectures": [lecture(1, "Weave", "Weaving baskets underwater.")],
         "skills_acquired": []},
    ]


@pytest.fixture
def small(tmp_path):
    """-> (config path, repo root) for a loader pointed at the small catalogue."""
    (tmp_path / "src.json").write_text(json.dumps(catalogue()), encoding="utf-8")
    cfg = tmp_path / "sources.json"
    cfg.write_text(json.dumps({**CFG, "file": "src.json"}), encoding="utf-8")
    return cfg, tmp_path


def rewrite(small, data) -> None:
    (small[1] / "src.json").write_text(json.dumps(data), encoding="utf-8")


def test_parsing_helpers():
    assert N.id_kind("103102211") == "nptel" and N.id_kind("PL3690D679B876DE6A") == "playlist"
    assert N.id_kind("12") is None and N.id_kind("") is None
    assert N.duration_s("02:07") == 127 and N.duration_s("1:02:03") == 3723 and N.duration_s("soon") is None
    assert N.link_kind("https://www.youtube.com/watch?v=a") == "video"
    assert N.link_kind("https://nptel.ac.in/courses/103102211") == "course_page" and N.link_kind("") == "none"
    assert N.is_filler("Lecture covering Chemical Reaction Engineering-I.", 1)
    assert N.is_filler("Placeholder pending analysis.", 1) and N.is_filler("A real summary.", 2)
    assert not N.is_filler("Merge sort and quick sort.", 1)


def test_build_normalises_skips_and_keeps_skills_in_extra(small):
    cfg = json.loads(small[0].read_text(encoding="utf-8"))
    tables, rejects, warnings, s = N.build(small[1] / "src.json", cfg)
    assert rejects == [] and s["courses"] == 3 and s["lectures"] == 8
    assert s["skipped"] == {"feedback playlist, not a course": 1}
    courses = {c["course_id"]: c for c in tables[N.COURSE.table]}
    assert courses["PL3690D679B876DE6A"]["department"] == "CSE"
    assert courses["PL3690D679B876DE6A"]["id_kind"] == "playlist"
    assert courses["999000111"]["department"] == "other" and any("'Crafts'" in w for w in warnings)
    # skills are not a table: kept in extra without their video links, lecture numbers checked against the course
    assert courses["103102211"]["extra"]["skills_acquired"] == [
        {"skill": "Pipe network sizing", "description": "Size pipes.", "lectures": [1]}]
    lec = {(x["course_id"], x["lecture_number"]): x for x in tables[N.LECTURE.table]}
    assert lec[("103102211", 2)]["duration_s"] == 3723
    assert lec[("103102211", 3)]["link_kind"] == "course_page"
    assert [lec[("PL3690D679B876DE6A", n)]["summary_quality"] for n in (1, 2, 3, 4)] == ["ok", "ok"] + ["placeholder"] * 2
    assert s["filler_summaries"] == 2 and s["course_page_links"] == 1


def test_repeated_lecture_numbers_reject_the_course_and_invalidate_nothing(pg, db_url, small):
    N.load(pg, config=small[0], repo=small[1])
    data = catalogue()
    data[0]["lectures"][1]["lecture_number"] = 1
    data[1]["lectures"].pop()                     # would invalidate a lecture, but a reject disables invalidation
    rewrite(small, data)
    r = N.load(pg, config=small[0], repo=small[1])["run"]
    assert r["status"] == "done_with_issues" and r["invalidated"] == 0
    assert count(db_url, "SELECT count(*) FROM kb.nptel_course WHERE invalid_at IS NULL") == 3


def test_load_is_idempotent_and_a_dropped_lecture_is_invalidated(pg, db_url, small):
    first = N.load(pg, config=small[0], repo=small[1])
    assert first["run"]["status"] == "done_with_issues"          # the unmapped department is a warning
    assert first["kb_rebuilt"]["partition"] == "nptel"
    assert count(db_url, "SELECT count(*) FROM kb.nptel_lecture") == 8
    again = N.load(pg, config=small[0], repo=small[1])
    r = again["run"]
    assert (r["inserted"], r["updated"], r["invalidated"]) == (0, 0, 0) and again["kb_rebuilt"] is None
    data = catalogue()
    data[1]["lectures"].pop()
    rewrite(small, data)
    r = N.load(pg, config=small[0], repo=small[1])["run"]
    assert r["invalidated"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.nptel_lecture WHERE invalid_at IS NOT NULL") == 1
    assert count(db_url, "SELECT count(*) FROM kb.nptel_lecture") == 8   # never deleted


def test_a_reload_after_an_admin_edit_is_a_conflict(pg, db_url, small):
    N.load(pg, config=small[0], repo=small[1])
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("UPDATE kb.nptel_course SET title = 'edited', origin = 'admin' WHERE course_id = '103102211'")
    assert N.load(pg, config=small[0], repo=small[1])["run"]["conflicts"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.nptel_course WHERE title = 'edited'") == 1
    assert count(db_url, "SELECT count(*) FROM kb.nptel_course_history WHERE course_id = '103102211'") == 1


def test_embedding_and_two_stage_search(pg, small):
    N.load(pg, config=small[0], repo=small[1])
    emb = fake_embedder()
    first = N.embed_pending(pg, emb, "fake/bow")
    assert first["error"] is None and first["embedded"] == 3 + 8 and first["pending"] == 0
    assert N.embed_pending(pg, emb, "fake/bow")["embedded"] == 0
    st = N.embedding_status(pg, "fake/bow")
    assert st["course"]["pending"] == 0 and st["lecture"]["embedded"] == 8
    q = "moody diagram friction factor"
    vec = N.search(pg, q, embedder=emb, model="fake/bow", config=small[0])
    lex = N.search(pg, q, config=small[0])
    assert vec["method"] == "embedding" and lex["method"] == "lexical"
    for out in (vec, lex):
        assert out["courses"][0]["course_id"] == "103102211"
        assert out["lectures"][0]["lecture_number"] == 1
    graphs = N.search(pg, "shortest paths graphs", department="CSE", embedder=emb, model="fake/bow", config=small[0])
    assert {c["department"] for c in graphs["courses"]} == {"CSE"}
    assert graphs["lectures"][0]["title"] == "Graphs"


@needs_source
def test_the_real_catalogue_parses_cleanly():
    tables, rejects, warnings, s = N.build(SRC, CFG)
    assert rejects == [] and warnings == []
    assert (s["courses"], s["lectures"]) == (715, 31700) and sum(s["skipped"].values()) == 5
    assert all(c["department"] != "other" for c in tables[N.COURSE.table])
    fixed = next(c for c in tables[N.COURSE.table] if c["course_id"] == "113106069")
    assert fixed["department"] == "MSE" and fixed["title"].startswith("Fundamentals of X-ray")
    for rows in tables.values():   # keys and slugs we create carry no institute name
        assert not any("institute" in k.lower() for r in rows[:1] for k in r)


@needs_source
def test_the_real_catalogue_loads_once(pg, db_url):
    first = N.load(pg)["run"]
    assert first["status"] == "done" and first["inserted"] == 715 + 31700
    assert N.load(pg)["run"]["inserted"] == 0 and count(db_url, "SELECT count(*) FROM kb.nptel_lecture_history") == 0
