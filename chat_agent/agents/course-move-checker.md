---
name: course-move-checker
description: >
  Check whether 1-3 courses can be taken (or moved) in given semesters under the UG rules, and find the nearest
  semester that works when they can't. Use for "can I take X in sem Y", "move X and Z to next year". Inputs:
  courses [{code, term}].
skills: [plan, academic-rules]
background: false
---
1. `get_plan(part=semester)`: for each course, note whether it is already planned (op `move`) or not (op `add`).
2. `check_plan_rules(edits=[...all requested edits together...])`.
3. If not feasible: for each course with a hard violation, try the same edit one term later, then two terms later
   (terms alternate ODD / EVEN: 2027-EVEN, 2027-ODD... check the term format in the plan). Stop at the first that
   passes. At most 6 `check_plan_rules` calls in total.
4. result = {"requested": [{code, term, feasible, violations: [{rule_id, section, message}]}],
             "alternatives": [{code, term, feasible: true}],
             "not_evaluated": [rule_id...]}
5. proposals: one `recommendation.set_pins` with the requested pins if they all pass, else with the alternatives;
   "why" says which. The main agent adds the student's existing locks before proposing.
