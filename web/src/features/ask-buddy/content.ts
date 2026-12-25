import type { BuddyScreen } from "@/lib/buddy";

/** Optional modes under the box; with none pressed the box is a plain ask. Same wording as the dashboard's Ask box. */
export interface Mode { label: string; placeholder: string; prefix: string; screen: BuddyScreen }

export const MODES: Mode[] = [
  { label: "Plan my day", placeholder: "What should today's plan fit in?", prefix: "Plan my day: ", screen: "CALENDAR" },
  { label: "Quiz me", placeholder: "Which topic should I quiz you on?", prefix: "Quiz me on ", screen: "ASSESSMENT" },
];

export const DEFAULT_PLACEHOLDER = "Ask Polaris to plan or explain";

/** Slash commands, run by the chat service with no model (chat_agent/commands.py USAGE). Typing "/" lists them. */
export const COMMANDS = [
  { name: "quiz", usage: "/quiz [topic words]", hint: "Add a quiz to Workbook > Quizzes" },
  { name: "book-quiz", usage: "/book-quiz YYYY-MM-DD HH:MM [every=weekly] [topic words]", hint: "Put a quiz on your calendar" },
  { name: "schedule", usage: "/schedule", hint: "Build your study blocks from your free slots" },
  { name: "plan", usage: "/plan", hint: "Plan your courses for the coming terms" },
  { name: "block", usage: "/block YYYY-MM-DD HH:MM minutes [title]", hint: "Add a study block for the scheduler to fill" },
  { name: "exam-prep", usage: "/exam-prep COURSE YYYY-MM-DD", hint: "Prepare a course for its exam date" },
  { name: "ask", usage: "/ask <question>", hint: "Answer from the lecture material and your notes, with sources" },
  { name: "progress", usage: "/progress", hint: "Skills you practised last, next deadlines and their readiness" },
  { name: "teachback", usage: "/teachback", hint: "Suggest the teach-back that helps most" },
  { name: "today", usage: "/today", hint: "What is on your calendar today" },
  { name: "free", usage: "/free [YYYY-MM-DD]", hint: "Your free slots on a day" },
  { name: "help", usage: "/help", hint: "List the commands" },
];
