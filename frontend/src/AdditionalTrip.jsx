import { useState } from "react";
import { fmt, place, reasonText } from "./i18n.js";
import { TimeField, isTime } from "./TimeField.jsx";

// F3 Unserved Demand Resolution screen. Same revision-checked API as F1/F2; a proposal reserves nothing.
const toMin = (s) => Number(s.slice(0, 2)) * 60 + Number(s.slice(3));

function derive(rules, destination, depart) {
  const travel = rules.travel[destination];
  const arrive = depart + travel;
  const unload = arrive + rules.unloading;
  return { board: depart - rules.boarding, depart, arrive, unload, ret: unload + travel };
}

export default function AdditionalTrip({ view, t, lang, busy, mutate, onNewScenario, onOpenBookings, onCompare }) {
  const r = t.f3;
  const boats = Object.keys(view.boats);
  const [f, setF] = useState({ boat: boats.includes("B") ? "B" : boats[0], destination: "North", depart: "11:15" });
  const valid = isTime(f.depart) && boats.includes(f.boat);
  const pv = valid ? derive(view.rules, f.destination, toMin(f.depart)) : null;
  const reqName = (id) => { const q = view.requests.find((x) => x.id === id); return q?.label ? `${q.label} (${id})` : id; };
  const demand = view.demand || [];
  const proposals = view.trip_proposals || [];
  // Advisory guidance for the departure time (the server still runs the full checks on Assess/Compare).
  const hints = [];
  let win = null;
  const boatObj = view.boats[f.boat];
  if (boatObj) {
    const travel = view.rules.travel[f.destination];
    const cut = view.clock + 1 + view.rules.boarding;                  // boarding must be after the simulated time
    const avail = boatObj.available_from + view.rules.boarding;
    win = { early: Math.max(cut, avail), late: boatObj.available_until - 2 * travel - view.rules.unloading };
    if (pv) {
      if (pv.depart < win.early) hints.push(cut > avail ? r.hint.clock(fmt(view.clock), fmt(win.early)) : r.hint.availFrom(f.boat, fmt(boatObj.available_from), fmt(win.early)));
      if (pv.depart > win.late) hints.push(r.hint.availUntil(f.boat, fmt(boatObj.available_until), fmt(win.late)));
      const busy = [...view.trips.filter((x) => x.boat === f.boat && x.status === "offered").map((x) => ({ id: x.id, s: x.board, e: x.return })),
        ...(view.disruptions || []).filter((x) => !x.removed_at && x.kind === "boat_unavailable" && x.target === f.boat).map((x) => ({ id: x.id, s: x.start, e: x.end }))];
      busy.filter((b) => pv.board < b.e && b.s < pv.ret).forEach((b) => hints.push(r.hint.busy(f.boat, b.id, fmt(b.s), fmt(b.e))));
      const rs = [...(view.restrictions || []).filter((x) => x.target_type === "destination" && x.target === f.destination),
        ...(view.disruptions || []).filter((x) => !x.removed_at && x.kind === "restriction" && x.target === f.destination)];
      rs.filter((x) => pv.depart < x.end && x.start < pv.ret).forEach((x) => hints.push(r.hint.restricted(place(lang, f.destination), fmt(x.start), fmt(x.end))));
      const groups = demand.filter((x) => !x.draft && !x.existing.length && x.destination === f.destination);
      if (groups.length) {
        const lastDep = Math.max(...groups.map((x) => x.deadline - travel));
        const firstDep = Math.min(...groups.map((x) => x.ready + view.rules.boarding));
        if (pv.depart > lastDep) hints.push(r.hint.deadline(fmt(pv.arrive), fmt(lastDep)));
        if (pv.depart < firstDep) hints.push(r.hint.ready(fmt(pv.board), fmt(firstDep)));
      }
    }
  }
  const [cmp, setCmp] = useState(null);           // read-only comparison; cleared when destination or time change
  const [cmpBusy, setCmpBusy] = useState(false);
  const [cmpErr, setCmpErr] = useState(null);
  const cmpStale = cmp && cmp.input_revision !== view.input_revision;
  const runCompare = async () => {
    if (!valid) return;
    setCmpBusy(true); setCmpErr(null);
    const res = await onCompare(f.destination, f.depart);
    setCmpBusy(false);
    if (res?.ok) setCmp(res.data.comparison); else { setCmp(null); setCmpErr(res?.data?.error || { code: "network" }); }
  };
  const review = async (boat) => {
    const res = await mutate("/trip-proposals", "assess_trip",
      { boat, destination: cmp.destination, depart: cmp.depart, expected_input_revision: cmp.input_revision });
    if (res?.ok) setTimeout(() => document.querySelector(".f2-prop")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
  };

  return (
    <div className="f2">
      <section className="f2-card">
        <div className="section-head">
          <h2>{r.title}</h2>
          <button className="btn btn-quiet btn-sm" onClick={onNewScenario} disabled={!!busy}>{r.loadScenario}</button>
        </div>
        <p className="fine">{r.intro}</p>
      </section>

      <section className="f2-card" aria-labelledby="f3-dem">
        <h3 id="f3-dem">{r.demandTitle(demand.length)}</h3>
        {demand.length === 0 ? <p className="muted">{r.noDemand}</p> : (
          <ul className="f2-list f3-demand">{demand.map((x) => (
            <li key={x.request_id}>
              <strong><bdi>{reqName(x.request_id)}</bdi></strong>
              <span>· {x.passengers != null ? t.pax(x.passengers) : "—"} · {place(lang, x.destination)} · {r.window(fmt(x.ready), fmt(x.deadline))}</span>
              {x.draft ? <span className="chip chip-yellow">{r.needsClar}</span>
                : x.existing.length ? (<>
                  <span className="chip chip-green">{r.bookableNow(x.existing.join(", "))}</span>
                  <button className="btn btn-text btn-sm" onClick={() => onOpenBookings(x.request_id)}>{r.bookInF1}</button>
                </>) : <span className="chip chip-grey">{r.noExisting}</span>}
            </li>))}</ul>
        )}
        <p className="fine">{r.demandNote}</p>
      </section>

      <section className="f2-card" aria-labelledby="f3-prop">
        <h3 id="f3-prop">{r.proposeTitle}</h3>
        <form className="f2-form" noValidate onSubmit={(e) => {
          e.preventDefault();
          if (valid) mutate("/trip-proposals", "assess_trip", { boat: f.boat, destination: f.destination, depart: f.depart });
        }}>
          <label className="f3-boat">{t.boat}<select value={f.boat} onChange={(e) => setF({ ...f, boat: e.target.value })}>
            {boats.map((b) => <option key={b} value={b}>{r.boatOpt(b, view.boats[b].seats)}</option>)}</select></label>
          <label>{r.destination}<select value={f.destination} onChange={(e) => { setCmp(null); setF({ ...f, destination: e.target.value }); }}>
            {["North", "East", "South"].map((x) => <option key={x} value={x}>{place(lang, x)}</option>)}</select></label>
          <TimeField label={r.departAt} value={f.depart} t={t} lang={lang} onChange={(v) => { setCmp(null); setF((x) => ({ ...x, depart: v })); }} />
          <button className="btn btn-primary" disabled={!!busy || !valid}>{r.assess}</button>
          <button type="button" className="btn btn-quiet" disabled={!!busy || cmpBusy || !valid} onClick={runCompare}>{r.compare}</button>
        </form>
        {pv && <p className="f3-timeline">{r.timeline(fmt(pv.board), fmt(pv.depart), fmt(pv.arrive), fmt(pv.unload), fmt(pv.ret), pv.ret - pv.board)}</p>}
        {win && <p className="fine">{win.early <= win.late ? r.hint.window(f.boat, place(lang, f.destination), fmt(win.early), fmt(win.late)) : r.hint.noWindow(f.boat, place(lang, f.destination))}</p>}
        {hints.length > 0 && <ul className="f3-hints" role="status">{hints.map((h, i) => <li key={i}>{h}</li>)}</ul>}
        <p className="fine">{r.policy}</p>
        {cmpErr && <p className="f2-warn" role="alert">{reasonText(lang, cmpErr)}</p>}
        {cmp && (
          <div className="f3-cmp-wrap" aria-live="polite">
            <h4 className="f3-h4">{r.cmpTitle(place(lang, cmp.destination), cmp.depart)}</h4>
            {cmpStale && (
              <p className="f2-warn" role="alert">{r.cmpStale}{" "}
                <button type="button" className="btn btn-text btn-sm" onClick={runCompare} disabled={cmpBusy || !!busy}>{r.compareAgain}</button></p>
            )}
            <table className="f2-table f3-cmp">
              <thead><tr><th>{r.cmpCol.boat}</th><th>{r.cmpCol.check}</th><th>{r.cmpCol.served}</th><th>{r.cmpCol.waiting}</th>
                <th>{r.cmpCol.seats}</th><th>{r.cmpCol.times}</th><th>{r.cmpCol.boatTime}</th><th /></tr></thead>
              <tbody>{cmp.rows.map((o) => (
                <tr key={o.boat} className={o.serves_most && !cmpStale ? "f3-best" : ""}>
                  <td data-label={r.cmpCol.boat}><strong>{r.boatOpt(o.boat, o.seats)}</strong>
                    {o.serves_most && <><br /><span className="chip chip-green">{r.servesMore}</span></>}</td>
                  <td data-label={r.cmpCol.check}>
                    <span className={`chip ${o.feasible ? "chip-green" : "chip-red"}`}>{o.feasible ? r.feasible : r.blockedChip}</span>
                    {o.trip_issues.length > 0 && <ul className="f3-why">{o.trip_issues.map((x, i) => <li key={i}>{reasonText(lang, x)}</li>)}</ul>}
                    {!o.trip_issues.length && !o.feasible && <p className="fine">{r.noGroup}</p>}
                  </td>
                  <td data-label={r.cmpCol.served}>{o.feasible ? (<>
                    <span>{r.servedLine(o.groups, o.passengers)}</span>
                    <ul className="f3-why">{o.selected.map((g) => <li key={g.request_id}><bdi>{reqName(g.request_id)}</bdi> · {t.pax(g.passengers)}</li>)}</ul>
                  </>) : "—"}</td>
                  <td data-label={r.cmpCol.waiting}>{r.stillWaiting(o.remaining, place(lang, cmp.destination))}
                    {o.skipped.length > 0 && <ul className="f3-why">{o.skipped.map((u) => (
                      <li key={u.request_id}><bdi>{reqName(u.request_id)}</bdi>: {u.reasons.map((x) => reasonText(lang, x)).join("; ")}</li>))}</ul>}</td>
                  <td data-label={r.cmpCol.seats}>{o.feasible ? r.seatsLine(o.occupied, o.free) : "—"}</td>
                  <td data-label={r.cmpCol.times}>{r.timesLine(fmt(o.trip.board), fmt(o.trip.depart), fmt(o.trip.arrive), fmt(o.trip.return))}</td>
                  <td data-label={r.cmpCol.boatTime}>{o.feasible ? r.boatMin(o.boat_minutes) : "—"}</td>
                  <td>{o.feasible && (
                    <button type="button" className="btn btn-quiet btn-sm" disabled={!!busy || cmpStale} onClick={() => review(o.boat)}>{r.review}</button>
                  )}</td>
                </tr>))}</tbody>
            </table>
            {cmp.existing.length > 0 && (
              <p className="fine">{r.cmpExisting(cmp.existing.map((x) => `${reqName(x.request_id)} → ${x.trips.join(", ")}`).join("; "))}</p>
            )}
            <p className="fine">{r.cmpScope}</p>
          </div>
        )}
      </section>

      {proposals.slice(0, 3).map((p) => {
        const status = p.outdated ? "outdated" : p.status;
        const blocked = p.trip_issues.length > 0 || p.selected.length === 0;
        const m = p.metrics;
        const tr = p.trip;
        return (
          <section className={`f2-card f2-prop f2-${status}`} key={p.id} aria-label={p.id}>
            <div className="section-head">
              <h3>{r.proposal} <code>{p.id}</code></h3>
              <span className={`chip ${status === "approved" ? "chip-green" : status === "pending" ? "chip-navy" : status === "outdated" ? "chip-yellow" : "chip-grey"}`}>{t.f2.status[status]}</span>
            </div>
            {status === "outdated" && <p className="f2-warn">{t.f2.outdatedNote(p.source_input_revision, view.input_revision)}</p>}
            <p className="f3-timeline"><strong>{t.boat} {p.boat} → {place(lang, p.destination)}</strong>{" · "}
              {r.timeline(fmt(tr.board), fmt(tr.depart), fmt(tr.arrive), fmt(tr.unload_end), fmt(tr.return), m.timeline_boat_minutes)}</p>
            {p.trip_issues.length > 0 ? (
              <div className="f2-unres"><strong>{r.tripInvalid}</strong>
                <ul>{p.trip_issues.map((x, i) => <li key={i}>{reasonText(lang, x)}</li>)}</ul></div>
            ) : <p className="fine">{r.tripOk}</p>}
            <p className="f2-metrics">{r.metrics(m)}</p>
            {p.selected.length > 0 && (
              <div><h4 className="f3-h4">{r.selectedTitle(p.selected.length)}</h4>
                <ul className="f2-list">{p.selected.map((s) => (
                  <li key={s.request_id}><strong><bdi>{reqName(s.request_id)}</bdi></strong>
                    <span>· {t.pax(s.passengers)} · {r.arrivesBy(fmt(tr.arrive), fmt(s.deadline))}</span></li>))}</ul></div>
            )}
            {p.unselected.length > 0 && (
              <div><h4 className="f3-h4">{r.unselectedTitle(p.unselected.length)}</h4>
                <ul className="f2-list">{p.unselected.map((u) => (
                  <li key={u.request_id} className="f3-unsel"><strong><bdi>{reqName(u.request_id)}</bdi></strong>
                    <span>· {u.passengers != null ? t.pax(u.passengers) : "—"} — {u.reasons.map((x) => reasonText(lang, x)).join("; ")}</span></li>))}</ul></div>
            )}
            {p.selected.length === 0 && <p className="f2-warn">{r.noEligible}</p>}
            <p className="fine">{r.baseline(p.baseline.trips, p.baseline.reservations)}</p>
            {status === "approved" && <p className="f3-done">{r.approvedNote(p.trip_id, p.reservation_ids.join(", "), p.version)}</p>}
            {status === "rejected" && <p className="fine">{r.rejectedNote}</p>}
            {status === "pending" && (
              <div className="form-actions">
                <button className="btn btn-primary" disabled={!!busy || blocked}
                  onClick={() => mutate(`/trip-proposals/${p.id}/approve`, "approve_trip_proposal", {})}>{r.approve}</button>
                <button className="btn btn-text-danger" disabled={!!busy}
                  onClick={() => mutate(`/trip-proposals/${p.id}/reject`, "reject_trip_proposal", {})}>{t.f2.reject}</button>
                {blocked && <span className="fine">{r.blocked}</span>}
              </div>
            )}
          </section>
        );
      })}
      <p className="fine f3-claim">{r.claim}</p>
    </div>
  );
}
