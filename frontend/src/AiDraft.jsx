import { useEffect, useRef, useState } from "react";
import { fieldName, reasonText } from "./i18n.js";

// FAI (separate bonus): turn a free-text Arabic/English message into an EDITABLE request draft.
// The draft opens in the normal request form; nothing is saved until the coordinator confirms it.
export default function AiDraft({ view, t, lang, api, onOpenDraft }) {
  const a = t.ai;
  const [msg, setMsg] = useState("");
  const [job, setJob] = useState(null);   // { id, status, result, error }
  const [err, setErr] = useState(null);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  const poll = (id, tries = 0) => {
    timer.current = setTimeout(async () => {
      const res = await api(`/api/sessions/${view.session_id}/ai/drafts/${id}`);
      const s = res?.data?.status;
      if (!res?.ok) { setJob(null); setErr(res?.data?.error || { code: "network" }); return; }
      if (s === "pending" && tries < 45) { poll(id, tries + 1); return; }
      setJob({ id, status: s, result: res.data.result, error: res.data.error });
      if (s === "done" && res.data.result) onOpenDraft(res.data.result.draft);
    }, 1500);
  };

  const run = async () => {
    setErr(null); setJob(null);
    const res = await api(`/api/sessions/${view.session_id}/ai/drafts`, "POST", { message: msg.trim(), lang });
    if (!res?.ok) { setErr(res?.data?.error || { code: "network" }); return; }
    setJob({ id: res.data.job_id, status: "pending" });
    poll(res.data.job_id);
  };

  const r = job?.result;
  const failed = err || (job && ["error", "timeout"].includes(job.status));
  return (
    <details className="ai-draft">
      <summary className="btn btn-quiet btn-sm">{a.open}</summary>
      <div className="ai-body">
        <p className="fine">{a.intro}</p>
        <label htmlFor="ai-msg">{a.label}</label>
        <textarea id="ai-msg" rows={4} maxLength={1000} value={msg} dir="auto" placeholder={a.placeholder}
          onChange={(e) => setMsg(e.target.value)} />
        <div className="form-actions">
          <button type="button" className="btn btn-primary btn-sm" disabled={msg.trim().length < 3 || job?.status === "pending"} onClick={run}>
            {job?.status === "pending" ? a.working : a.run}</button>
          <span className="fine">{a.limits}</span>
        </div>
        {failed && (
          <p className="f2-warn" role="alert">
            {err ? reasonText(lang, err) : job.status === "timeout" ? a.timeout : a.failed}{" "}
            <button type="button" className="btn btn-text btn-sm" onClick={() => onOpenDraft({})}>{a.manual}</button>
          </p>
        )}
        {job?.status === "done" && r && (
          <div className="ai-result" role="status">
            <p><strong>{a.done}</strong> {a.confirmNote}</p>
            {r.missing.length > 0 && <p className="f2-warn">{a.missing(r.missing.map((f) => fieldName(lang, f)).join(", "))}</p>}
            {r.notes.map((n, i) => <p className="f2-warn" key={i}>{reasonText(lang, n)}</p>)}
            {r.clarifications.length > 0 && <><strong>{a.questions}</strong><ul>{r.clarifications.map((c, i) => <li key={i} dir="auto">{c}</li>)}</ul></>}
            {r.evidence.length > 0 && <><strong>{a.evidence}</strong><ul>{r.evidence.map((e, i) => (
              <li key={i}><bdi>{fieldName(lang, e.field)}</bdi>: “<bdi dir="auto">{e.quote}</bdi>” {e.found ? a.found : a.notFound}</li>))}</ul></>}
            <button type="button" className="btn btn-quiet btn-sm" onClick={() => onOpenDraft(r.draft)}>{a.reopen}</button>
          </div>
        )}
      </div>
    </details>
  );
}
