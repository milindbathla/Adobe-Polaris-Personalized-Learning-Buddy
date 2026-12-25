"use client";

import { Pencil } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { notify } from "@/components/ui/toast";
import { formatDate, GENDERS, validate, type DetailErrors, type Details } from "./details";
import { Avatar, EYEBROW, SelectField, Spinner, TabHeading, TextField } from "./ui";

/** Personal details: a read-only card, and an edit form. */
export function PersonalTab({ details, photo, initials, onSave }: {
  details: Details;
  photo: string;
  initials: string;
  onSave: (d: Details, photo: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState(details);
  const [draftPhoto, setDraftPhoto] = useState(photo);
  const [errors, setErrors] = useState<DetailErrors>({});
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  /** Preview URLs made here and not yet handed to the screen; they are released when dropped. */
  const made = useRef<Set<string>>(new Set());
  const editButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const urls = made.current;
    return () => {
      clearTimeout(timer.current);
      urls.forEach((u) => URL.revokeObjectURL(u));
    };
  }, []);

  function drop(url: string) {
    if (made.current.delete(url)) URL.revokeObjectURL(url);
  }

  function startEdit() {
    setDraft(details);
    setDraftPhoto(photo);
    setErrors({});
    setEditing(true);
  }

  function leave() {
    setEditing(false);
    // The edit button comes back with the view; put focus on it once it has rendered.
    requestAnimationFrame(() => editButton.current?.focus());
  }

  function discard() {
    if (draftPhoto !== photo) drop(draftPhoto);
    leave();
  }

  function pickPhoto(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) return notify("Choose an image file (JPG or PNG).");
    if (draftPhoto !== photo) drop(draftPhoto);
    const url = URL.createObjectURL(file);
    made.current.add(url);
    setDraftPhoto(url);
  }

  function removePhoto() {
    if (draftPhoto !== photo) drop(draftPhoto);
    setDraftPhoto("");
  }

  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const errs = validate(draft);
    setErrors(errs);
    const first = (["name", "email", "phone"] as const).find((k) => errs[k]);
    if (first) {
      (e.currentTarget.elements.namedItem(first) as HTMLElement | null)?.focus();
      return;
    }
    setSaving(true);
    timer.current = setTimeout(() => {
      made.current.delete(draftPhoto); // now owned by the screen, which releases the one it replaces
      onSave({ ...draft, name: draft.name.trim(), email: draft.email.trim(), phone: draft.phone.trim() }, draftPhoto);
      setSaving(false);
      leave();
    }, 500);
  }

  const set = <K extends keyof Details>(key: K) => (value: Details[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const rows: [string, string][] = [
    ["Full name", details.name], ["Email address", details.email], ["Contact number", details.phone || "Not added yet"],
    ["Gender", details.gender], ["Date of birth", details.dob ? formatDate(details.dob) : "Not added yet"],
  ];

  return (
    <div className="grid grid-cols-1 gap-[18px]">
      <TabHeading title="Personal details" hint="How you appear across Polaris.">
        {!editing && <button ref={editButton} type="button" onClick={startEdit} className={buttonClass({ variant: "accent" })}><Pencil aria-hidden className="size-4" />Edit profile</button>}
      </TabHeading>

      {!editing ? (
        <div className="grid items-start gap-[18px] [grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr))]">
          <Card aria-labelledby="pi-h">
            <h3 id="pi-h" className={EYEBROW}>Personal information</h3>
            <dl className="mt-1.5">
              {rows.map(([k, v]) => (
                <div key={k} className="flex flex-wrap items-center justify-between gap-x-5 gap-y-1 border-t border-fill py-3.5 first:border-t-0">
                  <dt className="text-[13px] font-semibold text-muted">{k}</dt>
                  <dd className="text-[14.5px] font-bold text-ink">{v}</dd>
                </div>
              ))}
            </dl>
          </Card>
        </div>
      ) : (
        <form onSubmit={submit} noValidate aria-label="Edit personal details" className="grid gap-5 rounded-2xl border border-line bg-surface p-5">
          <div className="flex flex-wrap items-center gap-4 border-b border-fill pb-[18px]">
            <Avatar photo={draftPhoto} initials={initials} name={draft.name} size={72} />
            <div className="grid gap-1.5">
              <strong className="text-sm text-ink">Profile picture</strong>
              <span className="text-[12.5px] text-muted">JPG or PNG, square works best.</span>
              <div className="flex flex-wrap items-center gap-2">
                <label className="relative inline-flex h-8 cursor-pointer items-center rounded-full border-2 border-line-strong bg-surface px-3.5 text-[13px] font-bold text-text focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent hover:bg-fill">
                  Upload new photo
                  <input type="file" accept="image/*" onChange={pickPhoto} className="absolute inset-0 size-full cursor-pointer opacity-0" />
                </label>
                {draftPhoto && <Button size="sm" variant="ghost" onClick={removePhoto}>Remove photo</Button>}
              </div>
            </div>
          </div>

          <div className="grid gap-x-5 gap-y-4 [grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr))]">
            <TextField name="name" label="Full name" value={draft.name} onChange={(e) => set("name")(e.target.value)} error={errors.name} autoComplete="name" />
            <TextField name="email" label="Email address (your sign-in)" type="email" value={draft.email} readOnly autoComplete="email" />
            <TextField name="phone" label="Contact number" type="tel" value={draft.phone} onChange={(e) => set("phone")(e.target.value)} error={errors.phone} autoComplete="tel" placeholder="Optional" />
            <SelectField label="Gender" value={draft.gender} onChange={set("gender")} options={GENDERS} />
            <TextField name="dob" label="Date of birth" type="date" value={draft.dob} onChange={(e) => set("dob")(e.target.value)} autoComplete="bday" />
          </div>

          <div className="flex flex-wrap justify-end gap-2.5">
            <Button variant="secondary" onClick={discard}>Discard changes</Button>
            <Button variant="accent" type="submit"  disabled={saving}>{saving && <Spinner />}{saving ? "Saving…" : "Save changes"}</Button>
          </div>
        </form>
      )}
    </div>
  );
}
