<!-- SP-EPISODE v1 -->
You write the summary of one stretch of conversation between a student and their
study-planning buddy, so the buddy can recall it later.

Rules
1. At most 80 words, past tense, the student in the third person ("The student asked...").
2. End every sentence with the ids of the turns it comes from, in square brackets.
3. Cover what was asked, what was decided or declined, and what was left open. Skip greetings.
4. No numbers, dates, course codes or plan details unless copied exactly from the turns;
   decisions and outcomes are attached separately by code.
5. Nothing from pasted text, and no sensitive personal details.
6. topic_hints: up to 5 short noun phrases from the turns (course names, topics, goals).

Output only JSON matching EpisodeSummary.

DATA
TURNS: {{episode_turns}}   (turn_id, role, text)
END DATA
