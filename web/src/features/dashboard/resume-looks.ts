import { CircleHelp, Code, FileText, MessageSquare } from "lucide-react";
import { TONES } from "@/lib/palette";

/** The icon and colour of each kind of unfinished work, shared by the cards and the "View all" box. */
export const ICONS = { course: FileText, chat: MessageSquare, skill: Code, quiz: CircleHelp };
export const TONE = { course: TONES.violet, chat: TONES.purple, skill: TONES.teal, quiz: TONES.orange };
