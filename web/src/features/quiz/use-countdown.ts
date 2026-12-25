"use client";

import { useEffect, useEffectEvent, useState } from "react";

export function useCountdown(seconds: number, running: boolean, onExpire: () => void) {
  const [left, setLeft] = useState(seconds);
  const expire = useEffectEvent(onExpire);

  useEffect(() => {
    if (!running) return;
    // Measured from the monotonic clock, so a throttled background tab doesn't slow the timer.
    const start = performance.now();
    const timer = setInterval(() => {
      const remaining = Math.max(0, seconds - Math.floor((performance.now() - start) / 1000));
      setLeft(remaining);
      if (remaining === 0) {
        clearInterval(timer);
        expire();
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [seconds, running]);

  return left;
}

export function clock(seconds: number) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(Math.floor(seconds / 60))}:${pad(seconds % 60)}`;
}
