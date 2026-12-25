import { handle } from "@/server/backend/http";
import { getPractice } from "@/server/backend/practice";
import { requireStudent } from "@/server/backend/session";

export function GET(_: Request, { params }: { params: Promise<{ setId: string }> }) {
  return handle(async () => getPractice(await requireStudent(), (await params).setId));
}
