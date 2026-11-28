import { useState } from "react";
import { fmt, place, reasonText } from "./i18n.js";
import { TimeField, isTime } from "./TimeField.jsx";

// F2 Disruption Recovery screen. Every action goes through the same revision-checked API as F1.

export default function Recovery({ view, t, lang, busy, mutate, onNewScenario }) {
  const r = t.f2;
  const [f, setF] = useState({ kind: "boat_unavailable", target: "A", start: "08:45", end: "11:00", reason: "" });
  const [showRemoved, setShowRemoved] = useState(false);
  const active = view.disruptions.filter((x) => !x.removed_at);
  const removed = view.disruptions.filter((x) => x.removed_at);
  const shown = showRemoved ? view.disruptions : active;
  const reqName = (id) => { const q = view.requests.find((x) => x.id === id); return q?.label ? `${q.label} (${id})` : id; };
  const trip = (x) => `${x.id.startsWith("NEW") ? r.newDep : x.id} · ${t.boat} ${x.boat} · ${r.boardArr(fmt(x.board), fmt(x.arrive))}`;
  const pending = view.proposals.find((p) => p.status === "pending");
  const valid = isTime(f.start) && isTime(f.end);

  return (
    <div className="f2">
      <section className="f2-card">
        <div className="section-head">
          <h2>{r.title}</h2>
          <button className="btn btn-quiet btn-sm" onClick={onNewScenario} disabled={!!busy}>{r.loadScenario}</button>
        </div>
        <p className="fine">{r.intro}</p>
      </section>

      <section className="f2-card" aria-labelledby="f2-dis">
        <h3 id="f2-dis">{r.record}</h3>
        <form className="f2-form" noValidate onSubmit={(e) => {
          e.preventDefault();
          if (valid) mutate("/disruptions", "add_disruption", { kind: f.kind, target: f.target, start: f.start, end: f.end, reason: f.reason });
        }}>
          <label>{r.kind}<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value, target: e.target.value === "boat_unavailable" ? "A" : "East" })}>
            <option value="boat_unavailable">{r.kinds.boat_unavailable}</option>
            <option value="restriction">{r.kinds.restriction}</option></select></label>
          <label>{r.target}<select value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })}>
            {f.kind === "boat_unavailable"
              ? Object.keys(view.boats).map((b) => <option key={b} value={b}>{t.boat} {b}</option>)
              : ["North", "East", "South"].map((x) => <option key={x} value={x}>{place(lang, x)}</option>)}</select></label>
          <TimeField label={r.from} value={f.start} t={t} lang={lang} onChange={(v) => setF((x) => ({ ...x, start: v }))} />
          <TimeField label={r.until} value={f.end} t={t} lang={lang} onChange={(v) => setF((x) => ({ ...x, end: v }))} />
          <label className="f2-wide">{r.reason}<input value={f.reason} maxLength={80} placeholder={r.reasonPh} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
          <button className="btn btn-primary" data-tour="record" disabled={!!busy || !valid}>{r.recordBtn}</button>
        </form>
        <p className="fine">{r.inputNote}</p>
        <div className="f2-dlist-head">
          <h4>{r.listTitle(active.length)}</h4>
          {removed.length > 0 && (
            <button className="btn btn-text btn-sm" aria-pressed={showRemoved} onClick={() => setShowRemoved(!showRemoved)}>
              {showRemoved ? r.hideRemoved : r.showRemoved(removed.length)}</button>
          )}
        </div>
        {shown.length === 0 ? <p className="muted">{r.noDisruptions}</p> : (
          <table className="f2-table f2-dtable">
            <thead><tr><th>{r.col.id}</th><th>{r.target}</th><th>{r.kind}</th><th>{r.col.window}</th><th>{r.reason}</th><th>{r.col.state}</th><th /></tr></thead>
            <tbody>{shown.map((x) => (
              <tr key={x.id} className={x.removed_at ? "f2-removed" : ""}>
                <td><code>{x.id}</code></td>
                <td>{x.kind === "boat_unavailable" ? `${t.boat} ${x.target}` : place(lang, x.target)}</td>
                <td>{r.kinds[x.kind]}</td>
                <td><bdi dir="ltr">{fmt(x.start)}–{fmt(x.end)}</bdi></td>
                <td>{x.reason || "—"}</td>
                <td>{x.removed_at ? r.removedLabel : r.activeLabel}</td>
                <td>{!x.removed_at && (
                  <button className="btn btn-text-danger btn-sm" disabled={!!busy}
                    onClick={() => mutate(`/disruptions/${x.id}/remove`, "remove_disruption", {})}>{r.remove}</button>
                )}</td>
              </tr>))}</tbody>
          </table>
        )}
        {active.length > 0 && <p className="fine">{r.removeNote}</p>}
      </section>

      <section className="f2-card" aria-labelledby="f2-aff">
        <h3 id="f2-aff">{r.affected(view.affected.length)}</h3>
        {view.affected.length === 0 ? <p className="muted">{r.noneAffected}</p> : (
          <ul className="f2-list" data-tour="affected">{view.affected.map((a) => (
            <li key={a.reservation_id} className={a.locked ? "f2-exc" : ""}>
              <strong><bdi>{reqName(a.request_id)}</bdi></strong> · {t.pax(a.passengers)} · <code>{a.trip_id}</code> — {a.issues.map((i) => reasonText(lang, i)).join("; ")}
              {a.locked && <span className="chip chip-red">{r.exception}</span>}
            </li>))}</ul>
        )}
        <button className="btn btn-primary" data-tour="generate" disabled={!!busy || view.affected.length === 0}
          onClick={() => mutate("/proposals", "generate_proposal", {})}>{r.generate}</button>
        <p className="fine">{r.policy}</p>
      </section>

      {view.proposals.slice(0, 3).map((p, idx) => {
        const status = p.outdated ? "outdated" : p.status;
        const blocked = p.exceptions.length > 0 || p.validation.length > 0;
        return (
          <section className={`f2-card f2-prop f2-${status}`} key={p.id} aria-label={p.id}>
            <div className="section-head">
              <h3>{r.proposal} <code>{p.id}</code></h3>
              <span className={`chip ${status === "approved" ? "chip-green" : status === "pending" ? "chip-navy" : status === "outdated" ? "chip-yellow" : "chip-grey"}`}>{r.status[status]}</span>
            </div>
            {status === "outdated" && <p className="f2-warn">{r.outdatedNote(p.source_input_revision, view.input_revision)}</p>}
            <p className="f2-metrics">{r.metrics(p.metrics)}</p>
            {p.changes.length > 0 && (
              <table className="f2-table" data-tour={idx === 0 ? "proposal" : undefined}><thead><tr><th>{r.col.req}</th><th>{r.col.from}</th><th>{r.col.to}</th><th>{r.col.why}</th></tr></thead>
                <tbody>{p.changes.map((c) => (
                  <tr key={c.request_id}><td><bdi>{reqName(c.request_id)}</bdi><br /><span className="fine">{t.pax(c.passengers)} · {r.deadline} <bdi dir="ltr">{fmt(c.deadline)}</bdi></span></td>
                    <td><bdi>{trip(c.from)}</bdi></td><td><bdi>{trip(c.to)}</bdi></td><td>{r.kindText[c.kind]}</td></tr>))}</tbody></table>
            )}
            {p.new_trips.length > 0 && <p className="fine">{r.newTrips(p.new_trips.map((x) => trip(x)).join("; "))}</p>}
            {p.unresolved.map((u) => (
              <div className="f2-unres" key={u.request_id}><strong>{r.unresolved}: <bdi>{reqName(u.request_id)}</bdi></strong> · {t.pax(u.passengers)}
                <ul>{u.reasons.map((x, i) => <li key={i}>{reasonText(lang, x)}</li>)}</ul><span className="fine">{r.noFeasible}</span></div>
            ))}
            {p.exceptions.map((e) => <p className="f2-warn" key={e.request_id}>{r.excNote(reqName(e.request_id), e.trip_id)}</p>)}
            <p className="fine">{p.validation.length ? r.validationFail(p.validation.length) : r.validationOk}</p>
            {status === "pending" && (
              <div className="form-actions">
                <button className="btn btn-primary" data-tour={idx === 0 ? "approve" : undefined} disabled={!!busy || blocked}
                  onClick={() => mutate(`/proposals/${p.id}/approve`, "approve_proposal", {})}>{r.approve}</button>
                <button className="btn btn-text-danger" disabled={!!busy} onClick={() => mutate(`/proposals/${p.id}/reject`, "reject_proposal", {})}>{r.reject}</button>
                {blocked && <span className="fine">{r.blocked}</span>}
              </div>
            )}
          </section>
        );
      })}

      <section className="f2-card" aria-labelledby="f2-hist">
        <h3 id="f2-hist">{r.history}</h3>
        <ol className="f2-list" data-tour="history">{view.plan_versions.map((v) => (
          <li key={v.version}>{r.version(v.version)} · {v.proposal_id ? r.fromProposal(v.proposal_id) : r.initial}</li>
        ))}</ol>
        {pending && <p className="fine">{r.historyNote}</p>}
      </section>
    </div>
  );
}
