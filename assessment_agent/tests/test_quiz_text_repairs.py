"""A fault seen in a live quiz job: a mistyped unicode escape stored a NUL."""
from assessment_agent.llm_client import parse_json


def test_a_mistyped_unicode_escape_becomes_the_symbol_it_meant():
    # models write \u0000b0 for ° and \u0000d7 for ×
    got = parse_json('{"stem": "At 30\\u0000b0C", "stages": [{"answer_key": "3.00\\u0000d710^-5"}]}')
    assert got == {"stem": "At 30°C", "stages": [{"answer_key": "3.00×10^-5"}]}


def test_a_lone_nul_is_dropped_from_keys_and_values():
    assert parse_json('{"a\\u0000": ["x\\u0000 y", 1, null]}') == {"a": ["x y", 1, None]}
