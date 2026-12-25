# Calendar Object: Comprehensive Pure-JSON Architecture & Implementation Blueprint

This document specifies the complete architecture, implementation roadmap, module integration contracts, JSON schemas, and testing strategies for the **Calendar Object** using **Pure JSON files (`.json`)** as the sole persistence mechanism.

---

## 1. System Architecture (Pure JSON Storage)

The **Calendar Object** is the sole authority on time for the entire Learning Buddy system. It runs on an **in-memory active working set** loaded from and persisted to **JSON files** on disk.

```mermaid
flowchart TD
    subgraph Storage ["Pure JSON File Storage"]
        S1["data/seeds/academic_calendar.json"]
        S2["data/seeds/course_timetables.json"]
        S3["data/seeds/competitive_exams.json"]
        S4["data/students/{id}/calendar.json"]
        S5["data/students/{id}/preferences.json"]
    end

    subgraph MemoryEngine ["In-Memory Calendar Engine"]
        JSONLoader["JSON File Loader & Deserializer"]
        AtomicWriter["Atomic JSON Writer<br/>(Write .tmp -> Atomic Rename)"]
        ActiveEvents["Active Events Cache (RAM)<br/>dict[event_id, CalendarEvent]"]
        HistoryEvents["Event History Archive (RAM)<br/>list[CalendarEvent]"]
        IntervalEngine["Interval & Recurrence Engine<br/>(1D Sweep-Line, RRULE Expansion)"]
        LockManager["Lock & Guardrail Enforcer<br/>(HARD / SOFT / FLEXIBLE)"]
        DryRun["Dry-Run Transaction Simulator"]
        EventBus["In-Memory Event Bus (Pub-Sub)"]
    end

    subgraph DownstreamModules ["Downstream Modules"]
        WeeklySched["Weekly Scheduler (Plan Assembler)"]
        AssessEng["Assessment Engine"]
        ReplanOrch["Replan Orchestrator"]
        Agent["Conversation Agent (LLM)"]
    end

    Storage --> JSONLoader
    JSONLoader --> ActiveEvents
    JSONLoader --> HistoryEvents
    ActiveEvents <--> IntervalEngine
    ActiveEvents <--> LockManager
    ActiveEvents <--> DryRun
    
    IntervalEngine -->|free_slots, load_curve| WeeklySched
    IntervalEngine -->|free_slots, blackouts| AssessEng
    LockManager <--> Agent
    DryRun <--> Agent
    
    WeeklySched -->|write STUDY_BLOCK| ActiveEvents
    AssessEng -->|write ASSESSMENT| ActiveEvents
    ActiveEvents -.->|Persist on mutation| AtomicWriter
    HistoryEvents -.->|Persist on mutation| AtomicWriter
    AtomicWriter -.-> S4
    ActiveEvents -.->|Emit calendar.changed, event.missed| EventBus
    EventBus --> ReplanOrch
```

---

## 2. Directory & JSON File Organization

```
data/
├── seeds/                              # Read-only static & admin feeds
│   ├── academic_calendar.json          # Term dates, mid-sem/end-sem, holidays
│   ├── course_timetables.json          # Slot definitions & recurring lecture rules
│   └── competitive_exams.json          # GATE, GRE, CAT dates & prep lead days
└── students/
    └── {student_id}/
        ├── preferences.json            # hours_per_week, preferred study windows
        └── calendar.json               # Full student calendar (active + history)
```

---

## 3. Pure JSON Data Schemas & Sample Payloads

### 3.1 Student Calendar File (`data/students/{student_id}/calendar.json`)

> `data/students/` is the student folder of a store created with an explicit `base_data_dir`. By default the store reads students from `data/student_state/samples/calendar/` at the repo root (seeds stay in `calander object/data/seeds/`); pass `students_dir` to override.
The student's calendar file stores both active commitments and version history for auditability and diffs.

```json
{
  "student_id": "S1024",
  "version": 14,
  "last_updated": "2027-02-10T14:30:00Z",
  "active_events": [
    {
      "event_id": "evt_course_che213_q2",
      "type": "COURSE",
      "subtype": "QUIZ",
      "title": "CHE213 Quiz 2",
      "start": "2027-02-18T10:00:00+05:30",
      "end": "2027-02-18T11:00:00+05:30",
      "all_day": false,
      "rrule": null,
      "busy": "BUSY",
      "lock": "HARD",
      "links": {
        "course_code": "CHE213",
        "topic_ids": ["t_diffusion", "t_distillation"],
        "skill_ids": ["sk_sep_design"],
        "goal_ids": []
      },
      "prep": {
        "lead_days": 5,
        "est_hours": 4.0
      },
      "impact": {
        "goal_hours_factor": 0.5
      },
      "status": "SCHEDULED",
      "source": "COURSE_SEED",
      "created_by": "SYSTEM",
      "plan_version": null,
      "version": 1,
      "valid_from": "2027-01-05T09:00:00Z",
      "invalid_at": null
    },
    {
      "event_id": "evt_study_distill_01",
      "type": "STUDY_BLOCK",
      "subtype": "PRACTICE",
      "title": "Distillation Stage Calculation Practice",
      "start": "2027-02-16T18:00:00+05:30",
      "end": "2027-02-16T19:30:00+05:30",
      "all_day": false,
      "rrule": null,
      "busy": "BUSY",
      "lock": "FLEXIBLE",
      "links": {
        "course_code": "CHE213",
        "topic_ids": ["t_distillation"],
        "skill_ids": ["sk_sep_design"],
        "goal_ids": ["g_core_che"]
      },
      "prep": { "lead_days": 0, "est_hours": 0.0 },
      "impact": { "goal_hours_factor": 1.0 },
      "status": "SCHEDULED",
      "source": "PLANNER",
      "created_by": "SYSTEM",
      "plan_version": 7,
      "version": 1,
      "valid_from": "2027-02-10T12:00:00Z",
      "invalid_at": null
    }
  ],
  "event_history": [
    {
      "event_id": "evt_study_distill_01",
      "title": "Distillation Reading",
      "version": 0,
      "valid_from": "2027-02-08T10:00:00Z",
      "invalid_at": "2027-02-10T12:00:00Z",
      "status": "RESCHEDULED"
    }
  ]
}
```

### 3.2 Academic Calendar Seed (`data/seeds/academic_calendar.json`)
```json
{
  "academic_year": "2026-2027",
  "events": [
    {
      "event_id": "acad_even_2027",
      "title": "Even Semester 2027",
      "type": "ACADEMIC",
      "start": "2027-01-04T00:00:00+05:30",
      "end": "2027-05-08T23:59:59+05:30",
      "all_day": true,
      "is_blackout": false,
      "lock": "HARD"
    },
    {
      "event_id": "acad_midsem_even_2027",
      "title": "Mid-Semester Examinations",
      "type": "ACADEMIC",
      "start": "2027-02-22T00:00:00+05:30",
      "end": "2027-02-28T23:59:59+05:30",
      "all_day": true,
      "is_blackout": true,
      "lock": "HARD"
    },
    {
      "event_id": "acad_endsem_even_2027",
      "title": "End-Semester Examinations",
      "type": "ACADEMIC",
      "start": "2027-04-26T00:00:00+05:30",
      "end": "2027-05-06T23:59:59+05:30",
      "all_day": true,
      "is_blackout": true,
      "lock": "HARD"
    }
  ]
}
```

### 3.3 Course Timetables Seed (`data/seeds/course_timetables.json`)
```json
{
  "slot_definitions": {
    "SLOT_A": {
      "rrule": "FREQ=WEEKLY;BYDAY=MO,WE,TH;UNTIL=20270425T235959Z",
      "start_time": "09:00:00",
      "end_time": "09:55:00"
    },
    "SLOT_B": {
      "rrule": "FREQ=WEEKLY;BYDAY=TU,FR;UNTIL=20270425T235959Z",
      "start_time": "10:00:00",
      "end_time": "11:15:00"
    },
    "SLOT_LAB_1": {
      "rrule": "FREQ=WEEKLY;BYDAY=WE;UNTIL=20270425T235959Z",
      "start_time": "14:00:00",
      "end_time": "17:00:00"
    }
  },
  "courses": [
    {
      "course_code": "CHE213",
      "title": "Fluid Mechanics",
      "slot": "SLOT_A",
      "dept": "ChE",
      "instructor": "Prof. Sharma"
    },
    {
      "course_code": "CHE214",
      "title": "Fluid Mechanics Lab",
      "slot": "SLOT_LAB_1",
      "dept": "ChE",
      "instructor": "Prof. Verma"
    }
  ]
}
```

### 3.4 Competitive Exams Seed (`data/seeds/competitive_exams.json`)
```json
{
  "exams": [
    {
      "exam_id": "gate_2028",
      "name": "GATE 2028",
      "stage": "EXAM",
      "registration_open": "2027-08-25",
      "registration_close": "2027-09-29",
      "exam_date": "2028-02-05",
      "goal_tags": ["core_che", "ms_india"],
      "prep_lead_days": 90,
      "source_url": "https://gate.ac.in"
    },
    {
      "exam_id": "gre_general",
      "name": "GRE General",
      "stage": "EXAM",
      "registration_open": "2027-01-01",
      "registration_close": "2027-12-31",
      "exam_date": "2027-07-15",
      "goal_tags": ["ms_abroad"],
      "prep_lead_days": 45,
      "source_url": "https://ets.org/gre"
    }
  ]
}
```

---

## 4. File I/O Safety & Atomic Write Protocol

Writing JSON files directly can cause corruption if the process crashes mid-write. We use an **Atomic Temporary Swap** protocol:

```text
Algorithm atomic_write_json(file_path, data):
  1. temp_file = file_path + ".tmp"
  2. Open temp_file and write formatted JSON string (indent=2).
  3. Flush file buffer and sync to disk (fsync).
  4. Close temp_file.
  5. Atomically rename temp_file to file_path (os.replace).
```
* **Why this works:** The OS-level rename (`os.replace`) is an atomic operation on all modern filesystems (NTFS on Windows, ext4/APFS on Unix). Any reader will see either the old valid JSON or the new valid JSON, **never a partially written or corrupted JSON file**.

---

## 5. In-Memory Working Set & Tool APIs

### 5.1 Lifecycle: Load, Query, Modify, Save
1. **On Startup:**
   * Load `academic_calendar.json`, `course_timetables.json`, and `competitive_exams.json` into memory.
   * Load `data/students/{id}/calendar.json` into `active_events` dictionary.
2. **On Query (`calendar.query`, `free_slots`, `conflicts`, `load_curve`):**
   * Executes entirely in RAM using dictionary lookups and 1D interval arithmetic. Zero file reads.
3. **On Mutation (`create_event`, `update_event`, `cancel_event`):**
   * Enforces lock rules (`HARD` vs `SOFT` vs `FLEXIBLE`).
   * Verifies `expected_version` (optimistic locking in memory).
   * In-place update: archives old version to `event_history`, puts new version in `active_events`.
   * Invokes `atomic_write_json` to persist the updated JSON file.
   * Publishes `calendar.changed` on the event bus.
4. **On Dry Run (`calendar.propose_changes`):**
   * Clones `active_events` in memory, simulates additions/moves, checks conflicts, and returns diff without writing to disk.

---

## 6. Comprehensive Testing Plan for Pure JSON

### 6.1 Unit Tests (Using Temp Dirs & JSON Fixtures)

| Test ID | Test Name | Target Behavior | Expected Result |
|---|---|---|---|
| **UT-01** | `test_json_deserialization` | Load valid `calendar.json` fixture | Valid Pydantic models loaded into RAM with enums and datetimes parsed. |
| **UT-02** | `test_atomic_json_write` | Write updated calendar to disk | File updated without corrupting syntax; `.tmp` file is cleaned up. |
| **UT-03** | `test_bitemporal_archive_in_json` | Update title on existing active event | Old version moved to `event_history` with `invalid_at`; active list updated with `version = 2`. |
| **UT-04** | `test_optimistic_locking_json` | Two updates with same `expected_version` | First write succeeds; second write raises `ConcurrencyConflictError` and leaves JSON untouched. |
| **UT-05** | `test_hard_lock_guard_json` | Agent attempts to modify institute exam | Throws `LockViolationError`; JSON file remains unchanged. |
| **UT-06** | `test_corrupt_json_fallback` | Attempt to load broken JSON (e.g. truncated file) | System raises `JSONDecodeError` with clean line/column traceback; fallback to backup. |

### 6.2 Derived Views Algorithmic Tests (Pure RAM)
* **`test_free_slots_sweep_line`:** Verify that subtracting a 10:00–12:00 class and 14:00–16:00 lab from an 08:00–18:00 window yields exactly three 120-minute free slots.
* **`test_load_curve_exam_dampening`:** Verify that 25 hours of `HARD` exams in a week lowers `goal_hours_factor` to `0.50`.
* **`test_deadline_prep_reservation`:** Verify that an exam 7 days away with 5 lead days reserves study hours in the horizon view.
* **`test_conflict_detection`:** Verify that overlapping `BUSY` events in memory are detected.

### 6.3 End-to-End Simulation Workflows
1. **Weekend Hackathon Relocation Workflow:**
   * Agent calls `calendar.propose_changes(dry_run=True)`.
   * Simulator clones memory, detects overlap with 2 study blocks, and returns preview diff.
   * Student confirms; agent calls `calendar.create_event()`.
   * New event added to `active_events`, atomic write saves `calendar.json`, and `calendar.changed` bus event fires.
2. **Missed Assessment Auto-Recovery:**
   * Clock advances past uncompleted quiz block.
   * Temporal auditor detects expired event, changes status to `MISSED`, archives old version into `event_history`, saves `calendar.json`, and emits `event.missed`.

---

## 7. Refactor (Based on Design Review Feedback)

This section maps the design review feedback to concrete refactoring actions required in our `calander object/` implementation (`src/` and `data/`).

### 7.1 What Already Aligns Well ("What's Genuinely Good")
* **Event records with prep lead time:** Already implemented via `EventPrep(lead_days, est_hours)` in [`src/models.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/models.py) and scanned by `calculate_deadline_horizon()` in [`src/derived_views.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/derived_views.py).
* **Direct UI / Week-Editor APIs (Breaking the "Student only talks to LLM" pattern):** Implemented in [`src/api.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/api.py) via `/api/student/{student_id}/events` and `/api/calendar/*`, allowing the Plan Board and Week Editor UI to interact directly with the deterministic Calendar Engine without going through the LLM.

---

### 7.2 Required Refactors in `calander object/`

#### Refactor 1: GRE / TOEFL Target Dates vs. Fixed Exam Dates (*Calendar Notes*)
* **Feedback:** *"GRE and TOEFL have no fixed dates, so the student sets a target."*
* **Current Issue in Implementation:** In [`data/seeds/competitive_exams.json`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/data/seeds/competitive_exams.json) and `JSONCalendarStore.load_seed_files()`, `"gre_general"` is seeded with a fixed `"exam_date": "2027-07-15T10:00:00+05:30"` and pushed as a global `HARD` event (`student_id="ALL"`).
* **Refactor Plan:**
  1. In `competitive_exams.json`, add `"scheduling_mode": "FIXED" | "ROLLING_TARGET"`. Set `"exam_date": null` and `"scheduling_mode": "ROLLING_TARGET"` for GRE and TOEFL.
  2. In [`src/json_store.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/json_store.py), only auto-create global `HARD` seed events for `"FIXED"` exams (like GATE/CAT).
  3. Add a helper `CalendarService.set_student_exam_target(student_id, exam_id, target_date)` that creates a student-owned `COMPETITIVE_EXAM` milestone (`lock="SOFT"` or student-owned `"HARD"`) on the student's chosen target date with `prep.lead_days`.

#### Refactor 2: Add MS Abroad Application Deadlines (*Calendar Notes*)
* **Feedback:** *"For MS abroad, application deadlines are the milestone that matters, and they're missing."*
* **Current Issue in Implementation:** `data/seeds/` has no application deadline milestones for the `ms_abroad` goal (e.g., SOP/LOR readiness, early/regular university application cut-offs).
* **Refactor Plan:**
  1. Add `application_milestones` to `data/seeds/competitive_exams.json` (or a dedicated `goal_milestones.json` seed) containing dated `ms_abroad` milestones (e.g., Fall Application Deadline Dec 1 / Dec 15, GRE Score Submission Window, LOR Request Window) with `goal_tags: ["ms_abroad"]` and `prep_lead_days`.
  2. Filter seed milestones in `CalendarService.query()` and `deadline_horizon()` by the student's active `goal_ids` so only relevant goal milestones appear on their horizon.

#### Refactor 3: Mandatory Topic Mapping on Roadmap Tasks & Study Events (*Calendar Notes + Must-Fix #2 & #3*)
* **Feedback:**
  * *"Roadmap 'weekly tasks' go into the planner without being mapped to topics, so the buddy can't assess them or avoid repeating them."*
  * *"Mastery lives on skills, not topics... Questions should test topics, and skill levels should roll up from topic levels."*
  * *"A skill is made of topics, and every resource covers topics at some level, for some time cost."*
* **Current Issue in Implementation:**
  * In [`src/models.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/models.py), `EventLinks.topic_ids` defaults to an empty list `[]` even for `STUDY_BLOCK`, `ASSESSMENT`, and `CAREER` roadmap tasks.
  * In [`src/derived_views.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/derived_views.py), `calculate_deadline_horizon()` returns `course_code` but omits `topic_ids`!
* **Refactor Plan:**
  1. Add a Pydantic `@model_validator` on `CalendarEvent` in [`src/models.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/models.py) enforcing that events of type `STUDY_BLOCK`, `ASSESSMENT`, or `CAREER` (when `subtype == "ROADMAP_TASK"`) **must have at least one `topic_id` in `links.topic_ids`**.
  2. Update `calculate_deadline_horizon()` in [`src/derived_views.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/derived_views.py) to include `"topic_ids": ev.links.topic_ids` in every returned horizon item so the Weekly Scheduler and Assessment Engine know the exact topics to schedule and test.

#### Refactor 4: Campus Opportunities "Pointed To, Not Tracked" (*What's Good / PS Alignment*)
* **Feedback:** *"Campus opportunities 'pointed to, not tracked', straight from the PS."*
* **Current Issue in Implementation:** In [`src/models.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/models.py), all events default to `busy = BusyStatus.BUSY`. If campus opportunity seeds (hackathons, club sessions, lectures) are loaded as `BUSY`, they block study slots even when the student hasn't opted in.
* **Refactor Plan:**
  1. Distinguish between **Opportunity Pointers** (`type="CAMPUS"`, `subtype="OPPORTUNITY_POINTER"`, `busy="FREE"`, `lock="FLEXIBLE"`) and **Student-Committed Campus Events** (`busy="BUSY"`, `lock="SOFT"`).
  2. Opportunity pointers are surfaced in `calendar.query()` for awareness without consuming `free_slots` or tracking mastery unless the student explicitly opts in via the UI/Week Editor.

#### Refactor 5: Enrich Course Timetable Seeds & Auto-Expand Enrolled Courses (*Template & Rules Notes*)
* **Feedback:**
  * *"Course records also need timetable slot, week-by-week syllabus, assessment dates, workload hours and seat limits."*
  * *"'8 hrs per week' is a constraint for the weekly scheduler, not the semester solver."*
* **Current Issue in Implementation:**
  * [`data/seeds/course_timetables.json`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/data/seeds/course_timetables.json) is not yet loaded by `JSONCalendarStore.load_seed_files()`, and lacks `workload_hours`, `weekly_syllabus` (week $\to$ `topic_ids`), and `assessment_dates` (mid-sem, end-sem, quizzes with `topic_ids`).
  * `StudentPreferences.hours_per_week` in `data/student_state/samples/calendar/S1024/preferences.json` is not automatically read by `CalendarService` to cap weekly goal study minutes.
* **Refactor Plan:**
  1. Expand `data/seeds/course_timetables.json` with `ltpa` (using `L-T-P-A` per institute norms instead of `L-T-P-D`), `workload_hours`, `seat_limit`, `weekly_syllabus`, and `assessments` (each linked to `topic_ids`).
  2. Update `JSONCalendarStore.load_seed_files()` to generate recurring class `COURSE` events (`RRULE`) and `HARD` course assessment events for the student's enrolled courses.
  3. Add `CalendarService.get_weekly_budget(student_id, week_start, week_end)` that reads `preferences.json` (`hours_per_week`, `preferred_daily_window`), applies `load_curve` (`goal_hours_factor`), and returns both `free_slots` and the capped `target_study_minutes` for the Weekly Scheduler.

#### Refactor 6: Two-Phase Confirmation Gate on Agent Writes (*Must-Fix #5*)
* **Feedback:** *"A gate on memory writes. Chat 'captures' overrides with no check or confirmation."*
* **Current Issue in Implementation:** In [`src/api.py`](file:///c:/Users/AYUSH/Recommendation-system-and-calander/calander%20object/src/api.py) (`AgentToolRouter`), the LLM agent can pass `"student_requested": true` directly in `calendar.create_event` / `update_event` / `cancel_event` arguments without verifying that a human actually clicked "Confirm" in the UI.
* **Refactor Plan:**
  1. Remove self-asserted `"student_requested": true` from direct LLM tool execution on `HARD` / `SOFT` / `MISC` / `CAMPUS` writes.
  2. Require agent mutations on `SOFT` or student-owned events to go through `calendar.propose_changes()`, which stores a `pending_proposal` with a unique `proposal_id` in memory and returns `needs_confirmation: true`.
  3. Add a dedicated UI-only endpoint `POST /api/student/{student_id}/proposals/{proposal_id}/confirm` that only the student frontend can trigger to commit the pending proposal to `calendar.json`.

#### Refactor 7: Admin Edit $\to$ Re-Process Path & Weekly Adaptation Loop (*Must-Fix #5 & Patterns to Break*)
* **Feedback:**
  * *"The admin edit $\to$ re-process path the PS requires."*
  * *"It's a pipeline, but the product is a loop. The weekly evidence $\to$ re-plan loop, which is what Adaptation is scored on, never appears."*
* **Current Issue in Implementation:** `JSONCalendarStore.load_seed_files()` loads seed JSONs only once at startup; admin edits to `academic_calendar.json`, `course_timetables.json`, or `competitive_exams.json` do not trigger a reload or notify the Replan Orchestrator.
* **Refactor Plan:**
  1. Add `CalendarService.reload_admin_seeds()` (and `POST /api/calendar/admin/reload-seeds`) which re-reads `data/seeds/*.json`, diffs changed exam/timetable dates, updates affected active seed events, and publishes `kb.rebuilt` + `calendar.changed` (`trigger="ADMIN_EDIT"`) on the `EventBus`.
  2. Expose the Weekly Adaptation Loop endpoint/hook so that when `event.missed`, `calendar.changed`, or `evidence.recorded` fires, the Weekly Scheduler immediately re-allocates the rolling 2-week `STUDY_BLOCK`s and `ASSESSMENT`s in `calendar.json`.

---

### 7.3 Summary Matrix of Files Impacted by Refactor

| File in `calander object/` | Refactor Changes Required |
|---|---|
| `src/models.py` | Enforce non-empty `links.topic_ids` on `STUDY_BLOCK`, `ASSESSMENT`, and `CAREER` roadmap tasks; add `OPPORTUNITY_POINTER` support (`busy="FREE"` default); add `PendingProposal` model. |
| `src/json_store.py` | Ingest `course_timetables.json` (recurring classes + course quizzes with `topic_ids`); skip global event creation for `"ROLLING_TARGET"` exams (GRE/TOEFL); add `load_preferences(student_id)` and `reload_seed_files()`. |
| `src/derived_views.py` | Include `topic_ids` and `goal_ids` in `calculate_deadline_horizon()` output; support weekly study hour budget capping from `preferences.json`. |
| `src/lock_manager.py` | Store pending proposals with `proposal_id` so agent writes require an explicit UI confirmation step (`confirm_proposal`) rather than an LLM-passed boolean flag. |
| `src/service.py` | Add `set_student_exam_target()`, `confirm_proposal()`, `reload_admin_seeds()`, and `get_weekly_budget()`. |
| `src/api.py` | Add `POST /api/student/{student_id}/proposals/{proposal_id}/confirm` and `POST /api/calendar/admin/reload-seeds`; gate `AgentToolRouter` mutations behind proposals. |
| `data/seeds/*.json` | Mark GRE/TOEFL as `"ROLLING_TARGET"`; add `ms_abroad` application deadline milestones; enrich `course_timetables.json` with `ltpa`, `workload_hours`, `weekly_syllabus`, and `assessments` mapped to `topic_ids`. |

