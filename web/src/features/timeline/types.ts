export type GroupId = "courses" | "skills" | "goalEvents" | "personal";

export interface TimelineRow {
  id: string;
  group: GroupId;
  courseCode?: string;
  name: string;
  subtitle: string;
  progress?: number;
  status?: "done";
  /** A skill row: the goal its study blocks work towards. */
  goalId?: string;
}

export interface TimelineItem {
  id: string;
  rowId: string;
  type: "topic" | "session" | "event" | "marker";
  label: string;
  /** Local ISO date-time. For topics and events `end` is the last day, inclusive. Markers have no `end`. */
  start: string;
  end?: string;
  /** The real end time of a same-day event with no `end` (drawn as a marker), for "Move dates". */
  until?: string;
  progress: number;
  /** Ids of items that must finish first; drawn as dashed connectors. */
  dependsOn?: string[];
  contents: { title: string; meta: string; done: boolean; url?: string }[];
  /** Only when the backend gives a reason (the planner's why, or the skill gap a block closes). */
  buddyTip?: string;
  /** Set for one-off events the student may move or mark done (not recurring, not locked, their own or Buddy's). */
  eventId?: string;
  version?: number;
  studyBlock?: boolean;
  /** A study block's topic: its material is shown and can be swapped. */
  topicId?: string;
  /** An event the student added themselves: it can be renamed and deleted. */
  own?: boolean;
  /** A skill's bar: the study blocks under it that can still be moved (not done, not locked). */
  blocks?: { eventId: string; version: number; title: string; start: string; end: string }[];
  /** Tests on the calendar: one the buddy scheduled, an exam the student added, or a course / institute test. */
  test?: "agent" | "student" | "course";
  /** A study block of a later week: in the plan's outline only, not on the calendar yet, placed again at each
   *  replan. Read-only. */
  provisional?: boolean;
}

export interface TimelineGoal { id: string; name: string; term: "long" | "short" }

/** Days the student marked as not studying (an all-day busy event), `from` and `to` inclusive, "YYYY-MM-DD". */
export interface BlockedDays { eventId: string; from: string; to: string; removable: boolean }

export interface TimelineResponse {
  rows: TimelineRow[];
  items: TimelineItem[];
  goals: TimelineGoal[];
  blocked: BlockedDays[];
  /** The last day the weekly plan schedules in detail, "YYYY-MM-DD"; absent when there is no weekly plan. */
  planTo?: string;
}
