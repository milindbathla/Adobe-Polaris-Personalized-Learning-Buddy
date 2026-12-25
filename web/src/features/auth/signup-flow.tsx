"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { AuthShell } from "./auth-shell";
import { OtpCells } from "./otp-cells";
import { SsoButtons } from "./sso-buttons";
import { emailProblem, UNIVERSITY_RE } from "./validation";

// The account is created when "Begin onboarding" is pressed. Prototype: no email is sent, the code is fixed.
const CODE = "123456";
const WAIT = 30;
const EMPTY_OTP = ["", "", "", "", "", ""];
const EMPTY_FORM = { uemail: "", name: "", roll: "", pname: "", pemail: "", pw: "", pw2: "" };
type Form = typeof EMPTY_FORM;
type Path = "uni" | "pwd" | null;

const RULES: [string, RegExp][] = [
  ["At least 8 characters", /.{8,}/],
  ["Upper and lower case", /(?=.*[a-z])(?=.*[A-Z])/],
  ["A number", /\d/],
  ["A symbol, like ! or #", /[^A-Za-z0-9]/],
];
const STRENGTH = ["#D9506A", "#E39A3B", "#8F88F0", "#1E7A4F"];

function nameFromEmail(email: string) {
  const parts = email.split("@")[0].replace(/\d+/g, "").split(/[._-]+/).filter((p) => p.length > 1);
  return parts.length >= 2 ? parts.slice(0, 2).join(" ").replace(/\b\w/g, (c) => c.toUpperCase()) : "";
}

export function SignupFlow() {
  const [path, setPath] = useState<Path>(null);
  const [step, setStep] = useState(0);
  const [dir, setDir] = useState("auth-fwd");
  const [f, setForm] = useState<Form>(EMPTY_FORM);
  const [err, setErr] = useState<Partial<Record<keyof Form, string>>>({});
  const [otp, setOtp] = useState(EMPTY_OTP);
  const [otpErr, setOtpErr] = useState("");
  const [otpInfo, setOtpInfo] = useState("");
  const [shake, setShake] = useState(0);
  const [tries, setTries] = useState(3);
  const [left, setLeft] = useState(0);
  const [verifiedFor, setVerifiedFor] = useState("");
  const [prefilled, setPrefilled] = useState(false);
  const [showPw, setShowPw] = useState(false);
  const [showPw2, setShowPw2] = useState(false);
  const [creating, setCreating] = useState(false);
  const [emailBusy, setEmailBusy] = useState(false);
  const [failed, setFailed] = useState("");
  const advance = useRef<number | undefined>(undefined);
  // the email check in flight: its number (a step change makes the answer stale) and whether one is running
  const asked = useRef(0);
  const checking = useRef(false);
  const card = useRef<HTMLDivElement>(null);
  const shownStep = useRef(0);

  const uni = path === "uni";
  const email = (uni ? f.uemail : f.pemail).trim();
  const verified = verifiedFor !== "" && verifiedFor === email;
  const verifyStep = uni ? 2 : 3;

  useEffect(() => () => window.clearTimeout(advance.current), []);

  useEffect(() => {
    if (left <= 0) return;
    const timer = window.setTimeout(() => setLeft(left - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [left]);

  // The control that moved the flow on is gone, so put focus on the new step's heading.
  useEffect(() => {
    if (shownStep.current === step) return;
    shownStep.current = step;
    card.current?.querySelector("h2")?.focus();
  }, [step]);

  function go(next: number, direction = "auth-fwd") {
    window.clearTimeout(advance.current);
    asked.current++;
    checking.current = false;
    setDir(direction);
    setStep(next);
    setErr({});
  }

  function set(key: keyof Form) {
    return (e: React.ChangeEvent<HTMLInputElement>) => {
      const value = e.target.value;
      setForm((form) => ({ ...form, [key]: value }));
      setErr((errors) => ({ ...errors, [key]: undefined }));
    };
  }

  function choose(next: Path) {
    setPath(next);
    go(1);
  }

  function back() {
    if (step === 1) {
      setPath(null);
      go(0, "auth-back");
    } else go(uni && step === 3 ? 1 : step - 1, "auth-back");
  }

  // Browser Back moves one step: while past the first step, one extra history entry stands for "the previous step".
  const goBack = useRef(() => {});
  useEffect(() => {
    goBack.current = () => {
      if (step > 0 && step < 4) back();
    };
  });
  useEffect(() => {
    const onPop = () => goBack.current();
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  useEffect(() => {
    if (step > 0 && step < 4 && !window.history.state?.signupStep) {
      window.history.pushState({ ...window.history.state, signupStep: true }, "");
    }
  });

  function resetOtp(info: string) {
    setOtp(EMPTY_OTP);
    setOtpErr("");
    setOtpInfo(info);
    setTries(3);
    setLeft(WAIT);
  }

  function sendCode(next: number) {
    // Already verified (the student came back): there is no code left to enter, so move past the code step.
    if (verified) return afterVerify();
    setVerifiedFor("");
    resetOtp("");
    go(next);
  }

  function afterVerify() {
    if (!uni) return go(4);
    if (!f.name) {
      const name = nameFromEmail(f.uemail);
      if (name) {
        setForm((form) => ({ ...form, name }));
        setPrefilled(true);
      }
    }
    go(3);
  }

  function checkOtp(code: string) {
    if (verified || tries <= 0 || checking.current) return;
    if (code.length < 6) {
      setOtpErr("Enter all 6 digits of the code.");
      setShake((n) => n + 1);
    } else if (code === CODE) {
      setOtpErr("");
      setOtpInfo("");
      checking.current = true;
      const mine = ++asked.current;
      void api("/api/auth/signup", { method: "POST", body: JSON.stringify({ check: true, email, code, kind: uni ? "university" : "password" }) })
        .then(() => {
          if (mine !== asked.current) return;
          setVerifiedFor(email);
          setLeft(0);
          advance.current = window.setTimeout(afterVerify, 900);
        })
        .catch((e) => {
          if (mine !== asked.current) return;
          checking.current = false;
          setOtpErr(e instanceof ApiError && e.detail ? e.detail : "Couldn’t check that email. Try again.");
        });
    } else {
      const t = tries - 1;
      setTries(t);
      setShake((n) => n + 1);
      setOtp(EMPTY_OTP);
      setOtpErr(t > 0 ? `That code isn’t right. ${t} ${t === 1 ? "try" : "tries"} left.` : "Too many wrong tries. Send a new code to continue.");
    }
  }

  /** Shows the errors and focuses the first bad field; true when there are none. */
  function check(errors: Partial<Record<keyof Form, string>>) {
    setErr(errors);
    const first = Object.keys(errors)[0];
    if (first) document.getElementById(`su-${first}`)?.focus();
    return !first;
  }

  /** Asked before any code is sent, so an address that can't be used is refused now and not after the code step. */
  async function emailFree(key: "uemail" | "pemail", address: string) {
    setEmailBusy(true);
    try {
      await api("/api/auth/signup", { method: "POST", body: JSON.stringify({ precheck: true, email: address, kind: key === "uemail" ? "university" : "password" }) });
      return true;
    } catch (e) {
      check({ [key]: e instanceof ApiError && e.detail ? e.detail : "Couldn’t check that email. Try again." });
      return false;
    } finally {
      setEmailBusy(false);
    }
  }

  async function submitUniversityEmail(e: React.FormEvent) {
    e.preventDefault();
    const v = f.uemail.trim();
    const message = !v ? "Enter your university email."
      : emailProblem(v)
      || (!UNIVERSITY_RE.test(v) ? "Use your university email, ending in .edu. Or go back and sign up with any email." : "");
    if (!check(message ? { uemail: message } : {})) return;
    if (verified || (await emailFree("uemail", v))) sendCode(2);
  }

  async function submitPersonal(e: React.FormEvent) {
    e.preventDefault();
    const errors: Partial<Record<keyof Form, string>> = {};
    if (f.pname.trim().length < 2) errors.pname = "Enter your full name.";
    const bad = emailProblem(f.pemail.trim());
    if (bad) errors.pemail = bad;
    else if (UNIVERSITY_RE.test(f.pemail.trim())) errors.pemail = "For a university address, go back and choose “Continue with university email”.";
    if (!check(errors)) return;
    if (verified || (await emailFree("pemail", f.pemail.trim()))) go(2);
  }

  function submitDetails(e: React.FormEvent) {
    e.preventDefault();
    const errors: Partial<Record<keyof Form, string>> = {};
    if (f.name.trim().length < 2) errors.name = "Enter your full name.";
    if (!/^[A-Za-z0-9-]{4,20}$/.test(f.roll.trim())) errors.roll = f.roll.trim() ? "Roll numbers are 4 to 20 letters, numbers or hyphens." : "Enter your roll number.";
    if (check(errors)) go(4);
  }

  const met = RULES.map(([, re]) => re.test(f.pw));
  const passed = met.filter(Boolean).length;
  const passwordOk = passed === 4 && f.pw === f.pw2;
  const name = (uni ? f.name : f.pname).trim();

  /** Creates the account, then carries the name to onboarding. The password is only sent to the account route. */
  async function begin() {
    setCreating(true);
    setFailed("");
    try {
      await api("/api/auth/signup", { method: "POST", body: JSON.stringify({ kind: uni ? "university" : "password", email, code: CODE, password: uni ? undefined : f.pw, name, rollNumber: uni ? f.roll.trim() : undefined }) });
    } catch (e) {
      setCreating(false);
      setFailed(e instanceof ApiError && e.detail ? e.detail : "Couldn’t create the account. Try again.");
      return;
    }
    try {
      sessionStorage.clear();
      sessionStorage.setItem("lc:name", JSON.stringify(name));
      sessionStorage.setItem("lc:email", JSON.stringify(email));
    } catch {
      // Storage can be blocked; onboarding still works without these.
    }
    window.location.assign(ROUTES.onboard.welcome);
  }

  const stepClass = `auth-step ${dir}`;
  const inputClass = (key: keyof Form) => `auth-in ${err[key] ? "auth-bad" : ""}`;
  const fieldProps = (key: keyof Form) => ({
    id: `su-${key}`, name: key, className: inputClass(key), value: f[key], onChange: set(key),
    "aria-invalid": !!err[key], "aria-describedby": `su-${key}-msg`,
  });
  const message = (key: keyof Form, hint?: string) =>
    err[key] ? <p id={`su-${key}-msg`} className="auth-err" role="alert"><span aria-hidden="true">!</span>{err[key]}</p>
      : hint ? <p id={`su-${key}-msg`} className="auth-hint">{hint}</p> : null;
  const eye = (shown: boolean, toggle: () => void, what: string) => (
    <button type="button" data-no-motion className="auth-eye" onClick={toggle} aria-pressed={shown} aria-label={`${shown ? "Hide" : "Show"} ${what}`}>
      {shown ? "Hide" : "Show"}
    </button>
  );
  const arrow = <span aria-hidden="true">→</span>;

  return (
    <AuthShell title="Sign up">
      <div ref={card} className="auth-card auth-signupCard">
        {step > 0 && step < 4 && (
          <div className="auth-header">
            <button type="button" data-no-motion className="auth-backButton" onClick={back}><span aria-hidden="true">←</span> Back</button>
            <div className="auth-progress">
              <span>{uni ? "University email" : "Email and password"} · Step {step} of 3</span>
              <ol aria-label={`Sign-up progress, step ${step} of 3`}>
                {(uni ? ["Email", "Verify", "Details"] : ["Details", "Password", "Verify"]).map((label, i) => (
                  <li key={label} aria-current={step === i + 1 ? "step" : undefined} className={step > i + 1 ? "auth-dotDone" : undefined}>
                    <span className="sr-only">{label}{step > i + 1 ? ", done" : step === i + 1 ? ", current" : ""}</span>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        )}

        {step === 0 && (
          <div key="choose" className={`${stepClass} auth-chooseStep`}>
            <div className="auth-intro">
              <h2 tabIndex={-1} className="auth-h">Create your account</h2>
              <p className="auth-sub">It takes about a minute. Choose how you’d like to sign up.</p>
            </div>
            <div className="auth-options">
              <button type="button" data-no-motion className="auth-opt auth-opt1" onClick={() => choose("uni")}>
                <span className="auth-ico" aria-hidden="true"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 10l9-6 9 6-9 6-9-6z" /><path d="M7 12.5V17c0 1 2.2 2.5 5 2.5s5-1.5 5-2.5v-4.5" /></svg></span>
                <span className="auth-optText"><strong>Continue with university email</strong><span>Recommended · we’ll verify it with a one-time code</span></span>
                <span aria-hidden="true" className="auth-optArrow">→</span>
              </button>
              <button type="button" data-no-motion className="auth-opt auth-opt2" onClick={() => choose("pwd")}>
                <span className="auth-ico" aria-hidden="true"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="4" y="10.5" width="16" height="10" rx="2.5" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" /></svg></span>
                <span className="auth-optText"><strong>Sign up with email and password</strong><span>Use any email address you have</span></span>
                <span aria-hidden="true" className="auth-optArrow">→</span>
              </button>
            </div>
            <SsoButtons verb="Sign up" />
            <p className="auth-switch">Already have an account? <Link href={ROUTES.login}>Log in</Link></p>
          </div>
        )}

        {uni && step === 1 && (
          <form key="uni-email" noValidate onSubmit={submitUniversityEmail} className={stepClass}>
            <div className="auth-intro">
              <h2 tabIndex={-1} className="auth-h">What’s your university email?</h2>
              <p className="auth-sub">We’ll send a 6-digit code to confirm it’s you. No password needed.</p>
            </div>
            <div className="auth-field">
              <label htmlFor="su-uemail">University email</label>
              <input {...fieldProps("uemail")} type="email" autoComplete="email" inputMode="email" spellCheck={false} placeholder="name@university.edu" />
              {message("uemail", "Usually ends in .edu")}
            </div>
            <div className="auth-spacer" />
            <button type="submit" data-no-motion className="auth-cta" disabled={emailBusy}>{emailBusy ? "Checking email…" : <>Send code {arrow}</>}</button>
          </form>
        )}

        {path && step === verifyStep && (
          <form key="verify" noValidate className={stepClass} onSubmit={(e) => { e.preventDefault(); if (verified) afterVerify(); else checkOtp(otp.join("")); }}>
            <div className="auth-intro">
              <h2 tabIndex={-1} className="auth-h">Check your inbox</h2>
              <p className="auth-sub">
                Enter the 6-digit code we sent to <strong>{email}</strong>.{" "}
                <button type="button" data-no-motion className="auth-link auth-inlineLink" onClick={() => { setVerifiedFor(""); go(1, "auth-back"); }}>Change email</button>
              </p>
            </div>
            <fieldset className="auth-codeSet">
              <legend className="sr-only">Verification code</legend>
              <OtpCells key={shake} otp={otp} disabled={verified} focusFirst={shake > 0 && !verified}
                state={verified ? "auth-otpGood" : otpErr ? `auth-otpBad ${shake ? "auth-shake" : ""}` : ""}
                onChange={(next, typed) => {
                  setOtp(next);
                  if (tries > 0) setOtpErr(""); // after the last try the explanation must stay
                  if (typed && next.join("").length === 6) checkOtp(next.join(""));
                }} />
              {otpErr && <p className="auth-err" role="alert"><span aria-hidden="true">!</span>{otpErr}</p>}
              {verified && <p className="auth-ok" role="status"><span aria-hidden="true">✓</span>Email verified</p>}
              {otpInfo && !otpErr && !verified && <p className="auth-hint" role="status">{otpInfo}</p>}
            </fieldset>
            <div className="auth-resend">
              Didn’t get it?{" "}
              <button type="button" data-no-motion className="auth-link" disabled={verified || left > 0} onClick={() => resetOtp(`New code sent to ${email}.`)}>
                {left > 0 ? `Resend code in ${left}s` : "Resend code"}
              </button>
            </div>
            <div className="auth-spacer" />
            <div className="auth-verifyFoot">
              <button type="submit" data-no-motion className="auth-cta" disabled={tries <= 0 && !verified}>{verified ? "Verified, continuing…" : "Verify"}</button>
              {process.env.NODE_ENV !== "production" && <p>Development: no email is sent. Use code <strong>{CODE}</strong>.</p>}
            </div>
          </form>
        )}

        {uni && step === 3 && (
          <form key="details" noValidate onSubmit={submitDetails} className={stepClass}>
            <div className="auth-intro">
              <h2 tabIndex={-1} className="auth-h">A couple of details</h2>
              <p className="auth-sub">So your university records and Polaris match up.</p>
            </div>
            <div className="auth-field">
              <div className="auth-labelRow">
                <label htmlFor="su-name">Full name</label>
                {prefilled && <span>Guessed from your email, please check</span>}
              </div>
              <input {...fieldProps("name")} aria-describedby={err.name ? "su-name-msg" : undefined} type="text" maxLength={80} autoComplete="name" placeholder="Your full name" />
              {message("name")}
            </div>
            <div className="auth-field">
              <label htmlFor="su-roll">Roll number</label>
              <input {...fieldProps("roll")} type="text" autoComplete="off" spellCheck={false} placeholder="e.g. 2024001" />
              {message("roll", "It’s on your university ID card.")}
            </div>
            <div className="auth-spacer" />
            <button type="submit" data-no-motion className="auth-cta">Create account {arrow}</button>
          </form>
        )}

        {path === "pwd" && step === 1 && (
          <form key="personal" noValidate onSubmit={submitPersonal} className={stepClass}>
            <div className="auth-intro">
              <h2 tabIndex={-1} className="auth-h">Let’s start with you</h2>
              <p className="auth-sub">Your name and the email you’d like to sign in with.</p>
            </div>
            <div className="auth-field">
              <label htmlFor="su-pname">Full name</label>
              <input {...fieldProps("pname")} aria-describedby={err.pname ? "su-pname-msg" : undefined} type="text" maxLength={80} autoComplete="name" placeholder="Your full name" />
              {message("pname")}
            </div>
            <div className="auth-field">
              <label htmlFor="su-pemail">Email</label>
              <input {...fieldProps("pemail")} aria-describedby={err.pemail ? "su-pemail-msg" : undefined} type="email" autoComplete="email" inputMode="email" spellCheck={false} placeholder="you@example.com" />
              {message("pemail")}
            </div>
            <div className="auth-spacer" />
            <button type="submit" data-no-motion className="auth-cta" disabled={emailBusy}>{emailBusy ? "Checking email…" : <>Continue {arrow}</>}</button>
          </form>
        )}

        {path === "pwd" && step === 2 && (
          <form key="password" noValidate className={`${stepClass} auth-passStep`} onSubmit={(e) => { e.preventDefault(); if (passwordOk) sendCode(3); }}>
            <div className="auth-intro auth-introTight">
              <h2 tabIndex={-1} className="auth-h">Create a password</h2>
              <p className="auth-sub">For <strong>{f.pemail}</strong></p>
            </div>
            <div className="auth-field">
              <label htmlFor="su-pw">Password</label>
              <div className="auth-pwWrap">
                <input id="su-pw" name="pw" className="auth-in" type={showPw ? "text" : "password"} autoComplete="new-password" placeholder="Create a password" value={f.pw} onChange={set("pw")} aria-describedby="su-rules" />
                {eye(showPw, () => setShowPw(!showPw), "password")}
              </div>
              <div aria-hidden="true" className="auth-strength">
                {STRENGTH.map((colour, i) => <span key={colour} style={{ background: f.pw && i < passed ? STRENGTH[passed - 1] : undefined }} />)}
              </div>
              <ul id="su-rules" aria-label="Password requirements" className="auth-rules">
                {RULES.map(([label], i) => (
                  <li key={label} className={met[i] ? "auth-met" : undefined}>
                    <span aria-hidden="true">{met[i] ? "✓" : ""}</span>{label}
                    <span className="sr-only">{met[i] ? " (met)" : " (not met yet)"}</span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="auth-field">
              <label htmlFor="su-pw2">Confirm password</label>
              <div className="auth-pwWrap">
                <input id="su-pw2" name="pw2" className={`auth-in ${f.pw2 && f.pw !== f.pw2 ? "auth-bad" : ""}`} type={showPw2 ? "text" : "password"} autoComplete="new-password" placeholder="Type it again" value={f.pw2} onChange={set("pw2")} />
                {eye(showPw2, () => setShowPw2(!showPw2), "confirmed password")}
              </div>
              {f.pw2 && f.pw !== f.pw2 && <p className="auth-err" role="alert"><span aria-hidden="true">!</span>Passwords don’t match yet</p>}
              {f.pw2 && f.pw === f.pw2 && <p className="auth-ok" role="status"><span aria-hidden="true">✓</span>Passwords match</p>}
            </div>
            <div className="auth-spacer" />
            <button type="submit" data-no-motion className="auth-cta" disabled={!passwordOk}>Continue to verify email {arrow}</button>
          </form>
        )}

        {step === 4 && (
          <div key="done" className={`${stepClass} auth-done`} role="status">
            <span className="auth-pop auth-orb auth-doneOrb" aria-hidden="true"><svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg></span>
            <div className="auth-intro auth-introTight">
              <h2 tabIndex={-1} className="auth-h">You’re in, {name.split(/\s+/)[0] || "there"}!</h2>
              <p className="auth-sub">Your account is ready. Next, Polaris will get to know you in a few quick steps.</p>
            </div>
            <dl className="auth-summary">
              <div><dt>Name</dt><dd>{name}</dd></div>
              <div><dt>Email</dt><dd>{email} <span role="img" aria-label="verified">✓</span></dd></div>
              {uni && f.roll && <div><dt>Roll number</dt><dd>{f.roll}</dd></div>}
            </dl>
            {failed && <p className="auth-err" role="alert"><span aria-hidden="true">!</span>{failed} <Link href={ROUTES.login}>Log in</Link></p>}
            {failed && <button type="button" data-no-motion className="auth-link" onClick={() => { setFailed(""); setVerifiedFor(""); go(1, "auth-back"); }}>Use a different email</button>}
            <button type="button" onClick={begin} disabled={creating} data-no-motion className="auth-cta auth-begin">{creating ? "Creating your account…" : "Begin onboarding"} {arrow}</button>
          </div>
        )}

      </div>
    </AuthShell>
  );
}
