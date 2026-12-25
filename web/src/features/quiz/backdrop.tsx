import "./backdrop.css";

/** Decorative background for the quiz screens. The parent needs `relative isolate` so it stays behind the content. */
export function QuizBackdrop() {
  return <div aria-hidden className="quiz-backdrop"><span /><span /><span /><span /></div>;
}
