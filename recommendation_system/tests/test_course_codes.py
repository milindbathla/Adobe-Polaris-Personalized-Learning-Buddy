"""A course code the KB lacks is looked up under its other spellings (D115)."""
from recommendation_system.src.graph import JSONGraphLoader, resolve_code, respell_expr
from recommendation_system.src.storage import JSONStore

KNOWN = {"MTH111M", "CHE655", "CS210A", "CS210M", "X100A", "X100B", "AB101"}


def test_the_other_spelling_is_found_and_never_guessed():
    assert resolve_code("MTH111", KNOWN) == "MTH111M"   # suffix added
    assert resolve_code("CHE655A", KNOWN) == "CHE655"   # suffix dropped
    assert resolve_code("AB101A", KNOWN) == "AB101"
    assert resolve_code("CS210", KNOWN) == "CS210M"     # the modular course first
    assert resolve_code("CS210A", KNOWN) == "CS210A"    # a known code is itself
    assert resolve_code("X100", KNOWN) == "X100"        # two spellings, no "M": left as written
    assert resolve_code("ESC113", KNOWN) == "ESC113"    # none
    assert resolve_code(None, KNOWN) is None and resolve_code("topic:x", KNOWN) == "topic:x"
    assert respell_expr({"AND": ["MTH111", {"OR": ["CHE655A", "ESC113"]}]}, KNOWN) == \
        {"AND": ["MTH111M", {"OR": ["CHE655", "ESC113"]}]}


def test_a_requirement_naming_an_old_code_is_met_by_the_course_that_replaced_it(data_dir):
    kb = JSONStore(data_dir).load_kb()
    courses = kb.structure.courses
    need, user = courses[0], courses[1]
    old = need.code
    need.code = old.rstrip("ABM") + "M"
    user.prereq_expr, user.anti_req = old, []
    for c in courses[2:]:
        c.prereq_expr, c.anti_req = None, []
    need.prereq_expr, need.anti_req = None, []
    graph = JSONGraphLoader().load(kb, strict=False)
    assert graph.courses[user.code].prereq_expr == need.code
    assert graph.prereqs_satisfied(user.code, {need.code})
