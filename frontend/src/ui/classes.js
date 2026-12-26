/** Reusable Tailwind CSS class compositions shared across Postroom pages. */

export const BTN_BASE =
  "inline-flex items-center justify-center gap-2 min-h-10 px-4 py-2 rounded-[10px] font-semibold text-[0.9375rem] leading-[1.2] no-underline whitespace-nowrap transition-all duration-150 disabled:opacity-50 disabled:cursor-not-allowed";

// Primary: indigo -> violet gradient with white text (see .gold-fill in index.css).
export const BTN_PRIMARY = `${BTN_BASE} gold-fill sheen border hover:not-disabled:-translate-y-px`;

export const BTN_GHOST = `${BTN_BASE} bg-surface text-ink border border-line-strong hover:bg-brand-soft hover:border-brand hover:text-ink active:bg-brand active:text-brand-ink`;

export const BTN_TEXT =
  "bg-transparent text-inherit py-1 px-0 text-left hover:text-brand-text disabled:opacity-50 disabled:cursor-not-allowed";

// Page header: a gradient banner in the section's own colours (see .glass-head); text is white.
export const PAGE_HEAD_CLS =
  "relative overflow-hidden grid grid-cols-[minmax(0,1fr)_auto] max-[720px]:grid-cols-1 gap-x-4 gap-y-1.5 items-center mb-4 rounded-[18px] text-white border border-white/15 shadow-[0_18px_40px_-22px_var(--sec)] py-4 px-5 [&_h1]:text-[1.4rem] [&_h1]:text-white [&_h1]:font-bold [&_h1]:tracking-tight max-[720px]:[&_h1]:text-[1.2rem] [&_p]:text-white/85 glass-head before:content-[''] before:absolute before:-right-10 before:-top-16 before:w-56 before:h-56 before:rounded-full before:border before:border-white/20 before:pointer-events-none";

export const PAGE_HEAD_PRIMARY =
  "inline-flex items-center justify-center gap-1.5 min-h-9 px-3.5 py-1 rounded-[10px] font-semibold text-[0.8125rem] leading-[1.2] no-underline whitespace-nowrap bg-white text-[#0e1525] border border-white shadow-[0_6px_16px_-8px_rgba(0,0,0,0.45)] hover:-translate-y-px hover:bg-white/90 transition-all";

export const PAGE_HEAD_GHOST =
  "inline-flex items-center justify-center gap-1.5 min-h-9 px-3.5 py-1 rounded-[10px] font-semibold text-[0.8125rem] leading-[1.2] no-underline whitespace-nowrap transition-all duration-150 bg-white/12 text-white border border-white/30 hover:bg-white/22 hover:text-white active:bg-white/30";

export const SECTION_TITLE_CLS =
  "font-display text-[1.0625rem] font-semibold m-0 mb-3 tracking-tight text-brand-text before:content-[''] before:inline-block before:w-1 before:h-[0.95em] before:mr-2 before:rounded-[2px] before:bg-[linear-gradient(var(--sec),var(--sec-2))] before:align-[-0.1em]";

export const CARD_CLS =
  "spotlight relative bg-surface backdrop-blur-[var(--glass-blur)] border border-line rounded-[16px] shadow-card overflow-hidden transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] hover:-translate-y-0.5 hover:border-brand-line hover:shadow-[0_18px_36px_-16px_var(--accent-glow)]";

export const PANEL_CLS =
  "spotlight relative bg-surface backdrop-blur-[var(--glass-blur)] border border-line rounded-[16px] shadow-card p-[clamp(1.125rem,2.5vw,1.5rem)] transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] hover:border-brand-line";

export const HINT_CLS = "text-muted text-[0.8125rem] leading-normal";
export const LEDE_CLS = "text-muted text-[1.0625rem] max-[720px]:text-[0.9375rem] leading-normal max-w-[66ch] m-0";

export const CHECKLINE_CLS =
  "flex gap-2.5 items-start text-[0.9375rem] font-medium [&_span]:text-ink [&_span]:font-medium [&_span]:ml-0 [&_input]:mt-0.5";

export const SPINNER_CLS =
  "inline-block w-[1em] h-[1em] shrink-0 border-2 border-current border-r-transparent rounded-full animate-spin";

export function statusPillClass(tone = "") {
  const base =
    "inline-flex items-center gap-1.5 py-0.5 px-2.5 rounded-full text-[0.75rem] font-semibold leading-[1.6] border m-0 whitespace-nowrap before:content-[''] before:w-1.5 before:h-1.5 before:rounded-full before:bg-current before:opacity-70";
  // Borders derive from the text colour so pills stay legible in both themes.
  if (tone === "ok") return `${base} bg-ok-soft text-ok border-[color-mix(in_srgb,var(--ok)_35%,transparent)]`;
  if (tone === "warn") return `${base} bg-warn-soft text-warn border-[color-mix(in_srgb,var(--warn)_35%,transparent)]`;
  if (tone === "err") return `${base} bg-danger-soft text-danger border-[color-mix(in_srgb,var(--danger)_35%,transparent)]`;
  return `${base} bg-brand-soft text-brand-text border-brand-line`;
}

export const AUTH_LAYOUT_CLS = "grid grid-cols-[minmax(0,5fr)_minmax(0,6fr)] max-[900px]:grid-cols-1 min-h-screen";
export const AUTH_MAIN_CLS =
  "flex items-center justify-center max-[720px]:items-start p-[clamp(1.5rem,5vw,4rem)_clamp(1rem,4vw,3rem)] bg-transparent";
export const AUTH_CARD_CLS =
  "spotlight relative w-full max-w-[440px] bg-surface backdrop-blur-[10px] border border-line rounded-[20px] shadow-pop overflow-hidden p-[clamp(1.5rem,3.5vw,2.25rem)] animate-fade-up before:content-[''] before:absolute before:inset-x-0 before:top-0 before:h-1 before:bg-[linear-gradient(90deg,#6366f1,#8b5cf6_50%,#ec4899)]";
