import type { Topic } from "../types";

export const isWeak = (t: Topic) => t.strength <= 2;

export const weakestFirst = (topics: Topic[]) => [...topics].sort((a, b) => a.strength - b.strength);
