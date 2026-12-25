import { handle } from "@/server/backend/http";
import { finishPractice } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";

export function POST(_: Request, { params }: { params: Promise<{ setId: string }> }) {
  return handle(async () => finishPractice(await requireStudent(), (await params).setId));
}
