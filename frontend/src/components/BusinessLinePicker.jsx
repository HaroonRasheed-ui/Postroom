import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet, apiPost, apiPut, setBusinessLine } from "../api/client";
import { HINT_CLS } from "../ui/classes";

const KEY = "taslim_business_line";

// "Which line of business is this for?" on the Create page and the content plan. Shown only when the company has
// business lines; the choice is sent with generation requests (X-Business-Line) and cleared when leaving the page.
export default function BusinessLinePicker({ className = "" }) {
  const [lines, setLines] = useState([]);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState({ name: "", description: "" });
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [value, setValue] = useState(() => {
    try {
      return sessionStorage.getItem(KEY) || "";
    } catch {
      return "";
    }
  });

  useEffect(() => {
    let active = true;
    const load = () =>
      apiGet("/api/profile/business-lines", { cache: "no-store" }).then(({ ok, data }) => {
        if (!active || !ok) return;
        const list = data.business_lines || [];
        setLines(list);
        setValue((v) => (list.some((l) => l.id === v) ? v : ""));
      });
    load();
    window.addEventListener("taslim:business-lines", load);
    return () => {
      active = false;
      window.removeEventListener("taslim:business-lines", load);
      setBusinessLine("");
    };
  }, []);

  useEffect(() => {
    setBusinessLine(lines.some((l) => l.id === value) ? value : "");
    try {
      sessionStorage.setItem(KEY, value || "");
    } catch {
      /* private mode */
    }
  }, [value, lines]);

  async function addLine(e) {
    e.preventDefault();
    if (!draft.name.trim()) return;
    setBusy(true);
    setNote("");
    try {
      const { resp, data, ok } = await apiPut("/api/profile/business-lines", { business_lines: [...lines, draft] });
      if (!ok) return setNote(apiError(resp, data, "Could not add the line."));
      const list = data.business_lines || [];
      setLines(list);
      const added = list.find((l) => l.name === draft.name.trim());
      if (added) setValue(added.id);
      setDraft({ name: "", description: "" });
      setAdding(false);
      window.dispatchEvent(new CustomEvent("taslim:business-lines", { detail: list }));
    } finally {
      setBusy(false);
    }
  }

  async function suggestAndSave() {
    setBusy(true);
    setNote("");
    try {
      const { resp, data, ok } = await apiPost("/api/profile/business-lines/suggest", { save: true });
      if (!ok) return setNote(apiError(resp, data, "Could not suggest business lines."));
      setLines(data.business_lines || []);
      window.dispatchEvent(new CustomEvent("taslim:business-lines", { detail: data.business_lines || [] }));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={`grid gap-1 ${className}`}>
      <span className="text-[0.8125rem] font-semibold text-ink-2">Business line</span>
      {lines.length > 0 ? (
        <select value={value} onChange={(e) => setValue(e.target.value)} aria-label="Business line">
          <option value="">Whole company (all lines)</option>
          {lines.map((l) => (
            <option key={l.id} value={l.id}>{l.name}</option>
          ))}
        </select>
      ) : (
        <span className={HINT_CLS}>No business lines yet: posts use the whole company profile.</span>
      )}
      {adding ? (
        <form onSubmit={addLine} className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto] max-[640px]:grid-cols-1 gap-2 items-end">
          <input value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} placeholder="Line name, e.g. Zakat" />
          <input value={draft.description} onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))} placeholder="What you do in it" />
          <button type="submit" className="text-[0.8125rem] font-semibold underline" disabled={busy}>{busy ? "Saving…" : "Add"}</button>
        </form>
      ) : (
        <span className={HINT_CLS}>
          <button type="button" className="underline font-semibold" onClick={() => setAdding(true)}>+ Add a line</button>
          {!lines.length && (
            <>
              {" · "}
              <button type="button" className="underline font-semibold" onClick={suggestAndSave} disabled={busy}>
                {busy ? "Reading your profile…" : "Split my profile into lines"}
              </button>
            </>
          )}
          {" · "}<Link to="/profile">Edit lines</Link>
        </span>
      )}
      {note && <span className="text-[0.8125rem] text-danger">{note}</span>}
    </div>
  );
}
