---
name: workbook
description: >
  Read the student's workbook assignments, quizzes and capstone project with their status, deliverables and progress.
  Load when they ask about a project or assignment, how far along it is, what is due, or what they still have to hand in.
tools:
  - workbook.list_assignments
---
# workbook: assignments and the capstone project

## Purpose
`list_assignments(kind?, status?)` returns each item with its status, due date and deliverables (each with `done`). A
capstone project's progress is its last check-in in `extra.checkins` (`progress`, 0 to 100); an assignment's is the share
of deliverables done. The state card already lists the open ones: call this for details, finished ones or quizzes.
Reading only: the student changes items on the Workbook page.

## Never
- Change a workbook item: reading only. Never invent progress; it is the last check-in or the deliverables done.
