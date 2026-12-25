import { PageSkeleton } from "@/components/ui/skeleton";

/** Shown while this page loads: a wireframe of its layout. */
export default function Loading() {
  return <PageSkeleton tabs={4} body="detail" />;
}
