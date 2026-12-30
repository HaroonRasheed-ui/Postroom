import { useState } from "react";

/** File picker with our own button and wording (the browser's "Choose File / No file chosen" cannot be translated).
 * Place it inside a <label>; every input prop is passed through. */
export default function FileInput({ onChange, disabled, className = "", ...props }) {
  const [name, setName] = useState("");
  return (
    <span className={`flex items-center gap-2.5 min-h-[42px] rounded-[10px] border border-line bg-surface px-2.5 py-1.5 ${disabled ? "opacity-60" : "cursor-pointer"} ${className}`}>
      <span className="rounded-[8px] bg-surface-2 border border-line px-3 py-1 text-[0.8125rem] font-semibold text-ink">Choose file</span>
      {name ? (
        <span className="text-[0.8125rem] text-ink truncate" data-no-translate>{name}</span>
      ) : (
        <span className="text-[0.8125rem] text-muted">No file chosen</span>
      )}
      <input
        {...props}
        type="file"
        disabled={disabled}
        className="sr-only"
        onChange={(e) => {
          setName(Array.from(e.target.files || []).map((f) => f.name).join(", "));
          if (onChange) onChange(e);
        }}
      />
    </span>
  );
}
