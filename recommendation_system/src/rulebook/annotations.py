"""What each formalized rule needs from the data, how a violation is explained, and how the planner can repair it.

The source rulebook (data/ug_rules.json) says *what* must hold. Checking it honestly against a plan also needs
to know *when the data can support a verdict*: a minimum-load rule cannot be judged on a plan that lists only the
department courses the recommender chose (institute-core registrations are missing), so it is reported
NOT_EVALUATED instead of a false violation. These are the data capabilities a KB declares in
``rules.json -> rulebook.capabilities``:

  complete_registration  every course a student registers for (institute core, labs, HSS...) is in the KB and plan,
                         so per-semester sums and cumulative earned credits are true totals, not lower bounds
  compulsory_list        courses carry a ``compulsory`` flag (the programme template's fixed courses)
  templates              courses carry ``template_semester`` (the semester the template places them in)

A repair is the feedback the planner gets for a witness (VeriPlan's "model checker -> LLM/planner" loop): a
nogood the solver can apply and re-solve with.
"""
from __future__ import annotations

# rule id -> capabilities the rule needs to be judged
REQUIRES: dict[str, set[str]] = {
    "6.1.5-MIN-LOAD": {"complete_registration"},
    "6.1.5.1-EXTRA-COURSES": {"complete_registration"},
    "8.2-CATEGORY-CREDITS": {"complete_registration"},
    "8.2-TOTAL-CREDITS": {"complete_registration"},
    "9.2-AVOID-WARNING": {"complete_registration"},
    "9.3-AVOID-PROBATION": {"complete_registration"},
    "9.4-AVOID-TERMINATION": {"complete_registration"},
    "10.2.5-DD-PG-TERMINATION": {"complete_registration"},
    "11.5-EXCHANGE-ELIGIBILITY": {"complete_registration"},
    "8.2-COMPULSORY": {"compulsory_list"},
    "FAQ7-REPEAT-FAILED": {"compulsory_list"},
    "5.2-DD-PG-COURSES": {"compulsory_list"},
    "5.1.1-DM-SECOND-MAJOR-DC": {"compulsory_list"},
    "9.1-BACKLOG-PRIORITY": {"compulsory_list"},
    "6.1.6-SUMMER-ELIGIBILITY": {"compulsory_list"},
    "6.1.6-SUMMER-CORE": {"compulsory_list"},
    "6.1.1-CORE-AT-TEMPLATE": {"templates"},
    "FAQ1-DEPT-AT-TEMPLATE": {"templates"},
    "10.1.1-BC-FIRST-YEAR": {"templates"},
    "10.2.3-DD-MIGRATION": {"templates", "compulsory_list"},
}

# rule id -> how a witness becomes solver feedback
#   forbid_c   : course binding 'c' may not be placed in semester binding 's'
#   forbid_d   : the second course of a clashing pair ('d') may not share semester 's' with 'c'
#   reject_d   : equivalent course 'd' must not be taken at all
#   cap_term   : semester 's' gets a credit cap equal to the rule's limit (MAX-LOAD / SUMMER-MAX)
#   empty_term : semester 's' must carry no courses (beyond the maximum duration)
REPAIR: dict[str, str] = {
    "6.1.1-PREREQ": "forbid_c",
    "7.1.3-OFFERED": "forbid_c",
    "6.1.1-CORE-AT-TEMPLATE": "forbid_c",
    "FAQ1-DEPT-AT-TEMPLATE": "forbid_c",
    "6.1.6-SUMMER-CORE": "forbid_c",
    "6.1-NO-CLASH": "forbid_d",
    "5.1-OE-SAME-TOPIC": "reject_d",
    "6.1.5-MAX-LOAD": "cap_term",
    "6.1.6-SUMMER-MAX": "cap_term",
    "8.1-MAX-DURATION": "empty_term",
    "11.3-TEMP-WITHDRAWAL": "empty_term",
}

# rule id -> explanation template; fields: c, d, p, s (semester label), term, load, limit, plus any binding name
MESSAGES: dict[str, str] = {
    "6.1.1-PREREQ": "{c} in {s} ({term}) needs {p} completed in an earlier semester",
    "7.1.3-OFFERED": "{c} is not offered in the {season} semester ({term})",
    "6.1-NO-CLASH": "{c} and {d} share a timetable slot in {s} ({term})",
    "5.1-OE-SAME-TOPIC": "{c} and {d} cover the same topic at the same level; only one can be taken",
    "6.1.5-MAX-LOAD": "{s} ({term}) carries {load} credits, above the {limit}-credit maximum",
    "6.1.5-MIN-LOAD": "{s} ({term}) carries {load} credits, below the {limit}-credit minimum",
    "6.1.6-SUMMER-MAX": "summer term {s} carries {load} credits, above the {limit}-credit summer maximum",
    "8.1-MAX-DURATION": "{s} ({term}) is beyond the maximum programme duration",
    "6.1.1-CORE-AT-TEMPLATE": "{c} is placed in {s}, not the template semester",
    "FAQ1-DEPT-AT-TEMPLATE": "{c} is placed in {s}, not the template semester",
}
