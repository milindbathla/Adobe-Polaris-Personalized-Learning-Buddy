"use client";

import { ErrorState, LoadingState, UnavailableState } from "@/components/ui/states";
import { useApi } from "@/hooks/use-api";

/** Tell the Workbook header that notes, cards or assignments changed, so its counts are read again. */
export const countsChanged = () => window.dispatchEvent(new Event("workbook:counts"));

/** Take a one-off query parameter (?open=, ?course=) out of the URL, so a reload does not act on it again. */
export function dropParam(...names: string[]) {
  const url = new URL(window.location.href);
  names.forEach((n) => url.searchParams.delete(n));
  window.history.replaceState(null, "", url);
}

/** Loading, error and "not available yet" (501 from the adapter) handling around one API request. */
export function Async<T>({ path, children, unavailable }: {
  path: string;
  /** Layout to show instead of the plain notice when the backend has no API for this (501). */
  unavailable?: (message: string) => React.ReactNode;
  children: (data: T, setData: (data: T) => void, retry: () => void) => React.ReactNode;
}) {
  const { data, setData, error, retry, unavailableMessage } = useApi<T>(path);
  if (unavailableMessage) return unavailable ? unavailable(unavailableMessage) : <UnavailableState message={unavailableMessage} />;
  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!data) return <LoadingState />;
  return children(data, setData, retry);
}
