import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiGet, setBusinessLine } from "../api/client";
import { HINT_CLS } from "../ui/classes";

const KEY = "taslim_business_line";

// "Which line of business is this for?" on the Create page and the content plan. Shown only when the company has
// business lines; the choice is sent with generation requests (X-Business-Line) and cleared when leaving the page.
export default function BusinessLinePicker({ className = "" }) {
  const [lines, setLines] = useState([]);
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

  if (!lines.length) return null;
  return (
    <label className={`grid gap-1 ${className}`}>
      <span className="text-[0.8125rem] font-semibold text-ink-2">Business line</span>
      <select value={value} onChange={(e) => setValue(e.target.value)}>
        <option value="">Whole company (all lines)</option>
        {lines.map((l) => (
          <option key={l.id} value={l.id}>{l.name}</option>
        ))}
      </select>
      <span className={HINT_CLS}>
        Posts, plans and videos talk only about the chosen line and its offers. <Link to="/profile">Edit lines</Link>
      </span>
    </label>
  );
}
