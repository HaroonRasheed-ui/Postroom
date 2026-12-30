// Does a connected social account look like this workspace? Used to warn before publishing under another
// business's name (for example a "Balancia Tech" account inside the "BlueLedger" workspace).
const STOP = new Set(["the", "and", "co", "company", "ltd", "llc", "inc", "est", "group", "official", "page", "sa", "ksa"]);

function tokens(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/^@/, "")
    .replace(/[^a-z0-9\u0600-\u06ff]+/g, " ")
    .split(" ")
    .filter((t) => t.length >= 3 && !STOP.has(t));
}

export function accountMismatch(accountName, companyName) {
  const a = tokens(accountName);
  const c = tokens(companyName);
  if (!a.length || !c.length) return false;
  const joinedA = a.join("");
  const joinedC = c.join("");
  if (joinedA.includes(joinedC) || joinedC.includes(joinedA)) return false;
  return !a.some((x) => c.some((y) => x.startsWith(y) || y.startsWith(x)));
}
