/** Shared HTTP client and error parser for Postroom's FastAPI backend. */

export async function readJsonSafe(resp) {
  try {
    return await resp.json();
  } catch {
    return {};
  }
}

/** Extract a readable message from FastAPI/Pydantic responses (including 422 validation errors). */
export function apiError(resp, data, fallback = "Something went wrong. Try again.") {
  if (data && typeof data.message === "string" && data.message) {
    return data.message;
  }
  const det = data && data.detail;
  if (typeof det === "string" && det) {
    return det;
  }
  if (Array.isArray(det) && det.length) {
    return det
      .map((e) => {
        const field = (e.loc || []).filter((p) => p !== "body").join(" ").replace(/_/g, " ");
        const msg = String(e.msg || "is invalid").replace(/^Value error, /, "");
        return field ? `${field}: ${msg}` : msg;
      })
      .join("; ");
  }
  if (resp && resp.status === 401) {
    return "Your session has expired. Sign in again.";
  }
  return fallback;
}

// The line of business chosen on the Create page or content plan (finance, zakat, tax...). The server narrows the
// company to it for generation requests only; profile and offers pages always see the whole company.
let BUSINESS_LINE = "";
export function setBusinessLine(id) {
  BUSINESS_LINE = id || "";
}
export function getBusinessLine() {
  return BUSINESS_LINE;
}

export async function apiRequest(url, options = {}) {
  const { method = "GET", body, headers = {}, ...rest } = options;
  const init = {
    method,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...(BUSINESS_LINE ? { "X-Business-Line": BUSINESS_LINE } : {}), ...headers },
    ...rest,
  };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const resp = await fetch(url, init);
  const data = await readJsonSafe(resp);
  return { resp, data, ok: resp.ok && data?.ok !== false };
}

export function apiGet(url, options = {}) {
  return apiRequest(url, { method: "GET", ...options });
}

export function apiPost(url, body, options = {}) {
  return apiRequest(url, { method: "POST", body, ...options });
}

export function apiPut(url, body, options = {}) {
  return apiRequest(url, { method: "PUT", body, ...options });
}

export function apiPatch(url, body, options = {}) {
  return apiRequest(url, { method: "PATCH", body, ...options });
}

export function apiDelete(url, options = {}) {
  return apiRequest(url, { method: "DELETE", ...options });
}
