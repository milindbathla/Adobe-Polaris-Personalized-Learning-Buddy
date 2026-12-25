"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { ApiError, cached, keep, read, refetch } from "@/lib/api";

const noSubscribe = () => () => {};

/** One adapter read. `path` null skips the request (e.g. until an id is known). */
export function useApi<T>(path: string | null) {
  // False while the server's page is being taken over: it was drawn without data, so the first render must be too.
  const live = useSyncExternalStore(noSubscribe, () => true, () => false);
  const [state, setState] = useState<{ path: string | null; data: T | null }>({ path: null, data: null });
  // A new path shows its remembered answer at once; without one, the old data stays until the new arrives.
  const data = state.path === path ? state.data : (live && path && cached<T>(path)) || state.data;
  const setData = useCallback((d: T) => {
    if (path) keep(path, d);
    setState({ path, data: d });
  }, [path]);
  const [failure, setFailure] = useState<ApiError | Error | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!path) return;
    let gone = false;  // the request may be shared, so it is ignored here rather than aborted
    read<T>(path)
      .then((d) => {
        if (gone) return;
        setState({ path, data: d });
        setFailure(null);
      })
      .catch((e: Error) => {
        if (!gone) setFailure(e);
      });
    return () => { gone = true; };
  }, [path, attempt]);

  const retry = useCallback(() => {
    if (path) refetch(path);
    setFailure(null);
    setAttempt((n) => n + 1);
  }, [path]);

  // Buddy can change what any screen shows; reload (keeping the current data on screen) when it may have.
  useEffect(() => {
    window.addEventListener("buddy:changed", retry);
    return () => window.removeEventListener("buddy:changed", retry);
  }, [retry]);

  const notAvailable = failure instanceof ApiError && failure.notAvailable;
  return {
    data, setData, retry, failure, notAvailable,
    /** Message for screens that show a plain error. "Not available yet" is reported separately. */
    error: failure && !notAvailable ? failure.message : null,
    unavailableMessage: notAvailable ? (failure as ApiError).detail : null,
    loading: !data && !failure && path !== null,
  };
}
