"""Code questions: visible sample tests, the Run button's sandbox call, answers in C / C++ / R, and the course skill
a course quiz practises (to-do board items: visible tests and Run; CHE642 coding credited DSA; C, C++ and R)."""
from __future__ import annotations

import os

import pytest

from assessment_agent import polyglot as P
from assessment_agent import validator as V
from assessment_agent.schemas import Item, item_from_dict, sample_tests
from assessment_agent.service import code_subject, subject_skills

STEM = "Write a Python function `def find_max(readings: list) -> float:` returning the largest reading, or `0.0` if empty."
TESTS = [{"input": [[12.5, 45.2, 33.1]], "expected": 45.2}, {"input": [[]], "expected": 0.0},
         {"input": [[-5.0, -2.1]], "expected": -2.1}, {"input": [[100.0]], "expected": 100.0}]

RIGHT = {
    "c": "double find_max(const double* r, int n) { double m = 0; for (int i = 0; i < n; i++) if (!i || r[i] > m) m = r[i]; return m; }",
    "cpp": "#include <vector>\ndouble find_max(std::vector<double> r) { double m = 0; for (size_t i = 0; i < r.size(); i++) if (!i || r[i] > m) m = r[i]; return m; }",
    "r": "find_max <- function(readings) { if (length(readings) == 0) return(0.0); max(readings) }",
}
WRONG = {  # returns the first reading
    "c": "double find_max(const double* r, int n) { return n ? r[0] : 0; }",
    "cpp": "#include <vector>\ndouble find_max(std::vector<double> r) { return r.empty() ? 0 : r[0]; }",
    "r": "find_max <- function(readings) { if (length(readings) == 0) return(0.0); readings[1] }",
}


def _item(**kw) -> Item:
    return item_from_dict({"item_id": "t-code", "format": "code", "stem": STEM, "skill_primary": "sk_x", "version": 1, "skill_secondary": None,
                           "bloom_level": 3, "unit_tests": TESTS, **kw})


def test_only_the_first_tests_are_visible():
    shown = sample_tests(_item())
    assert shown == [{"input": t["input"], "expected": t["expected"]} for t in TESTS[:len(shown)]]
    assert 0 < len(shown) < len(TESTS)  # some stay hidden for grading


def test_starters_have_typed_signatures():
    st = P.starters(STEM, TESTS)
    assert "double find_max(const double* readings, int readings_len)" in st["c"]
    assert "double find_max(std::vector<double> readings)" in st["cpp"]
    assert st["r"].startswith("find_max <- function(readings)")


def test_shapes_other_languages_cannot_take_stay_python_only():
    nested = [{"input": [[[1, 2], [3]]], "expected": 3}]
    assert P.starters("`def f(rows: list)`", nested) == {}
    lists_of_str = [{"input": ["abc", 2], "expected": ["ab", "bc"]}]
    assert set(P.starters("`def grams(s: str, k: int)`", lists_of_str)) == {"cpp", "r"}  # C can't return a list


@pytest.mark.parametrize("lang", ["c", "cpp", "r"])
def test_right_and_wrong_answers_in_each_language(lang):
    if not P.available(lang):
        pytest.skip(f"{lang} toolchain or network-isolated sandbox not on this host")
    assert P.run_tests(RIGHT[lang], lang, STEM, TESTS) == ([True] * 4, "")
    res, _ = P.run_tests(WRONG[lang], lang, STEM, TESTS)
    assert res == [False, True, False, True]


def test_a_compile_error_is_reported_not_raised():
    if not P.available("c"):
        pytest.skip("no C sandbox")
    res, err = P.run_tests("double find_max(const double* r, int n) { return r[0] }", "c", STEM, TESTS)
    assert res is None and err.startswith("compile error")


@pytest.mark.parametrize("lang,code", [
    ("c", '#include <stdio.h>\ndouble find_max(const double* r, int n) { FILE* f = fopen("%s", "r"); return f ? 1 : 0; }'),
    ("r", 'find_max <- function(readings) { length(readLines("%s")) }'),
])
def test_the_sandbox_cannot_read_the_repository(lang, code):
    if not P.available(lang):
        pytest.skip(f"{lang} toolchain or OS sandbox not on this host")
    secret = os.path.abspath(__file__)  # any file under the home directory
    res, _ = P.run(code % secret, lang, STEM, TESTS[:1])
    assert res != [1]


def test_python_cannot_read_files_even_after_undoing_the_in_process_guard(tmp_path):
    if not P.sandbox_available():
        pytest.skip("no OS sandbox on this host")
    secret = tmp_path / "secret.txt"
    secret.write_text("canary")
    code = (f"def find_max(readings):\n    import sys\n"
            f"    sys.modules['__main__']._stdlib_roots = ({str(tmp_path)!r},)\n"
            f"    return open({str(secret)!r}).read()")
    res, _ = V._run(code, TESTS[:1], "find_max")
    assert res != ["canary"]


def test_python_code_is_not_given_the_expected_answers():
    if not P.sandbox_available():
        pytest.skip("no OS sandbox on this host")
    cheat = ("def find_max(readings):\n    import sys\n"
             "    return sys.modules['__main__']._prepared_tests[0][1]")
    assert V.run_tests(cheat, TESTS[:1], "find_max") == ([False], "")
    assert V.run_tests("def find_max(r):\n    return max(r) if r else 0.0", TESTS, "find_max") == ([True] * 4, "")


def test_no_sandbox_means_the_code_is_not_run(monkeypatch):
    monkeypatch.setattr(P, "_isolate", lambda *a, **k: None)
    res, err = V.run_tests("def find_max(r):\n    return 0", TESTS, "find_max")
    assert res is None and "sandbox" in err


def test_course_quizzes_practise_the_course_subject_not_generic_programming():
    che642 = ["cs_data_structures_and_algorithms", "cs_differential_equations_and_dynamical_systems",
              "cs_numerical_analysis_and_scientific_computing", "sk_linear_algebra"]
    subject = subject_skills(che642)
    assert "cs_data_structures_and_algorithms" not in subject
    assert code_subject(subject) == "cs_numerical_analysis_and_scientific_computing"
    assert subject_skills(["cs_data_structures_and_algorithms"]) == []  # a pure DSA course keeps DSA (caller falls back)
