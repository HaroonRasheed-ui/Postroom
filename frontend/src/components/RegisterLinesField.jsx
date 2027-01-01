import React from "react";
import { HINT_CLS } from "../ui/classes";

// Optional on sign-up: the company's lines of business (Finance advisory, Zakat, Tax...). Left empty, Taslim splits
// the profile into lines by itself after sign-up; they can always be edited in Settings.
export default function RegisterLinesField({ lines, setLines }) {
  const update = (i, key) => (e) => {
    const v = e.target.value;
    setLines((list) => list.map((l, k) => (k === i ? { ...l, [key]: v } : l)));
  };
  return (
    <fieldset className="grid gap-2 rounded-lg border border-line p-3 m-0">
      <legend className="text-[0.8125rem] font-semibold text-ink px-1">
        Business lines <span className={HINT_CLS}>optional</span>
      </legend>
      <p className={`${HINT_CLS} m-0`}>
        If the company has several lines of business (for example Accounting, Zakat, Tax), add each one. Leave this
        empty and Taslim will work them out from your description.
      </p>
      {lines.map((l, i) => (
        <div key={i} className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto] max-[540px]:grid-cols-1 gap-2 items-end">
          <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
            Line name
            <input value={l.name} onChange={update(i, "name")} placeholder="e.g. Zakat services" />
          </label>
          <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
            What you do in it
            <input value={l.description} onChange={update(i, "description")} placeholder="e.g. Zakat calculation and filing" />
          </label>
          <button type="button" className="text-xs underline text-muted mb-2" onClick={() => setLines((list) => list.filter((_, k) => k !== i))}>
            Remove
          </button>
        </div>
      ))}
      <div>
        <button type="button" className="text-[0.8125rem] font-semibold underline" onClick={() => setLines((list) => [...list, { name: "", description: "" }])}>
          + Add a business line
        </button>
      </div>
    </fieldset>
  );
}
