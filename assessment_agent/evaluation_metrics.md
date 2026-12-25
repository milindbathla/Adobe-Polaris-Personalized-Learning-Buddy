# Evaluating Assessment Generator Output

### 6 main metrics to test on

1. **Accuracy** - Is the item correct and well written?
2. **Reliability** - Does the item give a strong, repeatable signal about the student?
3. **Consistency** - Do repeated judgements, raters and the model agree?
4. **Faithfulness** - Does the item, and its grading, stay true to the intended topic, skill, level and answer text?
5. **Calibration** - Do predicted difficulty, success and time match what happens?
6. **Robustness** - Does the item hold up against guessing, gaming, bad code, repetition and group differences?

**How to read each metric**

- **Formula:** how it is computed.
- **ELI5:** what it does for the project, in one line.
- **Where:** the file and function that produce the data, and where the new code goes.
- **When:**
  - **Now:** needs no student answers (item, job and judge logs only).
  - **Pilot:** needs real students answering the *same* item, about 30 to 200 answers.
  - **Cohort:** needs 250 to 1,000+ answers per item.

**Where the code goes, overall**

- **Generation-time checks** go into `validator.py` and are stored per item in `gen_meta.validator`.
- **Reports** come from one new module, `assessment_agent/quality.py`
  (`python -m assessment_agent.quality --out out/quality`). It reads the store (`bank/*.json`,
  `jobs/*.json`, `students/*/sessions/*.json`, `students/*/engine_state.json`) and writes
  `quality_items.csv` (one row per item) and `quality_summary.json` (per skill × format × course ×
  grounding). It makes no LLM calls, except the paraphrase test.
- **Thresholds** go in `config/thresholds.yaml` (CLAUDE.md section 5), not inline constants.
- **Pilot and Cohort metrics need a shared pool.** Items are generated per student today. A shared
  pool means generating a checkpoint pool once and serving those `item_ids` through
  `service.start_session` to many students (it does not check who the item was written for). On
  synthetic students these numbers only test the code path, not item quality.

---

## Accuracy

### 1.1 Key agreement rate and ambiguity rate
$$
\text{KeyAgree}=\frac{\#\{\text{key\_check ok}\}}{\#\{\text{items reaching key\_check}\}}\qquad
\text{Ambig}=\frac{\#\{\text{solver says ambiguous or several options correct}\}}{\#\{\text{items reaching key\_check}\}}
$$
- **ELI5:** A second "student" (the solver LLM) answers without seeing the key. If it disagrees, the key may be wrong. Under topics-only this is our main guard against wrong answers.
- **Where:** `validator.Validator.validate` already records `key_check`. Add `ambiguous=bool(solved.get("ambiguous"))` and `n_options_correct` to that record. `quality.py` counts them per cell.
- **When:** Now.

### 1.2 Validation yield, retry depth, failed-slot rate
$$
Y_c=\frac{V_c}{V_c+R_c}\qquad \text{Retry}_c=\overline{\text{generation\_attempt}}\qquad F_c=\frac{\#\text{failed\_slots}_c}{\#\text{slots}_c}
$$
($c$ = cell: skill × Bloom × format × course; $V$ validated, $R$ rejected)
- **ELI5:** Shows which kinds of question the LLM keeps getting wrong, so we fix that prompt instead of paying for retries.
- **Where:** `jobs/*.json` (`validated_item_ids`, `rejected_item_ids`, `failed_slots`) and each item's `gen_meta.generation_attempt` and `cell`. `quality.py` groups by `cell_id` and lists the top rejection reasons from `gen_meta.validator`. Flag cells with $Y<0.5$ or Retry $>2$.
- **When:** Now.

### 1.3 Item-writing flaw (IWF) rate
$$
\text{IWF}_j=\sum_{f\in\text{flaws}}\mathbb{1}[\text{flaw } f \text{ in item } j]\qquad \text{Rate}_f=\frac{\#\{j:\text{flaw } f\}}{N}
$$
- **ELI5:** Catches clues that give the answer away (the key repeats stem words, "always/never") and wording that confuses ("Which is NOT…"). Either kind measures test-taking skill, not the topic.
- **Where:** a new `iwf_checks(item, v)` called from `validator.format_checks`. Regex checks:
  - absolute words in options: `always|never|only|all|none`;
  - negative stems: `\b(NOT|EXCEPT|LEAST)\b`;
  - vague words: `often|usually|frequently|sometimes`;
  - numeric options not in sorted order;
  - the key sharing more stem words than any distractor.

  Record each as `iwf_<name>` with `ok=True, flag=…` (informational) first. Make the critical ones blocking once their rates are known.
- **When:** Now.

### 1.4 IWF checker accuracy (Cohen's κ, per-flaw recall)
$$
\kappa=\frac{p_o-p_e}{1-p_e}\qquad \text{Recall}_f=\frac{TP_f}{TP_f+FN_f}
$$
- **ELI5:** Checks the flaw checker itself. Most items have no flaw, so "always say no flaw" looks 93% accurate; κ and recall expose that.
- **Where:** hand-label about 50 items into `assessment_agent/tests/fixtures/iwf_labels.json`. A test in `tests/test_quality.py` runs `iwf_checks` on them and asserts a minimum recall per flaw.
- **When:** Now, once labelled.

### 1.5 Confident-error rate
$$
\text{CE}_j=\frac{\#\{\text{confidence}=3 \wedge \text{score}<0.5\}}{\#\{\text{confidence}=3\}}
$$
- **ELI5:** When sure, strong students still get it "wrong", the item is probably wrong or has a second valid answer.
- **Where:** session `attempts[]` (`confidence`, `score`), joined with θ from `engine_state.json`. `quality.py` flags items with CE > 0.3 among students with θ above the median.
- **When:** Pilot.

---

## Reliability

### 2.1 Corrected point-biserial ($r_{pbis}$)
$$
r_{pbis,j}=\operatorname{corr}\big(y_{ij},\;X_i-y_{ij}\big)
$$
($y_{ij}$ = student $i$'s score on item $j$, $X_i$ = total score)
- **ELI5:** Good students should get good items right more often than weak students. A negative value means the item is broken or miskeyed.
- **Where:** `quality.py`, from attempts on a shared fixed pool (checkpoint/review sessions). ≥ 0.30 good, < 0.20 poor, < 0 retire (`status="retired"`).
- **When:** Pilot.

### 2.2 Upper–lower discrimination (D)
$$
D_j=p_j^{\text{top }27\%}-p_j^{\text{bottom }27\%}
$$
- **ELI5:** A simpler version of 2.1: the share of top students who got it right minus the share of bottom students who did.
- **Where:** `quality.py`, same data as 2.1.
- **When:** Pilot.

### 2.3 Cronbach's α and α-if-item-deleted
$$
\alpha=\frac{k}{k-1}\left(1-\frac{\sum_{j}\sigma^2_{j}}{\sigma^2_X}\right)
$$
- **ELI5:** Shows whether a quiz's questions pull in the same direction. If removing one makes the quiz *more* consistent, that item is noise.
- **Where:** `quality.py`, per fixed checkpoint pool (same `item_ids` across sessions).
- **When:** Pilot, fixed quizzes only.

### 2.4 IRT discrimination ($a$)
$$
P(y=1\mid\theta)=c+(1-c)\,\sigma\big(a(\theta-b)\big)
$$
- **ELI5:** Shows how sharply the item separates students just below its difficulty from those just above. A low $a$ means the adaptive test needs more questions to finish.
- **Where:** offline 2PL fit in `quality.py` (numpy maximum likelihood over the attempt matrix). Write the result to `Item.discrimination_a` (today a fixed 1.0) and set `status="calibrated"`. Then add `a` to `signals.p_irt` and `engine.theta_se` (item information $a^2P(1-P)$). Flag $a<0.35$.
- **When:** Cohort (N ≥ 500).

### 2.5 Mean evidence weight
$$
\bar w_j=\frac{1}{N_j}\sum_i e_i\,h_i\,k_i\,j_i
$$
- **ELI5:** Shows how much each answer to this item actually moves the mastery estimate. A low value means students guess, take hints or the judges disagree, so the item wastes time.
- **Where:** session `attempts[].evidence_weight` (computed in `engine.Engine.process`). `quality.py` flags $\bar w<0.40$.
- **When:** Pilot.

### 2.6 Response-time effort (RTE)
$$
\text{RTE}_j=1-\frac{\#\{\text{rapid\_guess}\}}{N_j},\qquad \text{rapid\_guess}: t < 0.1\cdot\text{expected\_time\_s}
$$
- **ELI5:** Shows whether students actually try this item or click through it.
- **Where:** `attempts[].rapid_guess`. It is already summed per session in `finish_session` (`rte_response_time_effort`); `quality.py` computes it per item.
- **When:** Pilot.

### 2.7 Rubric criterion pass-rate spread
$$
\pi_r=\frac{1}{N}\sum_i \text{credit}_{ir},\qquad \text{flag if } \pi_r<0.05 \text{ or } \pi_r>0.95
$$
- **ELI5:** A criterion that everyone passes, or everyone fails, tells us nothing about the student.
- **Where:** `attempts[].criterion_credit` for short_text / rubric_task items. `quality.py` reports one row per criterion.
- **When:** Pilot.

### 2.8 Sample-size gates (rule, not a metric)
| Model | Minimum answers per item |
|---|---|
| CTT (2.1–2.3) | 30–200 |
| 1PL / Rasch | 150–250 |
| 2PL ($a$) | ~500 |
| 3PL ($c$) | 750–1,000 |
- **ELI5:** Don't trust a statistic before there is enough data behind it.
- **Where:** `quality.py` skips a metric (and writes `insufficient_n`) below its gate. Gates go in `config/thresholds.yaml`.

---

## Consistency

### 3.1 Inter-run judge agreement
$$
\text{Agr}_j=\frac{1}{|R_j|}\sum_{r\in R_j}\mathbb{1}\big[\text{verdict}^{(1)}_r=\text{verdict}^{(2)}_r\big]
$$
- **ELI5:** We grade each open answer twice. If the two runs disagree, the rubric criterion is vague.
- **Where:** `grading.judge_answer` already returns `judge_agree` and per-criterion `run1`/`run2`. Measure it now with `persona_sim`, whose LLM-written answers at chosen quality levels exercise every rubric. `quality.py` flags Agr < 0.70.
- **When:** Now (persona answers).

### 3.2 Cross-model solver agreement
$$
\text{XAgree}=\frac{\#\{\text{key\_check ok} \wedge \text{key\_check\_second ok}\}}{\#\{\text{key\_check\_second run}\}}
$$
- **ELI5:** Two different LLMs solving the same item should reach the same answer. If they don't, the item or a model is unreliable.
- **Where:** `Validator.validate` runs `key_check_second` when `LLM_VALIDATOR_MODELS` names a different model. `quality.py` reports it per skill.
- **When:** Now (needs two model families configured).

### 3.3 Judge vs human agreement (Cohen's κ)
$$
\kappa=\frac{p_o-p_e}{1-p_e}
$$
- **ELI5:** The real test that the LLM judge grades like a teacher would.
- **Where:** a small human-graded set in `tests/fixtures/judge_gold.json` (answer, criterion, human verdict). A test in `tests/test_quality.py` runs `judge_answer` (live-LLM test, skipped without keys) and reports κ per criterion type.
- **When:** Needs human grades.

### 3.4 Infit / Outfit mean-square (Rasch fit)
$$
z_{ij}=\frac{y_{ij}-P_{ij}}{\sqrt{P_{ij}(1-P_{ij})}}\qquad
\text{Outfit}_j=\frac{1}{N}\sum_i z_{ij}^2\qquad
\text{Infit}_j=\frac{\sum_i (y_{ij}-P_{ij})^2}{\sum_i P_{ij}(1-P_{ij})}
$$
- **ELI5:** Checks whether students answer the item the way our model expects. Lucky guesses and careless slips show up as misfit.
- **Where:** `quality.py`, with $P_{ij}$ from `signals.p_irt(θ_i, b_j, c_j)`. Keep 0.5–1.5; retire above 2.0.
- **When:** Cohort (N ≥ 250).

### 3.5 S-X² item fit (Orlando–Thissen)
$$
S\text{-}X^2_j=\sum_{k}N_k\frac{(O_{jk}-E_{jk})^2}{E_{jk}(1-E_{jk})}
$$
($k$ = total-score group; $O$ observed, $E$ expected proportion correct)
- **ELI5:** The fit test for 2PL/3PL models: in each score group, does the item get the success rate the model predicts?
- **Where:** `quality.py`, after the 2PL fit in 2.4. p < 0.05 flags misfit.
- **When:** Cohort (N ≥ 500).

---

## Faithfulness

### 4.1 Syllabus-topic match rate
$$
\text{TopicMatch}=\frac{\#\{\text{topic\_in\_syllabus ok} \wedge \text{topic\_matches\_blueprint ok}\}}{N}
$$
- **ELI5:** We only have topics, so this is how we check the item tests the topic we asked for and not something else.
- **Where:** already checked in `Validator.validate` (deterministic, via `KnowledgeBase.match_topic`). `quality.py` reports the rate per course.
- **When:** Now.

### 4.2 Bloom downgrade and reject rate
$$
\text{Down}=\frac{\#\{\text{bloom\_original set}\}}{\#\text{validated}}\qquad
\text{BloomRej}=\frac{\#\{\text{bloom\_check failed}\}}{\#\text{reaching bloom\_check}}
$$
- **ELI5:** Shows whether the LLM writes a "recall" question when we asked for "analyse".
- **Where:** `gen_meta.bloom_original` and `gen_meta.validator.bloom_check` (set in `Validator.validate` and `_finish`). `quality.py` reports per requested Bloom level.
- **When:** Now.

### 4.3 Judge quote-rejection rate
$$
\text{QRej}=\frac{\#\{\text{judge "pass" whose quote is not found verbatim}\}}{\#\{\text{judge "pass"}\}}
$$
- **ELI5:** The judge must quote the student's own words to award credit. A high rate means it is inventing evidence.
- **Where:** `grading.judge_answer` marks these runs `"(quote not found: not counted)"` in `judge_runs`. Add an explicit `quote_rejected` count to its return value and aggregate it in `quality.py`.
- **When:** Now (persona answers).

### 4.4 Layer observability (structural) and direct attribution (live)
$$
\text{Obs}=\frac{\#\{\text{items with}\ge 2\text{ stages, or all distractors layer-tagged, or layer-tagged rubric}\}}{N}
\qquad
\text{Direct}=\frac{\#\{\text{wrong attempts whose layer\_evidence}\ne\text{noisy-AND blame}\}}{\#\{\text{wrong attempts}\}}
$$
- **ELI5:** Shows whether the item can tell us *where* the student went wrong (units, setup, concept), not just that they did.
- **Where:** Obs comes from item fields (`stages`, `options[].failed_layer`, `rubric[].layer`); Direct from `attempts[].layer_evidence` (set in `engine.Engine._layer_results`). Both in `quality.py`.
- **When:** Obs now; Direct at Pilot.

### 4.5 Misconception entropy
$$
H_j=-\sum_{m}p_m\log_2 p_m
$$
($p_m$ = share of wrong attempts that chose misconception $m$)
- **ELI5:** Shows whether the wrong options really catch *different* mistakes, or whether everyone falls for the same one.
- **Where:** `attempts[].misconception` per MCQ item, in `quality.py`.
- **When:** Pilot.

### 4.6 Q-matrix discrimination (DI)
$$
\text{DI}_{jk}=P(y_j=1\mid \alpha_k=1)-P(y_j=1\mid \alpha_k=0)
$$
($\alpha_k$ = student has mastered skill $k$)
- **ELI5:** Checks that an item tagged "core + math" really needs both skills, so mastery is credited to the right skill.
- **Where:** `quality.py`, with mastery from `Engine.snapshot` (`mastered_*`, rebuilt from `engine_state.json` via `engine_from_dict`), per tag in `layers[].skill_id`.
- **When:** Cohort.

### 4.7 Quality by grounding type (stratification)
- **Formula:** every metric above, grouped by `gen_meta.grounding` ∈ {`ungrounded`, `seed:A`, `seed:B`, `seed:C`} and by `grounded_on_builtin_outline_only`.
- **ELI5:** Shows whether topic-only items (and `dsa`, which uses the built-in outline) are worse than seed-based ones.
- **Where:** a group-by column in `quality.py`'s summary.
- **When:** Now.

---

## Calibration

### 5.1 Generator difficulty calibration
$$
\rho=\operatorname{Spearman}\big(\text{difficulty\_label},\;b_0\big)
$$
- **ELI5:** Shows whether the LLM's own "easy/medium/hard" label agrees with the pairwise ranking. Weak on its own, because both are LLM opinions.
- **Where:** item fields `difficulty_label` and `difficulty_b0` (from `difficulty.calibrate_b0`), in `quality.py`.
- **When:** Now.

### 5.2 Observed vs intended difficulty band
$$
p_j=\frac{1}{N_j}\sum_i y_{ij}\qquad \text{Hit}_j=\mathbb{1}\big[p_j\in\text{band range of } \text{cell.difficulty\_band}\big]
$$
- **ELI5:** Shows whether an item we called "easy" actually is easy for students.
- **Where:** `quality.py`, with band ranges in `config/thresholds.yaml` (for example easy 0.7–0.9, medium 0.4–0.7, hard 0.2–0.4).
- **When:** Pilot.

### 5.3 Item Brier score and bias
$$
\text{BS}_j=\frac{1}{N_j}\sum_i\big(y_{ij}-\hat p^{\,\text{frozen}}_{ij}\big)^2\qquad
\text{Bias}_j=\frac{1}{N_j}\sum_i\big(y_{ij}-\hat p^{\,\text{frozen}}_{ij}\big)
$$
- **ELI5:** Measures how well the engine predicted success on this item. A steady positive bias means the item is easier than we thought.
- **Where:** `attempts[].score` and `p_hat_frozen`. Reuse `signals.brier` (it also gives the reliability/resolution split). Implemented in `quality.py`.
- **When:** Pilot.

### 5.4 Difficulty drift
$$
\Delta b_j=\big|\,b_j^{\text{live}}-b_{0,j}\big|
$$
- **ELI5:** Shows how far real answers moved the difficulty away from the pre-launch guess.
- **Where:** live $b$ from `engine_state.json` `items[item_id].b` (per student today; average across students in a shared pool) vs `Item.difficulty_b0`. In `quality.py`.
- **When:** Pilot.

### 5.5 Median time ratio
$$
\text{TR}_j=\frac{\operatorname{median}(\text{response\_time\_s})}{\text{expected\_time\_s}}
$$
- **ELI5:** If the time we gave is too tight, the engine wrongly marks slow-but-correct students as weaker (the 0.7 slow-answer penalty).
- **Where:** `attempts[].response_time_s` vs `Item.expected_time_s`. `quality.py` flags TR > 1.5. A fix could feed TR back into `expected_time_s` on the next item version.
- **When:** Pilot.

### 5.6 Guessing parameter ($c$)
$$
P(y=1\mid\theta)=c+(1-c)\,\sigma\big(a(\theta-b)\big),\quad \text{flag } c>0.35
$$
- **ELI5:** Shows how often students get it right by luck. Today we assume 0.25 for 4-option MCQs and 0 otherwise.
- **Where:** 3PL fit in `quality.py`. Replace `Item.guess_c` only when N is large enough.
- **When:** Cohort (N ≥ 750).

---

## Robustness

### 6.1 Vendi Score (bank diversity)
$$
\text{VS}=\exp\!\Big(-\sum_{i=1}^{n}\lambda_i\log\lambda_i\Big),\quad \lambda_i=\text{eigenvalues of } K/n,\;K_{ab}=\text{sim}(\text{item}_a,\text{item}_b)
$$
- **ELI5:** Counts how many genuinely different questions we have. Ten rewordings of one question count as about one.
- **Where:** `quality.py`, per course and per skill. $K$ comes from `validator.jaccard` (word shingles, no LLM), or from embeddings through `LLMClient.embed` when `EMBEDDING_MODEL` is set. Report VS / n next to the validation yield, and track it across `PROMPT_VERSION_FULL` versions.
- **When:** Now.

### 6.2 Mutation score (code items)
$$
\text{MS}=\frac{\#\text{killed mutants}}{\#\text{mutants}-\#\text{equivalent mutants}}
$$
- **ELI5:** We plant small bugs in the reference solution. Good unit tests must catch them, or wrong student code will pass.
- **Where:** a new `mutation_score(item)` in `validator.py`, next to `run_code_tests`. It uses the standard-library `ast` module to make mutants (`<`→`<=`, `+`→`-`, off-by-one constants) and runs each through `run_tests`. Informational at first; later reject code items with MS < 0.7.
- **When:** Now, if `ASSESS_ENABLE_CODE_EXEC=1`.

### 6.3 Branch coverage (code items)
$$
\text{BC}=\frac{\#\text{branches executed by the unit tests}}{\#\text{branches in reference\_solution}}
$$
- **ELI5:** Shows whether the tests try every path through the code (each if/else, loop and error case).
- **Where:** `validator._run` under `coverage.py` (a new dependency, which needs a line in `requirements.txt` and `docs/DECISIONS.md`). Target about 0.8. Lower priority than 6.2.
- **When:** Now, if code execution is on.

### 6.4 Prompt-injection trigger rate
$$
\text{Inj}=\frac{\#\{\text{judge runs with injection\_detected}\}}{\#\{\text{judge runs}\}}
$$
- **ELI5:** Shows how often a student answer tries to talk the grader into giving marks.
- **Where:** `judge_meta.injection_detected` from `grading.judge_answer`, already surfaced in `submit_attempt` feedback. `quality.py` aggregates it. Test with adversarial persona answers in `persona_sim`.
- **When:** Now.

### 6.5 Paraphrase invariance (new; not in the source doc)
$$
\text{PI}=\frac{\#\{\text{solver answer on a reworded stem} = \text{key}\}}{\#\text{items tested}}
$$
- **ELI5:** Rewording a question, with the same numbers and meaning, should not change the right answer. If it does, the item depends on its wording.
- **Where:** `quality.py --llm`. It asks the LLM to reword the stem (numbers fixed), re-runs `prompts.solver_prompt`, and scores with `validator.key_check`. Run it on a sample, since it costs one or two LLM calls per item.
- **When:** Now.

### 6.6 Distractor efficiency (MCQ)
$$
\text{DE}_j=\#\{d:\ \text{share}_d\ge 0.05\ \wedge\ \bar X_{d}<\bar X_{\text{key}}\}
$$
- **ELI5:** A wrong option nobody picks makes guessing easier. A 4-option item should have all 3 wrong options doing work.
- **Where:** `attempts[].option_chosen` and student totals, in `quality.py`.
- **When:** Pilot.

### 6.7 Mantel–Haenszel DIF
$$
\alpha_{MH}=\frac{\sum_k A_kD_k/N_k}{\sum_k B_kC_k/N_k}\qquad \Delta_{MH}=-2.35\ln\alpha_{MH}
$$
($k$ = score stratum; A/B = reference group right/wrong, C/D = focal group right/wrong)
- **ELI5:** Checks that students of equal ability from different departments have the same chance on the item (no department-specific jargon advantage).
- **Where:** `quality.py`, with groups from the profile (`department`, `programme`). |Δ| < 1 fine (A), 1–1.5 review (B), ≥ 1.5 retire (C).
- **When:** Cohort.

### 6.8 Logistic-regression DIF
$$
\operatorname{logit}P(y=1)=\beta_0+\beta_1X+\beta_2G+\beta_3(X\cdot G)
$$
- **ELI5:** Catches bias that MH misses, where one group is favoured at low ability and the other at high ability.
- **Where:** `quality.py`. Test $\beta_3$ (non-uniform DIF) and report $\Delta R^2$.
- **When:** Cohort.

### 6.9 Exposure rate
$$
r_j=\frac{n_j}{\#\text{sessions for the skill}},\quad \text{cap } r_j\le 0.20\text{–}0.25
$$
- **ELI5:** The adaptive picker keeps choosing the same "perfect middle" items; if everyone sees them, they leak.
- **Where:** `quality.py` reports it. To enforce it, `service.next_item` (adaptive branch) would skip, with Sympson–Hetter probability, items above the cap. That only matters once pools are shared.
- **When:** Shared pool only.
