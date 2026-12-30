import React, { useEffect, useState } from "react";
import { apiError, apiGet, apiPost } from "../../api/client";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS } from "../../ui/classes";

/** Text on image (one fixed template). Changes the words over the same picture: no new picture, no allowance. */
export default function ImageTextEditor({ draft, disabled, onSaved }) {
  const ov = draft?.overlay || {};
  const [open, setOpen] = useState(Boolean(draft?.overlay));
  const [headline, setHeadline] = useState(ov.headline || "");
  const [secondLine, setSecondLine] = useState(ov.second_line || "");
  const [price, setPrice] = useState(ov.price || "");
  const [position, setPosition] = useState(ov.position || "bottom");
  const [size, setSize] = useState(ov.size || "medium");
  const [prices, setPrices] = useState([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const o = draft?.overlay || {};
    setHeadline(o.headline || "");
    setSecondLine(o.second_line || "");
    setPrice(o.price || "");
    setPosition(o.position || "bottom");
    setSize(o.size || "medium");
  }, [draft?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return;
    apiGet("/api/profile/offers", { cache: "no-store" })
      .then(({ data, ok }) => {
        if (ok) setPrices((data.offers || []).map((o) => o.price).filter(Boolean));
      })
      .catch(() => {});
  }, [open]);

  async function save(clear = false) {
    setBusy(true);
    try {
      const body = clear
        ? { draft_id: draft.id }
        : { draft_id: draft.id, headline, second_line: secondLine, price, position, size };
      const { resp, data, ok } = await apiPost("/api/studio/image-text", body);
      const warn = (data.warnings || []).join(" ");
      onSaved?.(ok ? data.draft : null, ok ? `${data.message}${warn ? ` ${warn}` : ""}` : apiError(resp, data, "Could not place the text."), ok);
      if (ok && clear) {
        setHeadline("");
        setSecondLine("");
        setPrice("");
      }
    } finally {
      setBusy(false);
    }
  }

  async function uploadOwn(file) {
    if (!file) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("draft_id", String(draft.id));
      fd.append("photo", file);
      const resp = await fetch("/api/studio/own-photo", { method: "POST", body: fd, credentials: "same-origin" });
      const data = await resp.json().catch(() => ({}));
      const ok = resp.ok && data.ok !== false;
      onSaved?.(ok ? data.draft : null, ok ? data.message : data.message || "Could not use that photo.", ok);
    } finally {
      setBusy(false);
    }
  }

  const ownPhoto = (
    <label className={`${BTN_GHOST} cursor-pointer m-0`}>
      Use my own photo
      <input type="file" accept="image/png,image/jpeg,image/webp" className="sr-only" disabled={disabled || busy}
        onChange={(e) => uploadOwn(e.target.files?.[0])} />
    </label>
  );

  if (!open) {
    return (
      <div className="flex flex-wrap gap-2">
        <button type="button" className={BTN_GHOST} disabled={disabled} onClick={() => setOpen(true)}>
          Add or edit text on the picture
        </button>
        {ownPhoto}
      </div>
    );
  }
  return (
    <div className="grid gap-2.5 w-full">
      <p className={`${HINT_CLS} m-0`}>
        Text on the picture. Changing it keeps the same picture and uses no image allowance.
      </p>
      <label className="m-0">
        Headline
        <input dir="auto" maxLength={90} value={headline} onChange={(e) => setHeadline(e.target.value)} />
      </label>
      <label className="m-0">
        Second line <span>Optional</span>
        <input dir="auto" maxLength={120} value={secondLine} onChange={(e) => setSecondLine(e.target.value)} />
      </label>
      <label className="m-0">
        Price <span>{prices.length ? "From your saved offers, or type one" : "Optional"}</span>
        <input dir="auto" list="savedOfferPrices" maxLength={40} value={price} onChange={(e) => setPrice(e.target.value)} />
        <datalist id="savedOfferPrices">
          {prices.map((p) => (
            <option key={p} value={p} />
          ))}
        </datalist>
      </label>
      <div className="grid grid-cols-2 gap-2">
        <label className="m-0">
          Position
          <select value={position} onChange={(e) => setPosition(e.target.value)}>
            <option value="top">Top</option>
            <option value="middle">Middle</option>
            <option value="bottom">Bottom</option>
          </select>
        </label>
        <label className="m-0">
          Text size
          <select value={size} onChange={(e) => setSize(e.target.value)}>
            <option value="small">Small</option>
            <option value="medium">Medium</option>
            <option value="large">Large</option>
          </select>
        </label>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={BTN_PRIMARY} disabled={disabled || busy || !(headline || secondLine || price)}
          onClick={() => save(false)}>
          {busy ? "Placing text…" : "Apply text"}
        </button>
        {draft?.overlay && (
          <button type="button" className={BTN_GHOST} disabled={disabled || busy} onClick={() => save(true)}>
            Remove text
          </button>
        )}
        {ownPhoto}
      </div>
    </div>
  );
}
