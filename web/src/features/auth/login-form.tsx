"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { AuthShell } from "./auth-shell";
import { OtpCells } from "./otp-cells";
import { SsoButtons } from "./sso-buttons";
import { emailError, UNIVERSITY_RE } from "./validation";

const EMPTY_OTP = ["", "", "", "", "", ""];

/** Email first; a university address then asks for the one-time code, any other for its password. */
export function LoginForm() {
  const input = useRef<HTMLInputElement>(null);
  const [email, setEmail] = useState("");
  const [step, setStep] = useState<"email" | "code" | "password">("email");
  const [otp, setOtp] = useState(EMPTY_OTP);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  // Bumped on a rejected code: remounts the boxes so focus returns to the first one.
  const [rejected, setRejected] = useState(0);

  // After "Change email" the button is gone, so focus goes back to the email box.
  const changed = useRef(false);
  useEffect(() => {
    if (step === "email" && changed.current) input.current?.focus();
  }, [step]);

  function back() {
    changed.current = true;
    setStep("email");
    setOtp(EMPTY_OTP);
    setPassword("");
    setError("");
  }

  async function login(body: object) {
    setPending(true);
    setError("");
    try {
      const { next } = await api<{ next: string }>("/api/auth/login", { method: "POST", body: JSON.stringify({ email: email.trim(), ...body }) });
      // A full load: the client router may still hold the "sign in first" redirect for this page and replay it.
      // S08: go back to the page the guard interrupted, but only to a path on this site.
      const asked = new URLSearchParams(window.location.search).get("next") ?? next;
      const wanted = new URL(URL.canParse(asked, window.location.origin) ? asked : next, window.location.origin);
      window.location.assign(next === "/dashboard" && wanted.origin === window.location.origin ? wanted.href : next);
    } catch (err) {
      setPending(false);
      setOtp(EMPTY_OTP);
      setRejected((n) => n + 1);
      setError(err instanceof ApiError && err.detail ? err.detail : "Couldn’t log in. Check your connection and try again.");
    }
  }

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (step === "code") {
      if (otp.join("").length < 6) return setError("Enter all 6 digits of the code.");
      return void login({ code: otp.join("") });
    }
    if (step === "password") {
      if (!password) return setError("Enter your password.");
      return void login({ password });
    }
    const invalid = emailError(email);
    setError(invalid);
    if (invalid) return input.current?.focus();
    setStep(UNIVERSITY_RE.test(email.trim()) ? "code" : "password");
  }

  const errorLine = error && <p id="login-error" role="alert" className="auth-err"><span aria-hidden="true">!</span>{error}</p>;

  return (
    <AuthShell title="Log in">
      <form noValidate onSubmit={onSubmit} className="auth-card auth-loginCard">
        {step === "email" && (
          <div className="auth-field">
            <label htmlFor="login-email">Email address</label>
            <input ref={input} id="login-email" name="email" type="email" autoComplete="email" spellCheck={false}
              placeholder="name@university.edu" className={`auth-in auth-loginIn ${error ? "auth-bad" : ""}`}
              value={email} onChange={(e) => { setEmail(e.target.value); setError(""); }}
              aria-invalid={!!error} aria-describedby={error ? "login-error" : undefined} />
            <p className="auth-hint">University emails sign in with a one-time code.</p>
            {errorLine}
          </div>
        )}
        {step !== "email" && (
          <p className="auth-sub">
            {step === "code" ? "Enter the 6-digit code we sent to " : "Password for "}<strong>{email.trim()}</strong>.{" "}
            <button type="button" data-no-motion className="auth-link auth-inlineLink" onClick={back}>Change email</button>
          </p>
        )}
        {step === "code" && (
          <fieldset className="auth-codeSet">
            <legend className="sr-only">Verification code</legend>
            <OtpCells key={rejected} otp={otp} disabled={pending} focusFirst state={error ? "auth-otpBad" : ""}
              onChange={(next) => { setOtp(next); setError(""); }} />
            {errorLine}
            {process.env.NODE_ENV !== "production" && <p className="auth-hint">Development: no email is sent. Use code <strong>123456</strong>.</p>}
          </fieldset>
        )}
        {step === "password" && (
          <div className="auth-field">
            <label htmlFor="login-password">Password</label>
            <input key={rejected} id="login-password" name="password" type="password" autoComplete="current-password" autoFocus
              className={`auth-in auth-loginIn ${error ? "auth-bad" : ""}`} value={password}
              onChange={(e) => { setPassword(e.target.value); setError(""); }} aria-invalid={!!error}
              aria-describedby={error ? "login-error" : undefined} />
            {errorLine}
          </div>
        )}
        <button type="submit" disabled={pending} data-no-motion className="auth-cta auth-loginCta">
          {pending ? "Logging in…" : step === "email" ? "Continue" : "Log in"}
        </button>
        {step === "email" && (
          <SsoButtons verb="Continue" />
        )}
        <div className="auth-loginLinks">
          <p>New user? <Link href={ROUTES.signup}>Create an account</Link></p>
          <p>Need help signing in? Ask your institute.</p>
        </div>
      </form>
    </AuthShell>
  );
}
