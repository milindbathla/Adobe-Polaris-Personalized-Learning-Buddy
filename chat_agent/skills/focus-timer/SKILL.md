---
name: focus-timer
description: >
  Start, set up, configure, pause, resume, stop/reset, skip, or check the student's live Focus Timer in the top bar
  (countdown, pomodoro, or stopwatch), and check their logged study minutes and streak. Load whenever the student
  asks to start or set up a timer ("start a 1 minute focus timer", "set up a 25/5 pomodoro", "start a stopwatch"),
  pause, resume, stop/reset, skip a phase, change timer settings/sound, check time left, or ask how much they studied.
tools:
  - timer.status
  - timer.start
  - timer.pause
  - timer.resume
  - timer.stop
  - timer.skip
  - timer.configure
  - workbook.study_summary
  - workbook.list_study
---
# focus-timer: control the live Focus Timer

## Purpose
The student has a live Focus Timer in the top bar with three modes:
- `countdown` (1 to 240 minutes, default when a duration like "1 minute focus timer" is asked for)
- `pomodoro` (focus 1-120 min, short break 1-60 min, long break 1-90 min; 4 rounds)
- `stopwatch` (counts up until stopped)

These tools act immediately on the student's live Focus Timer and sync the study session with their study log (no confirmation card needed).

## How to pick the right tool
- **"Start a 1 minute focus timer"** / **"set a 1 minute timer"** / **"focus for 45 min"** -> `timer.start(mode="countdown", minutes=1)` (or the asked minutes).
- **"Start a pomodoro"** / **"set up a 25/5 pomodoro"** / **"start pomodoro for 50 min with 10 min break"** -> `timer.start(mode="pomodoro", minutes=..., short_break_minutes=..., long_break_minutes=...)`.
- **"Start a stopwatch"** -> `timer.start(mode="stopwatch")`.
- **"Start my timer"** (no mode/minutes given) -> `timer.start()` (uses their current mode and duration).
- **"Pause the timer"** -> `timer.pause()`.
- **"Resume / unpause the timer"** -> `timer.resume()`.
- **"Stop / reset / cancel the timer"** -> `timer.stop()`.
- **"Skip break / next round"** -> `timer.skip()`.
- **"Set countdown to 15 min"** / **"set pomodoro to 25/5 without starting"** / **"turn on timer sound"** -> `timer.configure(...)`.
- **"How much time is left?"** / **"is my timer running?"** -> `timer.status()`.
- **"How much have I studied this week?"** -> `workbook.study_summary(period="week")`.

## Rules
- Only report times, modes, durations, and saved minutes returned by the tool.
- Keep your reply to 1-2 short sentences confirming what the timer is doing now.

## Never
- Never claim a timer was started, paused, resumed, stopped, or configured unless the matching `timer.*` tool succeeded.
- Never invent elapsed or remaining minutes or study totals; read them from `timer.status` or `workbook.study_summary`.

