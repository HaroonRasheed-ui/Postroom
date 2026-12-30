// Readable channel names and local times for every screen (F-12, F-32): never show raw codes like FACEBOOK_PAGE.
const CHANNELS = {
  linkedin: "LinkedIn",
  linkedin_personal: "LinkedIn (personal)",
  linkedin_organization: "LinkedIn (company page)",
  facebook: "Facebook",
  facebook_page: "Facebook page",
  instagram: "Instagram",
  instagram_reels: "Instagram Reels",
  instagram_feed: "Instagram",
  tiktok: "TikTok",
  twitter_x: "X",
  x: "X",
  youtube: "YouTube",
};

export function channelLabel(code) {
  const key = String(code || "").trim().toLowerCase();
  if (!key) return "";
  return CHANNELS[key] || key.replace(/_/g, " ").replace(/\b\w/g, (m) => m.toUpperCase());
}

// Server times are stored in UTC without a zone ("2026-12-29T18:05:25"): show them in the viewer's local time.
export function localTime(value) {
  if (!value) return "";
  let s = String(value).trim().replace(" ", "T");
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?$/.test(s)) s += "Z";
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
