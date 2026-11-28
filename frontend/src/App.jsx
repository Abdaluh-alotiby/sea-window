import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, MotionConfig, motion } from "framer-motion";
import { STRINGS, fieldName, fmt, place, reasonText } from "./i18n.js";
import { TourOverlay } from "./Tour.jsx";
import Recovery from "./Recovery.jsx";
import AdditionalTrip from "./AdditionalTrip.jsx";
import { TimeField, isTime, normTime } from "./TimeField.jsx";
import AiDraft from "./AiDraft.jsx";

const uid = () =>
  globalThis.crypto?.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;

async function api(path, method = "GET", body) {
  try {
    const res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  } catch {
    return { ok: false, status: 0, data: { error: { code: "network", params: {} } } };
  }
}

const readStore = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
const writeStore = (k, v) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } };
const useNarrow = () => {
  const q = "(max-width: 899px)";
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(q).matches ?? false);
  useEffect(() => {
    const m = window.matchMedia?.(q);
    if (!m) return undefined;
    const on = () => setNarrow(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return narrow;
};

// ---------------------------------------------------------------- drawn assets

export function Logo({ size = 34 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" className="logo">
      <rect x="2" y="2" width="28" height="28" rx="7" fill="#FFFFFF" />
      <rect x="5.5" y="5.5" width="21" height="21" rx="4" fill="none" stroke="#002F6C" strokeWidth="2.2" />
      <path d="M5.5 16.5h21" stroke="#C8102E" strokeWidth="2.4" />
      <path d="M9 21.5c2-1.6 3.5-1.6 5.5 0s3.5 1.6 5.5 0 3-1.4 3.5-1" fill="none" stroke="#002F6C"
        strokeWidth="2.2" strokeLinecap="round" />
    </svg>
  );
}

const ICONS = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  alert: "M12 4l9 16H3zM12 10v4.5M12 17.5v.5",
  block: "M12 3a9 9 0 100 18 9 9 0 000-18zM5.6 5.6l12.8 12.8",
  arrow: "M5 12h13M13 6l6 6-6 6",
  back: "M19 12H6M11 6l-6 6 6 6",
  clock: "M12 3a9 9 0 100 18 9 9 0 000-18zM12 7v5l3.5 2",
  lock: "M7 11V8a5 5 0 0110 0v3M5 11h14v10H5z",
  draft: "M5 19h4l10-10-4-4L5 15zM13.5 6.5l4 4",
  help: "M12 3a9 9 0 100 18 9 9 0 000-18zM9.5 9.5a2.5 2.5 0 114 2c-.9.6-1.5 1.1-1.5 2.3M12 17v.5",
  users: "M9 11a3.5 3.5 0 100-7 3.5 3.5 0 000 7zM2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5M16 4.3a3.5 3.5 0 010 6.4M18 14.8c2 .7 3.2 2.4 3.6 5.2",
  plus: "M12 5v14M5 12h14",
  wave: "M3 15c2.5-2 4.5-2 7 0s4.5 2 7 0 3.5-1.6 4-1.2",
  flask: "M9 3h6M10 3v6L4.5 19a1.5 1.5 0 001.3 2h12.4a1.5 1.5 0 001.3-2L14 9V3",
  play: "M8 5v14l11-7z",
  x: "M6 6l12 12M18 6L6 18",
  chevron: "M9 6l6 6-6 6",
};

function Icon({ name, size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" className={`icon icon-${name}`}
      fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={ICONS[name]} />
    </svg>
  );
}

const STATUS_STYLE = {
  reserved: ["green", "check"], waiting: ["yellow", "alert"], awaiting_selection: ["navy", "arrow"],
  draft: ["outline", "draft"], needs_clarification: ["outline", "help"], cancelled: ["grey", "block"],
};
const TRIP_STATUS = { open: ["green", "check"], closed: ["grey", "lock"], blocked: ["red", "block"], cancelled: ["grey", "block"] };
const FILTERS = ["needs", "reserved", "drafts", "cancelled", "all"];
const IN_FILTER = {
  needs: (r) => r.allocation === "waiting" || r.allocation === "awaiting_selection",
  reserved: (r) => r.allocation === "reserved",
  drafts: (r) => r.allocation === "draft" || r.allocation === "needs_clarification",
  cancelled: (r) => r.allocation === "cancelled",
  all: () => true,
};
const GROUP_ORDER = { waiting: 0, awaiting_selection: 0, needs_clarification: 1, draft: 1, reserved: 2, cancelled: 3 };
// Same order as the server's waiting-list policy: explicit priority, then confirmation time, then ID.
const policyKey = (r) => [r.priority === "high" ? 0 : 1, r.confirmed_at || "", r.id];
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const cmpPolicy = (a, b) => {
  const x = policyKey(a), y = policyKey(b);
  return cmp(x[0], y[0]) || cmp(x[1], y[1]) || cmp(x[2], y[2]);
};

function Chip({ kind, icon, children }) {
  return (
    <span className={`chip chip-${kind}`}>
      {icon && <Icon name={icon} size={15} />}
      {children}
    </span>
  );
}

function SeatMap({ trip, highlight }) {
  const cells = [];
  trip.reservations.forEach((r, gi) => {
    for (let i = 0; i < r.passengers; i++)
      cells.push({ kind: "taken", group: r.request_id, first: i === 0 && r.passengers >= 2, alt: gi % 2 === 1 });
  });
  const extra = highlight && !trip.reservations.some((r) => r.request_id === highlight.request_id)
    ? highlight.passengers : 0;
  const taken = cells.length;
  for (let i = taken; i < trip.seats; i++) cells.push({ kind: i - taken < extra ? "offer" : "free" });
  return (
    <div className="seatmap" aria-hidden="true" style={{ "--cols": trip.seats, "--cols-sm": Math.min(trip.seats, 8) }}>
      {cells.map((c, i) => (
        <span key={i} className={`seat seat-${c.kind}${c.alt ? " seat-alt" : ""}`}>{c.first ? <em>{c.group}</em> : null}</span>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- app

export default function App() {
  const [lang, setLang] = useState(() => {
    const fromUrl = new URL(window.location.href).searchParams.get("lang");
    return (fromUrl || readStore("sw-lang")) === "ar" ? "ar" : "en";
  });
  // Glass language switch: text blurs out, a frosted band sweeps across, text returns in the other language.
  const [glass, setGlass] = useState(null);   // { to, key }
  const switchLang = (to) => {
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduce) { setLang(to); return; }
    const root = document.documentElement;
    setGlass({ to, key: Date.now() });
    root.classList.add("lang-out");
    setTimeout(() => {
      setLang(to);
      root.classList.remove("lang-out");
      root.classList.add("lang-in");
      setTimeout(() => { root.classList.remove("lang-in"); setGlass(null); }, 620);
    }, 230);
  };
  const t = STRINGS[lang];
  const [view, setView] = useState(null);
  const [busy, setBusy] = useState(null);
  const [flash, setFlash] = useState(null);
  const [lastReserve, setLastReserve] = useState(null);
  const [filter, setFilter] = useState(() => (FILTERS.includes(readStore("sw-filter")) ? readStore("sw-filter") : "needs"));
  const [selectedId, setSelectedId] = useState(null);
  const [sortMode, setSortMode] = useState("policy");
  const [tab, setTab] = useState(() => { const v = new URL(window.location.href).searchParams.get("view"); return v === "f2" || v === "f3" ? v : "f1"; });
  useEffect(() => { const u = new URL(window.location.href); if (tab !== "f1") u.searchParams.set("view", tab); else u.searchParams.delete("view"); window.history.replaceState(null, "", u); }, [tab]);            // display-only ordering of the queue
  const [focusView, setFocusView] = useState(false);          // narrow screens: detail as a focused view
  const [formState, setFormState] = useState(null);           // { editing } while the request dialog is open
  // Guided tour: { sid, returnSid, step (progress), view (step shown), active, intro?, done? }
  const [tour, setTour] = useState(() => { try { return JSON.parse(readStore("sw-tour") || "null"); } catch { return null; } });
  const narrow = useNarrow();
  const triggerRef = useRef(null);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
    document.title = `${t.appName} · ${t.feature}`;
    writeStore("sw-lang", lang);
  }, [lang, t]);
  useEffect(() => writeStore("sw-filter", filter), [filter]);

  const openSession = useCallback(async (forceNew = false, sidOverride = null, scenario = null) => {
    const url = new URL(window.location.href);
    let sid = forceNew ? null : sidOverride || url.searchParams.get("session") || readStore("sw-session");
    let res = sid ? await api(`/api/sessions/${encodeURIComponent(sid)}`) : null;
    if (!res || !res.ok) res = await api("/api/sessions", "POST", scenario ? { scenario } : undefined);
    if (!res.ok) { setFlash({ kind: "error", error: res.data.error }); return null; }
    sid = res.data.session_id;
    writeStore("sw-session", sid);
    url.searchParams.set("session", sid);
    window.history.replaceState(null, "", url);
    setView(res.data);
    setLastReserve(null);
    setFocusView(false);
    const fromUrl = forceNew || sidOverride ? null : url.searchParams.get("request");
    const saved = fromUrl || readStore(`sw-sel-${sid}`);
    const keep = saved && res.data.requests.some((r) => r.id === saved) ? saved : null;
    setSelectedId(keep);
    if (keep) url.searchParams.set("request", keep); else url.searchParams.delete("request");
    window.history.replaceState(null, "", url);
    if (forceNew) setFlash(null);
    return res.data;
  }, []);

  useEffect(() => { openSession(false); }, [openSession]);
  useEffect(() => { writeStore("sw-tour", JSON.stringify(tour)); }, [tour]);
  useEffect(() => { if (view && selectedId) writeStore(`sw-sel-${view.session_id}`, selectedId); }, [view, selectedId]);

  const mutate = useCallback(async (path, action, payload, opts = {}) => {
    if (!view || busy) return null;
    setBusy(opts.busyKey ?? action);
    const body = { expected_revision: opts.revision ?? view.revision, idempotency_key: opts.key ?? uid(), ...payload };
    const res = await api(`/api/sessions/${view.session_id}${path}`, opts.method ?? "POST", body);
    setBusy(null);
    if (res.data.view) setView(res.data.view);
    if (res.ok) {
      const replayed = action === "reserve" && res.data.replayed;
      setFlash({ kind: "ok", action: replayed ? "reserve_replay" : action, result: res.data.result });
    } else if (!opts.quietErrors) {
      setFlash({ kind: res.status === 409 ? "warn" : "error", error: res.data.error });
    }
    return { ...res, body };
  }, [view, busy]);

  const reserve = async (request_id, trip_id) => {
    const res = await mutate("/reservations", "reserve", { request_id, trip_id }, { busyKey: `reserve:${request_id}:${trip_id}` });
    if (res?.ok) setLastReserve({ request_id, trip_id, body: res.body });
  };
  const repeatReserve = async () => {
    const { body, request_id, trip_id } = lastReserve;
    await mutate("/reservations", "reserve", { request_id, trip_id },
      { key: body.idempotency_key, revision: body.expected_revision, busyKey: "repeat" });
  };

  const select = (id, fromEl) => {
    setSelectedId(id);
    const u = new URL(window.location.href);   // the selection is part of the link, so reload/share keeps it
    u.searchParams.set("request", id);
    window.history.replaceState(null, "", u);
    if (narrow) { triggerRef.current = fromEl || null; setFocusView(true); }
  };
  const closeFocusView = () => {
    setFocusView(false);
    setTimeout(() => {
      // The row may have left the current filter (e.g. it was just booked): fall back to the queue heading.
      const el = [triggerRef.current, document.getElementById(`row-${selectedId}`), document.getElementById("queue-h")]
        .find((x) => x && x.isConnected);
      el?.focus();
    }, 0);
  };
  const openForm = (editing = null, prefill = null) => {
    triggerRef.current = document.activeElement;
    setFormState({ editing, prefill, key: Date.now() });
  };
  const closeForm = () => {
    setFormState(null);
    const el = triggerRef.current;
    setTimeout(() => el?.focus?.(), 0);
  };
  // ---------------------------------------------------------------- guided tour
  const inTourSession = !!(tour?.sid && view && view.session_id === tour.sid);
  const tourStart = () => {
    if (busy) return;
    const returnSid = inTourSession ? tour.returnSid : view.session_id;
    const kind = tab === "f2" ? "f2" : "f1";       // tour of the view the user is on
    setTour({ intro: true, active: true, returnSid, step: 0, view: 0, kind });
  };
  const tourBegin = async () => {
    const returnSid = tour?.returnSid ?? view.session_id;
    const kind = tour?.kind === "f2" ? "f2" : "f1";
    const v = await openSession(true, null, kind === "f2" ? "f2-recovery" : null);   // separate, freshly seeded; nothing reset
    if (!v) return;
    setFilter("needs");
    setSortMode("policy");
    setTab(kind);
    setTour({ sid: v.session_id, returnSid, step: 1, view: 1, active: true, kind });
  };
  const tourReturn = async () => {
    const back = tour?.returnSid;
    setTour(null);
    if (back) await openSession(false, back);
  };
  const tourGo = (n) => setTour((x) => (x ? { ...x, step: Math.max(x.step, n), view: n } : x));

  // Tour progress follows real backend state; the tour itself never mutates anything.
  const tourStepState = (v) => {
    if (!v) return null;
    const r = Object.fromEntries(v.requests.map((x) => [x.id, x.allocation]));
    const t1 = v.trips.find((x) => x.id === "T-1");
    if (!t1 || t1.booking_status !== "open" || r["R-102"] !== "reserved") return "other";
    if (r["R-101"] === "reserved" && r["R-103"] === "waiting") return "before";
    if (r["R-101"] === "cancelled" && r["R-103"] === "awaiting_selection") return "released";
    if (r["R-101"] === "cancelled" && r["R-103"] === "reserved") return "booked";
    return "other";
  };
  const tourStepStateF2 = (v) => {
    if (!v) return null;
    const active = (v.disruptions || []).filter((x) => !x.removed_at);
    const p = (v.proposals || [])[0];
    if (!active.length && !p) return "start";
    if (!p && v.affected?.length === 1 && v.affected[0].request_id === "R-101" && !v.affected[0].locked) return "disrupted";
    if (p && p.status === "pending" && !p.outdated && p.changes[0]?.request_id === "R-101") return "pending";
    if (p && p.status === "approved") return "approved";
    return "other";
  };
  const isF2Tour = tour?.kind === "f2";
  const scen = inTourSession ? (isF2Tour ? tourStepStateF2(view) : tourStepState(view)) : null;
  const allowed = isF2Tour
    ? { 1: ["start", "disrupted"], 2: ["disrupted"], 3: ["disrupted", "pending"], 4: ["pending"], 5: ["pending", "approved"], 6: ["approved"] }
    : { 1: ["before"], 2: ["before"], 3: ["before", "released"], 4: ["released"], 5: ["released", "booked"], 6: ["booked"] };
  const tourChanged = !!(inTourSession && tour.active && !tour.intro && tour.step >= 1 && !allowed[tour.step].includes(scen));
  const tourFailure = inTourSession && tour.active && (isF2Tour ? [1, 3, 5] : [3, 5]).includes(tour.step) && flash && flash.kind !== "ok"
    ? reasonText(lang, flash.error) : null;
  useEffect(() => {
    if (!inTourSession || !tour.active || tour.intro) return;
    if (isF2Tour) {
      if (tour.step === 1 && scen === "disrupted") tourGo(2);
      if (tour.step === 3 && scen === "pending") tourGo(4);
      if (tour.step === 5 && scen === "approved") tourGo(6);
      return;
    }
    if (tour.step === 1 && selectedId === "R-103") tourGo(2);
    if (tour.step === 3 && scen === "released") { setFilter("needs"); tourGo(4); }
    if (tour.step === 5 && scen === "booked") tourGo(6);
  }, [inTourSession, tour, selectedId, scen]); // eslint-disable-line react-hooks/exhaustive-deps
  // Entering a step: arrange the view (no data changes) and scroll only when needed.
  useEffect(() => {
    if (!inTourSession || !tour.active || tour.intro || tourChanged) return undefined;
    const v = tour.view;
    if (isF2Tour) { setTab("f2"); return undefined; }
    if (v !== 0) setTab("f1");
    if ((v === 1 || v === 3 || v === 4) && narrow && focusView) setFocusView(false);
    if (v === 1 || v === 4) setFilter("needs");
    if (v === 3) { const d = document.querySelector('[data-trip="T-1"] details'); if (d) d.open = true; }
    return undefined;   // the overlay scrolls the target into view itself, only when needed
  }, [inTourSession, tour?.view, tour?.active, tourChanged]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!tour?.active) return undefined;
    const onKey = (e) => {
      if (e.key !== "Escape" || document.querySelector("dialog[open]")) return;
      e.preventDefault();
      setTour((x) => (x?.intro ? null : x ? { ...x, active: false } : x));
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [tour?.active]);

  const tripsById = useMemo(() => Object.fromEntries((view?.trips || []).map((x) => [x.id, x])), [view]);
  const reqById = useMemo(() => Object.fromEntries((view?.requests || []).map((x) => [x.id, x])), [view]);

  if (!view) {
    return <div className="boot" role="status"><Logo size={48} /><p>{flash ? reasonText(lang, flash.error) : t.loading}</p></div>;
  }

  const selected = selectedId ? reqById[selectedId] : null;
  const counts = Object.fromEntries(FILTERS.map((f) => [f, view.requests.filter(IN_FILTER[f]).length]));
  const unassigned = view.requests.filter(IN_FILTER.needs);
  const reservedReqs = view.requests.filter(IN_FILTER.reserved);
  const sum = (rs) => rs.reduce((n, r) => n + (r.passengers || 0), 0);
  const bookableOffers = view.offers.filter((o) => o.suggested.length);
  const flashText = flash && (flash.kind === "ok" ? t.done[flash.action]?.(flash.result) : reasonText(lang, flash.error));
  const name = (r) => r?.label || t.unnamed;

  return (
    <MotionConfig reducedMotion="user" transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}>
    <div className={`app${focusView && narrow ? " has-focus-view" : ""}${tour?.active && (tour.intro || inTourSession) ? " touring" : ""}`}>
      <a className="skip" href="#queue-h">{t.queue}</a>
      <header className="band">
        <div className="band-inner">
          <h1 className="brand">
            <Logo />
            <span><span className="brand-name">{t.appName}</span><span className="brand-sub">{t.feature}</span></span>
          </h1>
          <div className="band-tools">
            <ClockControl view={view} t={t} lang={lang} busy={busy} onSet={(clock) => mutate("/clock", "set_clock", { clock })} />
            <button className="btn btn-ghost" onClick={tourStart} disabled={!!busy}>
              <Icon name="play" size={16} />{t.tour.open}</button>
            <button className="btn btn-ghost" onClick={() => switchLang(lang === "en" ? "ar" : "en")} lang={lang === "en" ? "ar" : "en"}>{t.lang}</button>
            <button className="btn btn-ghost" onClick={() => openSession(true)} disabled={!!busy}>{t.newSession}</button>
          </div>
        </div>
      </header>
      <p className="synthetic"><Icon name="alert" size={16} /><span>{t.synthetic}</span></p>

      <div className="summary" aria-label={t.queue}>
        <span>{t.summary.unassigned(unassigned.length, sum(unassigned))}</span>
        <span>{t.summary.reserved(reservedReqs.length, sum(reservedReqs))}</span>
        <span>{t.summary.drafts(counts.drafts)}</span>
      </div>

      {inTourSession && (
        <div className="tour-banner" role="region" aria-label={t.tour.bannerLabel}>
          <span><Icon name="play" size={15} /><strong>{t.tour.bannerTitle}</strong> {t.tour.bannerBody}</span>
          <span className="tour-banner-actions">
            {!tour.active && !tour.done && <button className="btn btn-quiet btn-sm" onClick={() => setTour({ ...tour, active: true })}>{t.tour.resume}</button>}
            <button className="btn btn-primary btn-sm" onClick={tourReturn}>{t.tour.returnMine}</button>
          </span>
        </div>
      )}

      {glass && <div key={glass.key} className={`lang-glass lang-glass-${glass.to}`} aria-hidden="true" />}
      <nav className="tabs" aria-label={t.f2.title}>
        <button className="tab" aria-pressed={tab === "f1"} onClick={() => setTab("f1")}>{t.f2.tab1}</button>
        <button className="tab" aria-pressed={tab === "f2"} onClick={() => setTab("f2")}>{t.f2.tab2}
          {view.affected?.length > 0 && <span className="count">{view.affected.length}</span>}</button>
        <button className="tab" aria-pressed={tab === "f3"} onClick={() => setTab("f3")}>{t.f3.tab3}</button>
      </nav>
      {tab === "f3" && (
        <main className="f2-wrap">
          <AdditionalTrip view={view} t={t} lang={lang} busy={busy} mutate={mutate}
            onNewScenario={() => openSession(true, null, "f3-additional")}
            onOpenBookings={(rid) => { setTab("f1"); setFilter("needs"); setSelectedId(rid); }}
            onCompare={(destination, depart) => api(`/api/sessions/${view.session_id}/trip-compare`, "POST", { destination, depart })} />
        </main>
      )}
      {tab === "f2" && (
        <main className="f2-wrap">
          <Recovery view={view} t={t} lang={lang} busy={busy} mutate={mutate}
            onNewScenario={() => openSession(true, null, "f2-recovery")} />
        </main>
      )}
      {tab === "f1" && <>
      <main className="workspace">
        <section className="queue" aria-labelledby="queue-h">
          <div className="section-head">
            <h2 id="queue-h" tabIndex={-1}>{t.queue}</h2>
            <button className="btn btn-primary" onClick={() => openForm(null)}><Icon name="plus" />{t.newRequest}</button>
          </div>
          {view.ai_enabled && <AiDraft view={view} t={t} lang={lang} api={api} onOpenDraft={(d) => openForm(null, d)} />}
          <div className="filters" role="group" aria-label={t.queue}>
            {FILTERS.map((f) => (
              <button key={f} className="filter" aria-pressed={filter === f} onClick={() => setFilter(f)}>
                {t.filters[f]} <span className="count">{counts[f]}</span>
              </button>
            ))}
          </div>
          {bookableOffers.map((o) => {
            const s = o.suggested[0];
            const r = reqById[s.request_id];
            return (
              <motion.p className="released" key={o.trip_id} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }}>
                <Icon name="users" size={16} />
                <span>{t.released(o.trip_id, o.free, name(r), s.request_id)}</span>
                <button className="btn btn-quiet btn-sm" onClick={(e) => {
                  setFilter("needs"); select(s.request_id, e.currentTarget);
                  if (inTourSession && tour.active && tour.step === 4 && s.request_id === "R-103") tourGo(5);
                }}>{t.review}</button>
              </motion.p>
            );
          })}
          {filter === "needs" && (
            <label className="sort">{t.sortLabel}
              <select value={sortMode} onChange={(e) => setSortMode(e.target.value)}>
                <option value="policy">{t.sortPolicy}</option>
                <option value="deadline">{t.sortDeadline}</option>
              </select>
            </label>
          )}
          <p className="fine">{filter === "needs" && sortMode === "deadline" ? t.sortDeadlineNote : t.orderNote[filter]}</p>
          <RequestQueue view={view} t={t} lang={lang} filter={filter} sortMode={sortMode} selectedId={selectedId} tripsById={tripsById}
            onSelect={select} name={name} />
        </section>

        <section className={`detail${focusView && narrow ? " detail-focus" : ""}`} aria-labelledby="detail-h"
          role={focusView && narrow ? "dialog" : undefined} aria-modal={focusView && narrow ? "true" : undefined}
          onKeyDown={(e) => { if (e.key === "Escape" && focusView && narrow) closeFocusView(); }}>
          {narrow && focusView && (
            <button className="btn btn-quiet back" onClick={closeFocusView}><Icon name="back" />{t.back}</button>
          )}
          <h2 id="detail-h" className={selected ? "sr-only" : ""}>{t.details}</h2>
          {selected ? (
            <motion.div key={selected.id} initial={{ opacity: 0, x: lang === "ar" ? -10 : 10 }} animate={{ opacity: 1, x: 0 }}>
            <RequestDetail r={selected} t={t} lang={lang} busy={busy} view={view} tripsById={tripsById}
              name={name} lastReserve={lastReserve} autoFocus={narrow && focusView}
              onReserve={reserve} onRepeat={repeatReserve} onEdit={() => openForm(selected)}
              onRelease={(rid) => mutate(`/requests/${rid}/release`, "release_reservation", {}, { busyKey: `release:${rid}` })}
              onCancel={(rid) => mutate(`/requests/${rid}/cancel`, "cancel_demand", {}, { busyKey: `cancel:${rid}` })} />
            </motion.div>
          ) : (
            <div className="empty"><Icon name="arrow" /><p>{t.selectPrompt}</p></div>
          )}
        </section>
      </main>

      <Departures view={view} t={t} lang={lang} busy={busy} reqById={reqById} selected={selected} name={name}
        onSaveBoat={(b) => mutate("/boats", "save_boat", b, { busyKey: "boat" })}
        onAdd={(f) => mutate("/trips", "add_trip", f, { busyKey: "add-trip" })}
        onRelease={(rid) => mutate(`/requests/${rid}/release`, "release_reservation", {}, { busyKey: `release:${rid}` })}
        onCancel={(rid) => mutate(`/requests/${rid}/cancel`, "cancel_demand", {}, { busyKey: `cancel:${rid}` })} />

      </>}
      <footer className="foot">
        <details className="diagnostics">
          <summary>{t.diagnostics}</summary>
          <dl>
            <dt>{t.session}</dt><dd><code>{view.session_id}</code></dd>
            <dt>{t.revision}</dt><dd><code>{view.revision}</code></dd>
            <dt>{t.version}</dt><dd><code>{view.version}</code></dd>
          </dl>
          <h3>{t.activity}</h3>
          <ol className="audit">{view.audit.map((a, i) => (
            <li key={i}><code>r{a.revision ?? 1}</code> {t.actions[a.action.split(":")[0]] ?? a.action}
              {a.result?.request_id ? <> · <bdi>{a.result.request_id}</bdi></> : null}
              {a.result?.reservation ? <> · <bdi>{a.result.reservation.request_id} → {a.result.reservation.trip_id}</bdi></> : null}
              {a.result?.trip_id && !a.result?.reservation ? <> · <bdi>{a.result.trip_id}</bdi></> : null}</li>
          ))}</ol>
        </details>
      </footer>

      <div className="toast-region" aria-live="polite">
        <AnimatePresence>
        {flash && (
          <motion.div key={flashText} className={`toast flash-${flash.kind}`} role={flash.kind === "error" ? "alert" : "status"}
            initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 8 }}>
            <Icon name={flash.kind === "ok" ? "check" : flash.kind === "warn" ? "alert" : "block"} />
            <span>{flashText}</span>
            <button className="toast-x" onClick={() => setFlash(null)} aria-label={t.closeMsg}><Icon name="x" size={16} /></button>
          </motion.div>
        )}
        </AnimatePresence>
      </div>

      {formState && (
        <RequestDialog key={formState.editing?.id ?? `new-${formState.key}`} t={t} lang={lang} busy={busy} date={view.date} prefill={formState.prefill}
          editing={formState.editing} onClose={closeForm}
          onSubmit={async (request, confirm, ack) => {
            const editing = formState.editing;
            const res = editing
              ? await mutate(`/requests/${editing.id}`, "edit_request", { request, confirm, acknowledge_warnings: ack },
                { method: "PUT", busyKey: confirm ? "form-confirm" : "form-draft", quietErrors: true })
              : await mutate("/requests", "create_request", { request, confirm, acknowledge_warnings: ack },
                { busyKey: confirm ? "form-confirm" : "form-draft", quietErrors: true });
            if (res?.ok) {
              const rid = res.data.result.request_id;
              setFilter(confirm ? "needs" : "drafts");
              setSelectedId(rid);
              triggerRef.current = null;
              setFormState(null);
              setTimeout(() => document.getElementById(`row-${rid}`)?.focus(), 0);
            }
            return res;
          }} />
      )}
      {tour?.active && (tour.intro || inTourSession) && !formState && (
        <TourOverlay t={t} tour={tour} narrow={narrow} failure={tourFailure} changed={tourChanged}
          onNext={() => {
            if (isF2Tour) { tourGo(tour.view + 1); return; }
            if (tour.view === 2) tourGo(3);
            else if (tour.view === 4) { select("R-103", document.getElementById("row-R-103")); tourGo(5); }
          }}
          onBack={() => setTour({ ...tour, view: Math.max(1, tour.view - 1) })}
          onCurrent={() => setTour({ ...tour, view: tour.step })}
          onExit={() => setTour({ ...tour, active: false })}
          onRestart={tourBegin} onReturn={tourReturn}
          onContinue={() => setTour({ ...tour, active: false, done: true })}
          onBegin={tourBegin} onCancelIntro={() => setTour(null)} />
      )}
    </div>
    </MotionConfig>
  );
}

// ---------------------------------------------------------------- queue

function RequestQueue({ view, t, lang, filter, sortMode, selectedId, tripsById, onSelect, name }) {
  const rows = view.requests.filter(IN_FILTER[filter]);
  rows.sort((a, b) => {
    if (filter === "all") return GROUP_ORDER[a.allocation] - GROUP_ORDER[b.allocation] || cmpPolicy(a, b);
    if (filter === "needs" && sortMode === "deadline") return (a.deadline ?? 1e9) - (b.deadline ?? 1e9) || cmpPolicy(a, b);
    if (filter === "needs") return cmpPolicy(a, b);
    if (filter === "reserved") {
      const ba = tripsById[a.reservation?.trip_id]?.board ?? 0, bb = tripsById[b.reservation?.trip_id]?.board ?? 0;
      return ba - bb || cmp(a.id, b.id);
    }
    return cmp(a.id, b.id);
  });
  if (!rows.length) return <p className="empty-row">{t.emptyFilter[filter]}</p>;
  return (
    <ul className="rows">
      {rows.map((r) => {
        const [kind, icon] = STATUS_STYLE[r.allocation];
        return (
          <motion.li key={r.id} layout="position" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }}>
            <button id={`row-${r.id}`} className={`row${r.id === selectedId ? " row-selected" : ""}`}
              aria-current={r.id === selectedId ? "true" : undefined} onClick={(e) => onSelect(r.id, e.currentTarget)}
              aria-label={`${name(r)}, ${t.status[r.allocation]}, ${place(lang, r.destination)}, ${t.pax(r.passengers)}, ${t.priorityIs(r.priority)}, ${r.id}`}>
              <span className="row-main">
                <bdi className="row-name">{name(r)}</bdi>
                <span className={`prio prio-${r.priority}`}>{t.priorityIs(r.priority)}</span>
              </span>
              <span className="row-meta">
                {place(lang, r.destination)} · {t.pax(r.passengers)} · {r.deadline != null ? t.arriveBy(r.deadline) : t.noDeadline}
              </span>
              <span className="row-foot">
                <Chip kind={kind} icon={icon}>{t.status[r.allocation]}</Chip>
                <code className="row-id">{r.id}</code>
              </span>
              <Icon name="chevron" size={18} />
            </button>
          </motion.li>
        );
      })}
    </ul>
  );
}

// ---------------------------------------------------------------- detail

function RequestDetail({ r, t, lang, busy, view, tripsById, name, lastReserve, autoFocus, onReserve, onRepeat, onEdit, onRelease, onCancel }) {
  const headRef = useRef(null);
  useEffect(() => { if (autoFocus) headRef.current?.focus(); }, [autoFocus]);
  const [kind, icon] = STATUS_STYLE[r.allocation];
  const res = r.reservation;
  const trip = res ? tripsById[res.trip_id] : null;
  const options = view.trips.filter((x) => x.destination && x.destination === r.destination).sort((a, b) => a.board - b.board);
  const reasonsFor = (tid) => r.trip_reasons.find((x) => x.trip_id === tid)?.reasons || [];
  const unassigned = r.allocation === "waiting" || r.allocation === "awaiting_selection";
  const lockId = `dlock-${r.id}`;

  return (
    <article className="req-detail">
      <header className="detail-head">
        <h3 ref={headRef} tabIndex={-1}><bdi>{name(r)}</bdi></h3>
        <div className="detail-chips">
          <Chip kind={kind} icon={icon}>{t.status[r.allocation]}</Chip>
          <code className="row-id">{r.id}</code>
        </div>
      </header>
      <dl className="facts">
        <div><dt>{t.fields.destination}</dt><dd>{place(lang, r.destination)}</dd></div>
        <div><dt>{t.fields.passengers}</dt><dd>{r.passengers ?? "—"}</dd></div>
        <div><dt>{t.fields.ready}</dt><dd dir="ltr">{fmt(r.ready)}</dd></div>
        <div><dt>{t.fields.deadline}</dt><dd dir="ltr">{fmt(r.deadline)}</dd></div>
        <div><dt>{t.fields.priority}</dt><dd>{r.priority === "high" ? t.high : t.normal}</dd></div>
      </dl>
      {r.warnings.length > 0 && unassigned && (
        <p className="warn-line"><Icon name="alert" size={15} /><span>{r.warnings.map((w) => reasonText(lang, w)).join("; ")}</span></p>
      )}

      {unassigned && (
        <section className="options" aria-labelledby={`opt-h-${r.id}`}>
          <h4 id={`opt-h-${r.id}`}>{t.optionsTitle(place(lang, r.destination))}</h4>
          <p className={`verdict ${r.eligible_trips.length ? "verdict-ok" : "verdict-no"}`}>
            <Icon name={r.eligible_trips.length ? "check" : "alert"} />
            <span>{r.eligible_trips.length ? t.canTake(r.eligible_trips.length) : t.noneFits}</span>
          </p>
          <p className="fine">{t.optionsOrder}</p>
          {options.length === 0 && r.trip_reasons.map((tr, i) => (
            <p className="why-line" key={i}><Icon name="block" size={15} /><span>{tr.reasons.map((x) => reasonText(lang, x)).join("; ")}</span></p>
          ))}
          <ul className="option-list">
            {options.map((o) => {
              const eligible = r.eligible_trips.includes(o.id);
              const [tk, ti] = TRIP_STATUS[o.booking_status];
              const key = `reserve:${r.id}:${o.id}`;
              return (
                <li key={o.id} className={`option${eligible ? " option-ok" : ""}`} data-option={o.id}>
                  <div className="option-head">
                    <strong><bdi className="tid">{o.id}</bdi> {t.boat} <bdi>{o.boat}</bdi></strong>
                    <Chip kind={tk} icon={ti}>{t.bookingStatus[o.booking_status]}</Chip>
                  </div>
                  <p className="option-times">{t.boardsArrives(o.board, o.arrive)}</p>
                  {o.booking_status !== "blocked" && (
                    <p className="option-seats">
                      <span>{t.freeOf(o.free, o.seats)}</span>
                      {eligible && <strong>{t.freeAfter(o.free - (r.passengers || 0))}</strong>}
                    </p>
                  )}
                  {eligible ? (
                    <>
                      <SeatMap trip={o} highlight={{ request_id: r.id, passengers: r.passengers }} />
                      <button className="btn btn-primary" disabled={!!busy} aria-busy={busy === key}
                        onClick={() => onReserve(r.id, o.id)}>{busy === key ? t.confirming : t.confirmOn(r.id, o.id)}</button>
                      <p className="fine">{t.offerNote}</p>
                    </>
                  ) : (
                    <div className="why">
                      <p className="why-label">{t.whyNot}</p>
                      <ul>{reasonsFor(o.id).map((x, i) => (
                        <li key={i}><Icon name="block" size={14} /><span>{reasonText(lang, x)}</span></li>
                      ))}</ul>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
          <div className="secondary-actions">
            <button className="btn btn-text-danger" disabled={!!busy} onClick={() => onCancel(r.id)}>{t.cancelDemand}</button>
            <span className="fine">{t.cancelHelp}</span>
          </div>
        </section>
      )}

      {r.allocation === "reserved" && trip && (
        <section className="booked">
          <p className="booked-line"><Icon name="check" /><span>{t.reservedOn(trip.id, trip.boat, trip.board, trip.arrive)}</span></p>
          <p className="option-seats"><span>{t.booked(trip.occupied, trip.seats)}</span><span>{t.free(trip.free)}</span></p>
          <SeatMap trip={trip} />
          {lastReserve?.request_id === r.id && (
            <button className="btn btn-quiet" disabled={!!busy} onClick={onRepeat}>{busy === "repeat" ? t.confirming : t.confirmAgain}</button>
          )}
          {trip.locked && <p className="locked" id={lockId}><Icon name="lock" size={15} /><span>{t.locked(trip.board, view.clock)}</span></p>}
          <div className="action-pair">
            <div>
              <button className="btn btn-quiet" disabled={!!busy || trip.locked} aria-describedby={trip.locked ? lockId : `rh-${r.id}`}
                onClick={() => onRelease(r.id)}>{busy === `release:${r.id}` ? "…" : t.release}</button>
              <p className="fine" id={`rh-${r.id}`}>{t.releaseHelp}</p>
            </div>
            <div>
              <button className="btn btn-text-danger" disabled={!!busy || trip.locked} aria-describedby={trip.locked ? lockId : `ch-${r.id}`}
                onClick={() => onCancel(r.id)}>{busy === `cancel:${r.id}` ? "…" : t.cancelDemand}</button>
              <p className="fine" id={`ch-${r.id}`}>{t.cancelHelp}</p>
            </div>
          </div>
        </section>
      )}

      {(r.allocation === "draft" || r.allocation === "needs_clarification") && (
        <section className="booked">
          {r.missing.length > 0 && (
            <p className="missing"><Icon name="help" size={15} /><span>{t.missing(r.missing.map((f) => fieldName(lang, f)).join(lang === "ar" ? "، " : ", "))}</span></p>
          )}
          <p className="fine">{t.draftNote2}</p>
          <div className="action-pair">
            <button className="btn btn-primary" disabled={!!busy} onClick={onEdit}>{t.completeDraft}</button>
            <button className="btn btn-text-danger" disabled={!!busy} onClick={() => onCancel(r.id)}>{t.cancelDemand}</button>
          </div>
        </section>
      )}

      {r.allocation === "cancelled" && <p className="muted">{t.cancelledNote}</p>}
    </article>
  );
}

// ---------------------------------------------------------------- departures (compact)

function BoatRow({ b, t, lang, busy, onSave }) {
  const [edit, setEdit] = useState(false);
  const [f, setF] = useState({ seats: String(b?.seats ?? 12), from: fmt(b?.available_from ?? 420), until: fmt(b?.available_until ?? 1080) });
  const ok = isTime(f.from) && isTime(f.until) && /^\d+$/.test(f.seats);
  const save = async () => {
    const r = await onSave({ boat_id: b ? b.id : null, seats: Number(f.seats), available_from: f.from, available_until: f.until });
    if (r?.ok) setEdit(false);
  };
  if (!edit) return b ? (
    <li><Icon name="wave" size={15} /><span>{t.boatRow(b.id, b.seats, b.available_from, b.available_until)}</span>
      <button className="btn btn-text btn-sm" onClick={() => setEdit(true)}>{t.editBoat}</button></li>
  ) : <li><button className="btn btn-quiet btn-sm" onClick={() => setEdit(true)}><Icon name="plus" size={15} />{t.addBoat}</button></li>;
  return (
    <li className="boat-edit">
      <strong>{b ? `${t.boat} ${b.id}` : t.addBoat}</strong>
      <label>{t.seatsLabel}<input value={f.seats} inputMode="numeric" maxLength={2} dir="ltr" onChange={(e) => setF({ ...f, seats: e.target.value.trim() })} /></label>
      <TimeField label={t.availFrom} value={f.from} t={t} lang={lang} onChange={(v) => setF((x) => ({ ...x, from: v }))} />
      <TimeField label={t.availUntil} value={f.until} t={t} lang={lang} onChange={(v) => setF((x) => ({ ...x, until: v }))} />
      <button className="btn btn-primary btn-sm" disabled={!!busy || !ok} onClick={save}>{t.saveBoat}</button>
      <button className="btn btn-text btn-sm" onClick={() => setEdit(false)}>{t.close}</button>
    </li>
  );
}

function Departures({ view, t, lang, busy, reqById, selected, name, onAdd, onRelease, onCancel, onSaveBoat }) {
  const operational = view.trips.filter((x) => !x.validation_example);
  const examples = view.trips.filter((x) => x.validation_example);
  const unassignedSel = selected && (selected.allocation === "waiting" || selected.allocation === "awaiting_selection");
  const relevant = new Set(unassignedSel
    ? view.trips.filter((x) => x.destination === selected.destination).map((x) => x.id)
    : selected?.reservation ? [selected.reservation.trip_id] : []);
  const flagText = unassignedSel ? t.optionFor(selected.id) : selected ? t.bookedFor(selected.id) : "";
  return (
    <section className="departures" aria-labelledby="dep-h">
      <div className="section-head">
        <h2 id="dep-h">{t.departures}</h2>
        <AddTripForm t={t} lang={lang} busy={busy} onAdd={onAdd} boats={Object.keys(view.boats)} />
      </div>
      {view.restrictions.map((r) => (
        <p className="restriction" key={r.id}><Icon name="alert" size={16} />
          <span><strong>{t.restrictionNow}:</strong> {t.restrictionRow(place(lang, r.target), r.start, r.end)}</span></p>
      ))}
      <ul className="trip-rows">
        {operational.map((trip) => (
          <TripRow key={trip.id} trip={trip} t={t} lang={lang} busy={busy} reqById={reqById} clock={view.clock} name={name}
            relevantFor={relevant.has(trip.id) ? flagText : null} onRelease={onRelease} onCancel={onCancel} />
        ))}
      </ul>
      {examples.length > 0 && (
        <details className="examples">
          <summary><Icon name="flask" />{t.examples(examples.length)}</summary>
          <p className="fine">{t.examplesNote}</p>
          <ul className="trip-rows">
            {examples.map((trip) => (
              <TripRow key={trip.id} trip={trip} t={t} lang={lang} busy={busy} reqById={reqById} clock={view.clock} name={name} />
            ))}
          </ul>
        </details>
      )}
      <details className="reference">
        <summary>{t.reference}</summary>
        <ul className="boat-list">{Object.values(view.boats).map((b) => (
          <BoatRow key={`${b.id}-${b.seats}-${b.available_from}-${b.available_until}`} b={b} t={t} lang={lang} busy={busy} onSave={onSaveBoat} />
        ))}
          <BoatRow key={`new-${Object.keys(view.boats).length}`} b={null} t={t} lang={lang} busy={busy} onSave={onSaveBoat} /></ul>
        <p className="fine">{t.boatNote}</p>
        <p>{t.rulesBody(view.rules.boarding, view.rules.unloading)}</p>
      </details>
    </section>
  );
}

function TripRow({ trip, t, lang, busy, reqById, clock, name, relevantFor, onRelease, onCancel }) {
  const [kind, icon] = TRIP_STATUS[trip.booking_status];
  const lockId = `lock-${trip.id}`;
  return (
    <li className={`trip-row trip-${trip.booking_status}${relevantFor ? " trip-relevant" : ""}`} data-trip={trip.id}>
      <details>
        <summary aria-label={`${trip.id} ${t.expand}`}>
          <span className="tr-id"><bdi className="tid">{trip.id}</bdi></span>
          <span className="tr-route">{t.boat} <bdi>{trip.boat}</bdi> <Icon name="arrow" size={14} /> {place(lang, trip.destination)}</span>
          <span className="tr-times">{t.boardsArrives(trip.board, trip.arrive)}</span>
          <span className="tr-seats">{trip.booking_status === "blocked" ? "—" : t.booked(trip.occupied, trip.seats)}</span>
          <Chip kind={kind} icon={icon}>{t.bookingStatus[trip.booking_status]}</Chip>
          {relevantFor && <span className="tr-flag">{relevantFor}</span>}
          <Icon name="chevron" size={16} />
        </summary>
        <div className="trip-body">
          <ol className="timeline">
            {[["boarding", trip.board], ["depart", trip.depart], ["arrive", trip.arrive], ["unload", trip.unload_end], ["ret", trip.return]].map(([k, m]) => (
              <li key={k}><span>{t[k]}</span><strong dir="ltr">{fmt(m)}</strong></li>
            ))}
          </ol>
          {trip.booking_status === "blocked" ? (
            <ul className="issues">{trip.issues.map((i, n) => <li key={n}><Icon name="block" size={15} /><span>{reasonText(lang, i)}</span></li>)}</ul>
          ) : (
            <>
              <p className="option-seats"><strong>{t.booked(trip.occupied, trip.seats)}</strong><span>{t.free(trip.free)}</span></p>
              <SeatMap trip={trip} />
              {trip.locked && trip.reservations.length > 0 && (
                <p className="locked" id={lockId}><Icon name="lock" size={15} /><span>{t.locked(trip.board, clock)}</span></p>
              )}
              {trip.reservations.length > 0 && onRelease && (
                <ul className="groups">
                  {trip.reservations.map((r) => (
                    <li key={r.id}>
                      <span className="group-text"><bdi>{name(reqById[r.request_id])}</bdi> · {t.pax(r.passengers)} <code>{r.request_id}</code></span>
                      <span className="group-actions">
                        <button className="btn btn-quiet btn-sm" disabled={!!busy || trip.locked} aria-describedby={trip.locked ? lockId : undefined}
                          onClick={() => onRelease(r.request_id)}>{t.release}</button>
                        <button className="btn btn-text-danger btn-sm" disabled={!!busy || trip.locked} aria-describedby={trip.locked ? lockId : undefined}
                          data-cancel={r.request_id} onClick={() => onCancel(r.request_id)}>{t.cancelDemand}</button>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      </details>
    </li>
  );
}

// ---------------------------------------------------------------- dialogs

function Modal({ labelledBy, onClose, children, className = "" }) {
  const ref = useRef(null);
  useEffect(() => {
    const d = ref.current;
    if (d && !d.open) d.showModal();
    (d?.querySelector("[data-autofocus]") || d)?.focus();   // after showModal, so focus lands inside the dialog
    return () => { if (d?.open) d.close(); };
  }, []);
  return (
    <dialog ref={ref} className={`modal ${className}`} aria-labelledby={labelledBy}
      onCancel={(e) => { e.preventDefault(); onClose(); }}>
      {children}
    </dialog>
  );
}

const REQUIRED = ["destination", "date", "passengers", "ready", "deadline"];

function initialForm(editing, date) {
  if (!editing) return { label: "", destination: "", passengers: "", date, ready: "", deadline: "", priority: "normal" };
  return {
    label: editing.label || "", destination: editing.destination || "", passengers: editing.passengers ?? "",
    date: editing.date || "", ready: editing.ready != null ? fmt(editing.ready) : "",
    deadline: editing.deadline != null ? fmt(editing.deadline) : "", priority: editing.priority || "normal",
  };
}

function RequestDialog({ t, lang, busy, date, editing, prefill, onSubmit, onClose }) {
  const [f, setF] = useState(() => {
    const base = initialForm(editing, date);
    if (!prefill) return base;
    const keep = ["label", "destination", "passengers", "date", "ready", "deadline", "priority"];
    return { ...base, ...Object.fromEntries(keep.filter((k) => prefill[k] != null).map((k) => [k, String(prefill[k])])) };
  });
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [needsAck, setNeedsAck] = useState(false);
  const formRef = useRef(null);
  const set = (k) => (e) => { setF({ ...f, [k]: e.target.value }); setErrors((x) => ({ ...x, [k]: undefined })); setNeedsAck(false); };
  const isBusy = busy === "form-confirm" || busy === "form-draft";

  const submit = async (confirm) => {
    const amb = {}, fixed = {};
    for (const k of ["ready", "deadline"]) {
      const r = normTime(f[k]);
      if (r.ambiguous) amb[k] = { code: "ambiguous_time", params: { am: r.am, pm: r.pm } };
      else fixed[k] = r.value;
    }
    if (Object.keys(amb).length) {
      setErrors(amb);
      formRef.current?.querySelector(`#f-${Object.keys(amb)[0]}`)?.focus();
      return;
    }
    const fv = { ...f, ...fixed };
    setF(fv);
    const pax = String(f.passengers).trim();
    if (pax !== "" && !Number.isInteger(Number(pax))) {
      setErrors({ passengers: { code: "bad_passengers" } });
      formRef.current?.querySelector("#f-passengers")?.focus();
      return;
    }
    const request = {
      label: f.label, origin: "Harbour", destination: f.destination || null, date: f.date || null,
      passengers: pax === "" ? null : Number(pax), ready: fv.ready || null, deadline: fv.deadline || null, priority: f.priority,
    };
    setFormError(null);
    const res = await onSubmit(request, confirm, confirm && needsAck);
    if (!res || res.ok) return;
    const err = res.data.error || { code: "network" };
    const next = {};
    if (err.code === "invalid_request") err.params.problems.forEach((p) => { if (p.params.field) next[p.params.field] ??= p; });
    if (err.code === "invalid_input") (err.params.fields || []).forEach((fl) => { next[fl.replace(/^request\./, "")] ??= { code: "bad_time" }; });
    if (err.code === "warning_ack_required") setNeedsAck(true);
    setErrors(next);
    setFormError(err);
    const firstBad = ["label", "destination", "passengers", "date", "priority", "ready", "deadline"].find((k) => next[k]);
    if (firstBad) formRef.current?.querySelector(`#f-${firstBad}`)?.focus();
  };

  const field = (k, label, input) => (
    <div className={`field${k === "label" ? " span2" : ""}${errors[k] ? " field-bad" : ""}`}>
      <label htmlFor={`f-${k}`}>{label}{REQUIRED.includes(k) && <span className="req-mark" aria-hidden="true"> *</span>}
        {REQUIRED.includes(k) && <span className="sr-only"> ({t.requiredMark})</span>}</label>
      {input}
      {errors[k] && errors[k].code === "ambiguous_time" ? (
        <div className="field-error field-ask" id={`e-${k}`}>
          <span>{reasonText(lang, errors[k])}</span>
          <span className="ask-btns">
            <button type="button" className="btn btn-quiet btn-sm" onClick={() => { setF((x) => ({ ...x, [k]: errors[k].params.am })); setErrors((x) => ({ ...x, [k]: undefined })); }}>{t.amChoice(errors[k].params.am)}</button>
            <button type="button" className="btn btn-quiet btn-sm" onClick={() => { setF((x) => ({ ...x, [k]: errors[k].params.pm })); setErrors((x) => ({ ...x, [k]: undefined })); }}>{t.pmChoice(errors[k].params.pm)}</button>
          </span>
        </div>
      ) : errors[k] && <p className="field-error" id={`e-${k}`}><Icon name="block" size={14} />{reasonText(lang, errors[k])}</p>}
    </div>
  );
  const common = (k) => ({ id: `f-${k}`, value: f[k], onChange: set(k), "aria-invalid": !!errors[k], "aria-describedby": errors[k] ? `e-${k}` : undefined });

  return (
    <Modal labelledBy="form-h" onClose={() => { if (!isBusy) onClose(); }} className="modal-form">
      <form ref={formRef} noValidate onSubmit={(e) => { e.preventDefault(); submit(true); }}>
        <div className="modal-head">
          <button type="button" className="btn btn-text modal-back" onClick={onClose} disabled={isBusy}><Icon name="back" />{t.close}</button>
          <h2 id="form-h">{editing ? t.editing(editing.id) : t.newRequest}</h2>
        </div>
        <p className="fine">{t.draftNote}</p>
        {prefill && Object.keys(prefill).length > 0 && <p className="f2-warn">{t.ai.formNote}</p>}
        <div className="grid2">
          {field("label", t.label, <input {...common("label")} placeholder={t.labelPh} maxLength={60} data-autofocus />)}
          {field("destination", t.destination,
            <select {...common("destination")}>
              <option value="">—</option>
              {["North", "East", "South"].map((d) => <option key={d} value={d}>{place(lang, d)}</option>)}
            </select>)}
          {field("passengers", t.passengers, <input {...common("passengers")} inputMode="numeric" maxLength={4} dir="ltr" />)}
          {field("date", t.date, <input {...common("date")} type="date" dir="ltr" />)}
          {field("priority", t.priority,
            <select {...common("priority")}>
              <option value="normal">{t.normal}</option>
              <option value="high">{t.high}</option>
            </select>)}
          {field("ready", t.ready, <input {...common("ready")} placeholder="HH:MM" maxLength={9} dir="ltr" />)}
          {field("deadline", t.deadline, <input {...common("deadline")} placeholder="HH:MM" maxLength={9} dir="ltr" />)}
        </div>
        {formError && (
          <p className={`flash ${formError.code === "warning_ack_required" ? "flash-warn" : "flash-error"}`} role="alert">
            <Icon name={formError.code === "warning_ack_required" ? "alert" : "block"} /><span>{reasonText(lang, formError)}</span></p>
        )}
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={!!busy} aria-busy={busy === "form-confirm"}>
            {busy === "form-confirm" ? t.confirming : needsAck ? t.confirmAnyway : t.confirmRequest}</button>
          <button type="button" className="btn btn-quiet" disabled={!!busy} aria-busy={busy === "form-draft"} onClick={() => submit(false)}>
            {busy === "form-draft" ? t.saving : t.saveDraft}</button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- small controls

function ClockControl({ view, t, lang, busy, onSet }) {
  const [value, setValue] = useState(fmt(view.clock));
  useEffect(() => setValue(fmt(view.clock)), [view.clock]);
  const valid = isTime(value);
  return (
    <form className="clock" onSubmit={(e) => { e.preventDefault(); if (valid) onSet(value); }} noValidate>
      <TimeField id="clock-input" t={t} lang={lang} value={value} onChange={setValue}
        label={<span className="clock-label"><Icon name="clock" size={15} />{t.clock}</span>}
        inputProps={{ "aria-describedby": "clock-help" }} />
      <span id="clock-help" className="sr-only">{t.clockHelp}</span>
      <button className="btn btn-clock" disabled={!!busy || !valid || value === fmt(view.clock)}>{t.setClock}</button>
    </form>
  );
}

function AddTripForm({ t, lang, busy, onAdd, boats = ["A", "B"] }) {
  const [f, setF] = useState({ boat: "A", destination: "North", board: "" });
  return (
    <details className="add-trip">
      <summary className="btn btn-quiet"><Icon name="plus" />{t.addDeparture}</summary>
      <form noValidate onSubmit={async (e) => { e.preventDefault(); const r = await onAdd(f); if (r?.ok) setF({ ...f, board: "" }); }}>
        <label>{t.boat}<select value={f.boat} onChange={(e) => setF({ ...f, boat: e.target.value })}>
          {boats.map((b) => <option key={b} value={b}>{b}</option>)}</select></label>
        <label>{t.destination}<select value={f.destination} onChange={(e) => setF({ ...f, destination: e.target.value })}>
          {["North", "East", "South"].map((d) => <option key={d} value={d}>{place(lang, d)}</option>)}</select></label>
        <TimeField label={t.boarding} value={f.board} t={t} lang={lang} onChange={(v) => setF((x) => ({ ...x, board: v }))} />
        <button className="btn btn-primary" disabled={!!busy || !isTime(f.board)}>{busy === "add-trip" ? t.adding : t.addDeparture}</button>
      </form>
    </details>
  );
}
