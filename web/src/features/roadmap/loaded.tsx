import { ErrorState, LoadingState, UnavailableState } from "@/components/ui/states";

/** Loading, error and "not available yet" (501 from the adapter) handling for one useApi result. */
export function Loaded<T>({ state, label, children }: {
  state: { data: T | null; error: string | null; retry: () => void; unavailableMessage?: string | null };
  label: string;
  children: (data: T) => React.ReactNode;
}) {
  if (state.data) return <div className="fade-in min-w-0">{children(state.data)}</div>;
  if (state.unavailableMessage) return <UnavailableState message={state.unavailableMessage} />;
  if (state.error) return <ErrorState message={state.error} onRetry={state.retry} />;
  return <LoadingState label={label} />;
}
