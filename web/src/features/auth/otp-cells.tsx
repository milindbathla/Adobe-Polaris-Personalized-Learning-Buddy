"use client";

import { useEffect, useRef } from "react";

/** Six one-digit boxes. Typing moves on, a pasted code fills across, Backspace and the arrows move back and forth. */
export function OtpCells({ otp, disabled, state, focusFirst, onChange }: {
  otp: string[];
  disabled: boolean;
  state: string;
  /** Set after a rejected code: the boxes are remounted (to replay the shake), so focus goes back to the first. */
  focusFirst: boolean;
  onChange: (next: string[], typed: boolean) => void;
}) {
  const cells = useRef<(HTMLInputElement | null)[]>([]);
  const focus = (i: number) => cells.current[i]?.focus();

  useEffect(() => {
    if (focusFirst) cells.current[0]?.focus();
    // Only on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function change(i: number, value: string) {
    const raw = value.replace(/\D/g, "");
    const next = otp.slice();
    if (raw.length > 1) {
      for (let k = 0; k < raw.length && i + k < 6; k++) next[i + k] = raw[k];
      focus(Math.min(5, i + raw.length));
    } else {
      next[i] = raw;
      if (raw && i < 5) focus(i + 1);
    }
    onChange(next, true);
  }

  function keyDown(i: number, e: React.KeyboardEvent) {
    if (e.key === "Backspace" && !otp[i] && i > 0) {
      e.preventDefault();
      const next = otp.slice();
      next[i - 1] = "";
      focus(i - 1);
      onChange(next, false);
    } else if (e.key === "ArrowLeft" && i > 0) focus(i - 1);
    else if (e.key === "ArrowRight" && i < 5) focus(i + 1);
  }

  return (
    <div className={`auth-otp ${state}`}>
      {otp.map((digit, i) => (
        <input key={i} ref={(el) => { cells.current[i] = el; }} type="text" inputMode="numeric" name={`code-${i + 1}`}
          autoComplete={i === 0 ? "one-time-code" : "off"} spellCheck={false} aria-label={`Digit ${i + 1} of 6`}
          className={digit ? "auth-filled" : undefined} value={digit} disabled={disabled}
          onFocus={(e) => e.target.select()} onChange={(e) => change(i, e.target.value)} onKeyDown={(e) => keyDown(i, e)} />
      ))}
    </div>
  );
}
