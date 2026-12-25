"""WHO_TEACHES ranking (D149): the workbook weight is a skill's share of a course's topics, so a broad course (CS771
Introduction to Machine Learning, 3 of 16 topics) must not fall below a stray link in a narrow one (MTH662, 1 of 4)."""
from types import SimpleNamespace as NS

from orchestrator.retrieval import tools as T


def _row(code, title, weight, dept="CSE", curated=False):
    return {"code": code, "course_code": code, "title": title, "weight": weight, "curated": curated, "dept": dept,
            "in_engine_kb": True, "credits": 9, "offered_in": ["ODD"], "prereq_expr": None, "prereq_edges": None,
            "prereq_text": None, "prereq_none_stated": True, "source_type": "x", "source_url": None,
            "ingest_run_id": None, "as_of_semester": None}


class Reader:
    def __init__(self, rows):
        self._rows = rows

    def rows(self, sql, params, cap=50):
        return (self._rows, None) if "v_course_skill" in sql else ([], None)


def _ranked(rows, label, dept="CHE", current=()):
    ctx = NS(completed=[], current=list(current), plan_terms={}, dept=dept)
    ent = NS(entity_ref="skill:x", label=label, detail={})
    return [c.fields["code"] for c in T.courses_for_skill(NS(reader=Reader(rows), ctx=ctx), ent, {}).cards]


def test_named_curated_and_introductory_courses_outrank_share_weight():
    rows = [_row("MTH662", "CHEVALLEY GROUPS AND ALGEBRAIC GROUPS", 0.25, "MTH"),
            _row("CS685", "Data Mining", 0.67, curated=True),
            _row("CS772", "Probabilistic Machine Lear ning", 0.5, curated=True),
            _row("CS771", "Introduction To Machine Lear ning", 0.1875, curated=True),
            _row("CHE657", "Machine Learning in Chemical Engineering", 0.27, "CHE", curated=True),
            _row("CHE668", "Bioprocess Engineering", 0.07, "CHE")]
    assert _ranked(rows, "Machine learning") == ["CHE657", "CS771", "CS772", "CS685", "MTH662"]


def test_singular_title_and_ampersand_still_name_the_skill():
    rows = [_row("CHE642", "Numerical Methods in Chemical Engineering", 0.3, "CHE"),
            _row("ESO207", "DATA STRUCTURE & ALGORITHM", 0.875, "CSE", curated=True)]
    assert _ranked(rows, "Data structures and algorithms") == ["ESO207", "CHE642"]


def test_the_students_own_courses_still_come_first():
    rows = [_row("ESO207", "Data Structures and Algorithms", 0.875), _row("CHE381", "Process Dynamics", 0.3, "CHE")]
    assert _ranked(rows, "Data structures and algorithms", current=["CHE381"]) == ["CHE381", "ESO207"]


def test_plain_words():
    assert "".join(T._plain_words("Machine Lear ning")) == "".join(T._plain_words("machine learning"))
    assert T._plain_words("DATA STRUCTURE & ALGORITHM") == T._plain_words("Data structures and algorithms")
    assert T._plain_words("Process") == ["process"]          # "ss" is not a plural
    assert T._is_intro(T._plain_words("An Introduction to Fluids")) and not T._is_intro(T._plain_words("Data Mining"))


def test_a_title_names_a_skill_only_on_word_edges():
    from orchestrator.retrieval.tools import _names_skill, _plain_words
    names = lambda skill, title: _names_skill(_plain_words(skill), _plain_words(title))
    assert names("Machine Learning", "Introduction to Machine Lear ning")      # a split word still joins
    assert names("Data Structures", "DATA STRUCTURE & ALGORITHM")
    assert not names("sign", "Design of Machines")                              # inside a word
    assert not names("Data Mining", "Metadata Mining")                          # starts inside a word
