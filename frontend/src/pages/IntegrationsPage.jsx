import React, { useCallback, useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import {
  BTN_GHOST,
  BTN_PRIMARY,
  BTN_TEXT,
  CARD_CLS,
  CHECKLINE_CLS,
  HINT_CLS,
  LEDE_CLS,
  PAGE_HEAD_CLS,
  PAGE_HEAD_GHOST,
  PANEL_CLS,
  SECTION_TITLE_CLS,
  statusPillClass,
} from "../ui/classes";

function IntegrationAppCard({ app, onSaved, onRemoved, onError }) {
  const spec = app.spec;
  const [clientId, setClientId] = useState(app.source === "db" ? app.client_id || "" : "");
  const [clientSecret, setClientSecret] = useState("");
  const [redirectUri, setRedirectUri] = useState(app.redirect_uri || "");
  const [extra, setExtra] = useState(() => {
    const init = {};
    (spec.extra_fields || []).forEach((f) => {
      if (f.kind === "checkbox") {
        init[f.name] = Boolean(app.extra?.[f.name]);
      } else {
        init[f.name] = app.extra?.[f.name] || "";
      }
    });
    return init;
  });
  const [copyLabel, setCopyLabel] = useState("Copy");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setClientId(app.source === "db" ? app.client_id || "" : "");
    setClientSecret("");
    setRedirectUri(app.redirect_uri || "");
    const nextExtra = {};
    (spec.extra_fields || []).forEach((f) => {
      if (f.kind === "checkbox") {
        nextExtra[f.name] = Boolean(app.extra?.[f.name]);
      } else {
        nextExtra[f.name] = app.extra?.[f.name] || "";
      }
    });
    setExtra(nextExtra);
  }, [app, spec.extra_fields]);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(String(app.redirect_uri || "").trim());
      setCopyLabel("Copied");
    } catch {
      setCopyLabel("Select and copy");
    }
    setTimeout(() => setCopyLabel("Copy"), 2000);
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (saving) return;
    setSaving(true);
    try {
      const { resp, data, ok } = await apiPost(`/api/integrations/${app.key}`, {
        client_id: clientId,
        client_secret: clientSecret,
        redirect_uri: redirectUri,
        extra,
      });
      if (!ok) {
        onError(apiError(resp, data, `Could not save ${spec.display_name}.`));
        return;
      }
      setClientSecret("");
      onSaved(data.message || `${spec.display_name} saved.`);
    } catch {
      onError("Can't reach the server. Check your connection and try again.");
    } finally {
      setSaving(false);
    }
  }

  async function handleRemove() {
    const confirmed = window.confirm(
      `Remove the ${spec.display_name} app details? Client companies will not be able to connect or refresh ${spec.display_name} until they are added again.`
    );
    if (!confirmed || saving) return;
    setSaving(true);
    try {
      const { resp, data, ok } = await apiPost(`/api/integrations/${app.key}/remove`);
      if (!ok) {
        onError(apiError(resp, data, `Could not remove ${spec.display_name}.`));
        return;
      }
      onRemoved(data.message || `${spec.display_name} app details removed.`);
    } catch {
      onError("Can't reach the server. Try again.");
    } finally {
      setSaving(false);
    }
  }

  const secretPlaceholder =
    app.has_saved_secret && app.secret_last4
      ? `Saved •••• ${app.secret_last4} (leave empty to keep)`
      : app.has_saved_secret
        ? "Saved (leave empty to keep)"
        : "Paste the secret";

  return (
    <article
      className={`${CARD_CLS} p-5 grid gap-2 hover:shadow-[0_12px_28px_-14px_rgba(18,59,115,0.22)]`}
      id={`app-${app.key}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 text-brand-text">{spec.display_name}</h2>
        {app.secret_unreadable ? (
          <span className={statusPillClass("err")}>Secret needs re-entering</span>
        ) : app.configured && app.source === "db" ? (
          <span className={statusPillClass("ok")}>Set up</span>
        ) : app.configured ? (
          <span className={statusPillClass("warn")}>Using server settings</span>
        ) : (
          <span className={statusPillClass("")}>{app.key === "tiktok" ? "Not configured" : "Not set up"}</span>
        )}
        {app.key === "tiktok" && (
          <span className={statusPillClass(extra.env === "production" ? "ok" : "warn")}>
            {extra.env === "production" ? "Production" : "Sandbox"}
          </span>
        )}
      </div>
      <p className={HINT_CLS}>{`Used for ${spec.covers}.`}</p>
      {app.key === "tiktok" && !extra.audited && (
        <div className="py-2 px-3 rounded-[8px] border border-amber-500/30 bg-amber-500/10 text-xs text-ink">
          Test mode: TikTok posts are visible only to you (Only me), and the TikTok account must be set to Private.
        </div>
      )}
      {app.source === "env" && (
        <p className={HINT_CLS}>
          This app currently comes from the server's {spec.env_id} / {spec.env_secret} settings.
          Saving here replaces them.
        </p>
      )}
      {app.secret_unreadable && (
        <p className={HINT_CLS}>
          The saved secret can't be read any more (the server's encryption key changed). Paste the
          secret again and save.
        </p>
      )}

      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] max-[860px]:grid-cols-1 gap-6 mt-2">
        <section>
          <h3 className="m-0 mb-2 text-[0.95rem]">1. In the {spec.display_name} developer portal</h3>
          <ol className="m-0 mb-3 pl-5 grid gap-1.5 text-ink-2 text-[0.85rem]">
            {(spec.steps || []).map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
          <p className="mt-3 mb-1.5 text-[0.85rem] font-semibold text-ink-2">
            Redirect URL to paste into the portal
          </p>
          <div className="flex items-center gap-2 py-2 px-2.5 border border-line rounded-[8px] bg-surface-2">
            <code className="flex-1 min-w-0 break-words text-[0.85rem]" id={`redirect-${app.key}`}>
              {app.redirect_uri}
            </code>
            <button type="button" className={BTN_GHOST} onClick={handleCopy}>
              {copyLabel}
            </button>
          </div>
          <p className="mt-3 mb-1.5 text-[0.85rem] font-semibold text-ink-2">
            Permissions (scopes) to enable
          </p>
          <p className="flex flex-wrap gap-1.5 m-0 mb-3">
            {(spec.permissions || []).map((s) => (
              <code
                key={s}
                className="py-0.5 px-2 border border-line rounded-[8px] bg-surface-2 text-[0.78rem]"
              >
                {s}
              </code>
            ))}
          </p>
          <p className={HINT_CLS}>
            <strong>Review:</strong> {spec.review}
          </p>
          <p className={HINT_CLS}>
            <a href={spec.portal_url} target="_blank" rel="noopener noreferrer">
              Open the developer portal
            </a>
            {" · Docs:"}
            {(spec.docs || []).map((d, idx) => (
              <React.Fragment key={d}>
                {" "}
                <a href={d} target="_blank" rel="noopener noreferrer">
                  {idx + 1}
                </a>
              </React.Fragment>
            ))}
          </p>
        </section>

        <section>
          <h3 className="m-0 mb-2 text-[0.95rem]">2. Paste the app details here</h3>
          <form onSubmit={handleSubmit} className="grid gap-4" autoComplete="off">
            <label>
              {spec.id_label}
              <input
                type="text"
                name="client_id"
                required
                maxLength={256}
                spellCheck={false}
                value={clientId}
                onChange={(e) => setClientId(e.target.value)}
              />
            </label>
            <label>
              {spec.secret_label}
              <input
                type="password"
                name="client_secret"
                maxLength={512}
                autoComplete="new-password"
                spellCheck={false}
                required={!app.has_saved_secret}
                placeholder={secretPlaceholder}
                value={clientSecret}
                onChange={(e) => setClientSecret(e.target.value)}
              />
            </label>
            <label>
              Redirect URL
              <input
                type="url"
                name="redirect_uri"
                maxLength={500}
                spellCheck={false}
                value={redirectUri}
                onChange={(e) => setRedirectUri(e.target.value)}
              />
              <span className={HINT_CLS}>
                {app.key === "tiktok"
                  ? "TikTok web redirects must be a public https address. localhost is not accepted."
                  : `Must match the portal exactly. Suggested: ${app.suggested_redirect_uri}`}
              </span>
            </label>
            {(spec.extra_fields || []).map((f) =>
              f.kind === "checkbox" ? (
                <label key={f.name} className={CHECKLINE_CLS}>
                  <input
                    type="checkbox"
                    checked={Boolean(extra[f.name])}
                    onChange={(e) =>
                      setExtra((prev) => ({ ...prev, [f.name]: e.target.checked }))
                    }
                  />
                  <span>
                    {f.label}
                    <br />
                    <span className={HINT_CLS}>{f.help}</span>
                  </span>
                </label>
              ) : f.kind === "select" ? (
                <label key={f.name}>
                  {f.label}
                  <select
                    value={extra[f.name] || "sandbox"}
                    onChange={(e) =>
                      setExtra((prev) => ({ ...prev, [f.name]: e.target.value }))
                    }
                  >
                    <option value="sandbox">Sandbox</option>
                    <option value="production">Production</option>
                  </select>
                  <span className={HINT_CLS}>{f.help}</span>
                </label>
              ) : (
                <label key={f.name}>
                  {f.label}
                  <input
                    type="text"
                    maxLength={200}
                    spellCheck={false}
                    value={extra[f.name] || ""}
                    onChange={(e) =>
                      setExtra((prev) => ({ ...prev, [f.name]: e.target.value }))
                    }
                  />
                  <span className={HINT_CLS}>{f.help}</span>
                </label>
              )
            )}
            <div className="flex flex-wrap gap-2 items-center">
              <button type="submit" className={BTN_PRIMARY} disabled={saving}>
                {saving ? "Saving…" : `Save ${spec.display_name}`}
              </button>
            </div>
          </form>
          {app.has_saved_secret && (
            <div className="inline-flex mt-2">
              <button type="button" className={BTN_TEXT} disabled={saving} onClick={handleRemove}>
                Remove these app details
              </button>
            </div>
          )}
        </section>
      </div>
    </article>
  );
}

export default function IntegrationsPage() {
  useDocumentTitle("Platform setup");
  const { company } = useAuth();
  const { hash } = useLocation();
  const [apps, setApps] = useState([]);
  const [metaCards, setMetaCards] = useState({ facebook: null, instagram: null, x: null });
  const [xAccounts, setXAccounts] = useState([]);
  const [selectedXAccount, setSelectedXAccount] = useState("");
  const [checkingX, setCheckingX] = useState(false);
  const [selectingX, setSelectingX] = useState(false);
  const [disconnectingMeta, setDisconnectingMeta] = useState(false);
  const [mediaSource, setMediaSource] = useState(null);
  const [testingMediaLink, setTestingMediaLink] = useState(false);
  const [loading, setLoading] = useState(true);
  const [banner, setBanner] = useState(null);

  const loadIntegrations = useCallback(async () => {
    try {
      const [intRes, accRes, mediaRes] = await Promise.all([
        apiGet("/api/integrations", { cache: "no-store" }),
        apiGet("/api/accounts", { cache: "no-store" }),
        apiGet("/api/media/source", { cache: "no-store" }),
      ]);
      if (mediaRes.ok) {
        setMediaSource(mediaRes.data);
      }
      const { resp, data, ok } = intRes;
      if (!ok) {
        setBanner({ message: apiError(resp, data, "Could not load integrations."), kind: "error" });
      } else {
        setApps(data.apps || []);
        if (data.flash && data.flash.message) {
          setBanner(data.flash);
        }
      }
      if (accRes.ok && accRes.data?.cards) {
        const cards = accRes.data.cards;
        const xCard = cards.find((c) => c.platform === "twitter_x") || null;
        setMetaCards({
          facebook: cards.find((c) => c.platform === "facebook_page") || null,
          instagram: cards.find((c) => c.platform === "instagram_reels") || null,
          x: xCard,
        });
        const list = Array.isArray(accRes.data.x_accounts) ? accRes.data.x_accounts : [];
        setXAccounts(list);
        const active = list.find((a) => a.selected) || list[0];
        setSelectedXAccount(active?.account_id || xCard?.account_id || "");
      }
    } catch {
      setBanner({ message: "Can't reach the server. Refresh to try again.", kind: "error" });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadIntegrations();
  }, [loadIntegrations]);

  useEffect(() => {
    if (!loading && hash) {
      const el = document.getElementById(hash.slice(1));
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [loading, hash]);

  return (
    <>
      <div className={PAGE_HEAD_CLS}>
        <p className="col-start-1 relative m-0 mb-1 text-accent-on-dark text-[0.8125rem] font-semibold tracking-[0.02em]">
          Admin · {company?.company_name}
        </p>
        <h1 className="col-start-1 relative mb-0 text-side-ink">Platform setup</h1>
        <div className="col-start-2 row-start-1 row-span-3 self-center flex gap-2 relative max-[720px]:col-start-1 max-[720px]:row-auto">
          <Link className={PAGE_HEAD_GHOST} to="/accounts">
            Back to Social Accounts
          </Link>
        </div>
      </div>

      <FlashBanner flash={banner} />

      {loading ? (
        <p className={HINT_CLS}>Loading platform setup…</p>
      ) : (
        <div className="grid gap-4">
          <section className={`${CARD_CLS} py-4 px-5 flex flex-wrap items-center justify-between gap-4`}>
            <div>
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <h2 className="m-0 text-base font-bold text-ink">Facebook Page &amp; Instagram</h2>
                {metaCards.facebook?.status === "connected" ? (
                  <span className={statusPillClass("ok")}>Connected</span>
                ) : metaCards.facebook?.status === "needs_reconnect" ? (
                  <span className={statusPillClass("warn")}>Reconnect needed</span>
                ) : (
                  <span className={statusPillClass("")}>Not connected</span>
                )}
              </div>
              <p className={`${HINT_CLS} m-0 mt-1`}>
                {metaCards.facebook?.account_name
                  ? `Page: ${metaCards.facebook.account_name}`
                  : "Page: Not connected"}
                {" · "}
                {metaCards.instagram?.account_name
                  ? `Instagram: ${metaCards.instagram.account_name}`
                  : "Instagram: Not connected"}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <a className={BTN_PRIMARY} href="/auth/meta/start">
                {metaCards.facebook?.status === "needs_reconnect" ? "Reconnect Facebook" : "Connect Facebook"}
              </a>
              {(metaCards.facebook?.status === "connected" ||
                metaCards.instagram?.status === "connected" ||
                metaCards.facebook?.status === "needs_reconnect") && (
                <button
                  type="button"
                  className={BTN_GHOST}
                  disabled={disconnectingMeta}
                  onClick={async () => {
                    setDisconnectingMeta(true);
                    try {
                      await apiPost("/api/accounts/disconnect", { platform: "facebook_page" });
                      await apiPost("/api/accounts/disconnect", { platform: "instagram_reels" });
                      setBanner({ message: "Facebook & Instagram disconnected.", kind: "ok" });
                      await loadIntegrations();
                    } catch {
                      setBanner({ message: "Could not disconnect Facebook & Instagram.", kind: "error" });
                    } finally {
                      setDisconnectingMeta(false);
                    }
                  }}
                >
                  {disconnectingMeta ? "Disconnecting…" : "Disconnect"}
                </button>
              )}
            </div>
          </section>

          <section className={`${CARD_CLS} py-4 px-5 flex flex-col gap-3`}>
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <h2 className="m-0 text-base font-bold text-ink">X (Twitter)</h2>
                  {metaCards.x?.status === "connected" ? (
                    <span className={statusPillClass("ok")}>Connected</span>
                  ) : metaCards.x?.status === "needs_reconnect" ? (
                    <span className={statusPillClass("warn")}>Reconnect needed</span>
                  ) : metaCards.x?.status === "not_set_up" ? (
                    <span className={statusPillClass("")}>Not configured</span>
                  ) : (
                    <span className={statusPillClass("")}>Not connected</span>
                  )}
                </div>
                <div className={`${HINT_CLS} m-0 mt-1.5 flex flex-wrap gap-x-4 gap-y-1`}>
                  <span>
                    Username: <strong>{metaCards.x?.account_name || "Not connected"}</strong>
                  </span>
                  <span>
                    Account ID: <strong>{metaCards.x?.account_id || "—"}</strong>
                  </span>
                  <span>
                    Authorization:{" "}
                    <strong>
                      {metaCards.x?.authorization_status === "authorized"
                        ? "Authorized (OAuth 2.0)"
                        : metaCards.x?.authorization_status === "refreshable"
                          ? "Authorized (Refresh ready)"
                          : metaCards.x?.authorization_status === "reconnect_required"
                            ? "Reconnect required"
                            : metaCards.x?.authorization_status === "not_configured"
                              ? "App not configured"
                              : "Not authorized"}
                    </strong>
                  </span>
                </div>
                {metaCards.x?.status_message && (
                  <p className="m-0 mt-1 text-xs font-medium text-amber-700">{metaCards.x.status_message}</p>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                {metaCards.x?.status === "connected" || metaCards.x?.status === "needs_reconnect" ? (
                  <a className={BTN_PRIMARY} href="/auth/x/start?next=/integrations">
                    Reconnect Account
                  </a>
                ) : (
                  <a className={BTN_PRIMARY} href="/auth/x/start?next=/integrations">
                    Connect X Account
                  </a>
                )}
                <button
                  type="button"
                  className={BTN_GHOST}
                  disabled={checkingX}
                  onClick={async () => {
                    setCheckingX(true);
                    try {
                      const { resp, data } = await apiPost("/api/accounts/x/check", {});
                      setBanner({
                        message: data?.message || apiError(resp, data, "Could not verify X connection."),
                        kind: data?.ok ? "ok" : "error",
                      });
                      await loadIntegrations();
                    } catch {
                      setBanner({ message: "Could not check X connection.", kind: "error" });
                    } finally {
                      setCheckingX(false);
                    }
                  }}
                >
                  {checkingX ? "Checking…" : "Check Connection"}
                </button>
                {(metaCards.x?.status === "connected" || metaCards.x?.status === "needs_reconnect") && (
                  <button
                    type="button"
                    className={BTN_GHOST}
                    disabled={disconnectingMeta}
                    onClick={async () => {
                      setDisconnectingMeta(true);
                      try {
                        await apiPost("/api/accounts/disconnect", { platform: "twitter_x" });
                        setBanner({ message: "X (Twitter) disconnected.", kind: "ok" });
                        await loadIntegrations();
                      } catch {
                        setBanner({ message: "Could not disconnect X (Twitter).", kind: "error" });
                      } finally {
                        setDisconnectingMeta(false);
                      }
                    }}
                  >
                    {disconnectingMeta ? "Disconnecting…" : "Disconnect Account"}
                  </button>
                )}
              </div>
            </div>

            {xAccounts.length > 0 && (
              <div className="pt-3 border-t border-black/10 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[260px]">
                  <span className="text-xs font-semibold text-ink shrink-0">Connected X Account:</span>
                  <select
                    className="w-auto min-w-[240px] max-w-md rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-xs text-ink"
                    value={selectedXAccount}
                    onChange={(e) => setSelectedXAccount(e.target.value)}
                  >
                    {xAccounts.map((acc) => (
                      <option key={acc.account_id} value={acc.account_id}>
                        {acc.account_name || acc.account_id} (ID: {acc.account_id})
                      </option>
                    ))}
                  </select>
                </div>
                <button
                  type="button"
                  className={`${BTN_GHOST} shrink-0`}
                  disabled={selectingX || !selectedXAccount}
                  onClick={async () => {
                    setSelectingX(true);
                    try {
                      const { resp, data } = await apiPost("/api/accounts/x/select", {
                        account_id: selectedXAccount,
                      });
                      setBanner({
                        message: data?.message || apiError(resp, data, "Could not select X account."),
                        kind: data?.ok ? "ok" : "error",
                      });
                      await loadIntegrations();
                    } catch {
                      setBanner({ message: "Could not select X account.", kind: "error" });
                    } finally {
                      setSelectingX(false);
                    }
                  }}
                >
                  {selectingX ? "Saving…" : "Use Selected Account"}
                </button>
              </div>
            )}
          </section>

          <section className={`${PANEL_CLS} !p-4 flex flex-wrap items-center justify-between gap-3`}>
            <div>
              <h2 className={`${SECTION_TITLE_CLS} m-0`}>Instagram Public Media URL</h2>
              <p className={`${HINT_CLS} m-0 mt-0.5`}>
                Active source: <strong>{mediaSource?.source || "none"}</strong>
                {mediaSource?.base_url ? ` (${mediaSource.base_url})` : ""}
              </p>
            </div>
            <button
              type="button"
              className={BTN_GHOST}
              disabled={testingMediaLink}
              onClick={async () => {
                setTestingMediaLink(true);
                try {
                  const res = await apiPost("/api/media/test-public-link", {});
                  if (res.ok) {
                    setBanner({
                      message: `Public media link OK (${res.data.source}: HTTP ${res.data.preflight?.status_code || 200}).`,
                      kind: "ok",
                    });
                  } else {
                    setBanner({
                      message: apiError(res.resp, res.data, "Public media link test failed."),
                      kind: "error",
                    });
                  }
                } catch {
                  setBanner({ message: "Could not test public media link.", kind: "error" });
                } finally {
                  setTestingMediaLink(false);
                }
              }}
            >
              {testingMediaLink ? "Testing..." : "Test public link"}
            </button>
          </section>

          {apps.map((a) => (
            <IntegrationAppCard
              key={a.key}
              app={a}
              onSaved={(msg) => {
                setBanner({ message: msg, kind: "ok" });
                loadIntegrations();
              }}
              onRemoved={(msg) => {
                setBanner({ message: msg, kind: "ok" });
                loadIntegrations();
              }}
              onError={(msg) => setBanner({ message: msg, kind: "error" })}
            />
          ))}
        </div>
      )}
    </>
  );
}
