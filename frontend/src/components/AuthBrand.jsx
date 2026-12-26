import React from "react";
import LogoBadge from "./LogoBadge";
import MotionToggle from "./MotionToggle";

export default function AuthBrand({
  label,
  title,
  description,
  foot,
  ordered = false,
  showLogo = true,
  customLogoUrl = null,
  compact = false,
  children,
}) {
  const ListTag = ordered ? "ol" : "ul";
  const brandNode = customLogoUrl ? (
    <LogoBadge logoUrl={customLogoUrl} alt="Workspace logo" size="auth" />
  ) : showLogo ? (
    <LogoBadge logoUrl={null} alt="Postroom" size="auth" />
  ) : (
    <LogoBadge logoUrl={null} alt="Postroom" size="auth" />
  );

  return (
    <section
      className={`relative overflow-hidden flex flex-col text-side-ink glass-auth border-r border-white/10 max-[900px]:border-r-0 max-[900px]:border-b ${
        compact
          ? "items-center justify-center p-[clamp(1.25rem,2.4vw,2rem)]"
          : "justify-between gap-10 p-[clamp(1.5rem,4vw,3.5rem)] max-[900px]:gap-5"
      }`}
      aria-label={label}
    >
      <MotionToggle variant="dark" className="absolute left-4 top-4 z-[2] text-xs" />
      <span aria-hidden="true" className="pointer-events-none absolute -left-24 bottom-[-6rem] w-[26rem] h-[26rem] rounded-full blur-3xl opacity-60" style={{ background: "radial-gradient(circle, rgba(236,72,153,0.45), transparent 65%)" }} />
      <span aria-hidden="true" className="pointer-events-none absolute right-[-8rem] top-[18%] w-[24rem] h-[24rem] rounded-full blur-3xl opacity-60" style={{ background: "radial-gradient(circle, rgba(99,102,241,0.55), transparent 65%)" }} />
      <svg
        aria-hidden="true"
        viewBox="0 0 100 100"
        className="postroom-motion-orb-a pointer-events-none absolute -right-36 -top-36 w-[26rem] h-[26rem] max-[900px]:w-64 max-[900px]:h-64 max-[900px]:-right-24 max-[900px]:-top-24"
      >
        <g fill="none" stroke="var(--accent-on-dark)" strokeWidth="0.6" opacity="0.55">
          <rect x="20" y="20" width="60" height="60" rx="3" />
          <rect x="20" y="20" width="60" height="60" rx="3" transform="rotate(45 50 50)" />
          <rect x="32" y="32" width="36" height="36" rx="2" />
          <rect x="32" y="32" width="36" height="36" rx="2" transform="rotate(45 50 50)" />
        </g>
      </svg>

      {compact ? (
        <div className="relative z-[1] flex w-full max-w-[440px] flex-col gap-6">
          {brandNode}
          <div>
            <h1 className="text-side-ink leading-[1.12] max-[720px]:text-[1.5rem] max-[720px]:m-0 text-[clamp(1.5rem,2.4vw,2.1rem)] mb-2.5 max-w-[440px]">
              {title}
            </h1>
            <p className="leading-normal text-side-ink max-[720px]:hidden text-base mb-0 max-w-[440px]">
              {description}
            </p>
            <ListTag className="list-none mb-0 p-0 grid max-[720px]:hidden mt-4 gap-3 text-[15px] w-full max-w-[440px]">
              {children}
            </ListTag>
            {foot && (
              <p className="relative z-[1] mt-4 mb-0 max-w-[440px] text-base font-medium leading-snug text-side-ink/85">
                {foot}
              </p>
            )}
            <ProductPreview />
          </div>
        </div>
      ) : (
        <>
          {brandNode}
          <div className="relative z-[1]">
            <h1 className="text-side-ink leading-[1.12] max-[720px]:text-[1.5rem] max-[720px]:m-0 text-[clamp(1.875rem,3.4vw,2.75rem)] mb-4 max-w-[17ch]">
              {title}
            </h1>
            <p className="leading-normal text-side-ink max-[720px]:hidden text-[1.0625rem] max-w-[46ch]">
              {description}
            </p>
            <ListTag className="list-none mb-0 p-0 grid max-[720px]:hidden mt-7 gap-3.5 max-w-[46ch]">
              {children}
            </ListTag>
            <ProductPreview />
          </div>
          <p className="relative z-[1] m-0 text-[0.75rem] text-side-muted">{foot}</p>
        </>
      )}
    </section>
  );
}

export function AuthPoint({ badge, children }) {
  return (
    <li className="grid grid-cols-[1.5rem_1fr] gap-3 items-start text-side-ink">
      <span className="w-6 h-6 rounded-full grid place-items-center gold-fill border text-[0.75rem] font-bold">
        {badge}
      </span>
      <span>{children}</span>
    </li>
  );
}

function ProductPreview() {
  return (
    <div aria-hidden="true" className="max-[900px]:hidden mt-9 relative max-w-[420px]">
      <div className="rounded-[18px] border border-white/15 bg-white/[0.07] backdrop-blur-md p-4 shadow-[0_30px_60px_-30px_rgba(0,0,0,0.8)] rotate-[-1.5deg]">
        <div className="flex items-center gap-2.5">
          <span className="w-9 h-9 rounded-full" style={{ background: "linear-gradient(135deg,#6366f1,#ec4899)" }} />
          <div className="flex-1">
            <div className="h-2.5 w-28 rounded-full bg-white/70" />
            <div className="h-2 w-16 rounded-full bg-white/30 mt-1.5" />
          </div>
          <span className="rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold bg-[rgba(16,185,129,0.22)] text-[#a7f3d0] border border-[rgba(16,185,129,0.4)]">Approved</span>
        </div>
        <div className="mt-3 h-28 rounded-[12px]" style={{ background: "linear-gradient(135deg,#312e81 0%,#6d28d9 50%,#db2777 100%)" }} />
        <div className="mt-3 grid gap-1.5">
          <div className="h-2 w-full rounded-full bg-white/40" />
          <div className="h-2 w-4/5 rounded-full bg-white/25" />
        </div>
      </div>
      <div className="absolute -right-4 -bottom-5 rounded-[14px] border border-white/15 bg-[#0b1020]/80 backdrop-blur-md px-3.5 py-2.5 shadow-xl rotate-[2deg]">
        <p className="m-0 text-[0.6875rem] uppercase tracking-[0.12em] text-[#98a3c3]">Published to</p>
        <p className="m-0 text-[0.875rem] font-semibold text-white">5 channels · 1 click</p>
      </div>
    </div>
  );
}
