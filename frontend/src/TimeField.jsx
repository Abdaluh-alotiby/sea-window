import { useState } from "react";
import { reasonText } from "./i18n.js";

// One time rule for every time field. "09:00"/"21:00" are taken as typed; "9 pm", "9:30 am", "9 م" convert;
// a single-digit hour like "9:00" is ambiguous (morning or evening?) and the coordinator is asked.
export const TIME_RE = /^([01]\d|2[0-3]):[0-5]\d$/;
export const isTime = (v) => TIME_RE.test(v);
const pad2 = (n) => String(n).padStart(2, "0");

export function normTime(v) {
  const s = String(v || "").trim().toLowerCase();
  if (!s) return { value: "" };
  const m = s.match(/^(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|ص|م|صباحا|صباحًا|مساء|مساءً)?$/);
  if (!m) return { value: v };
  const h = Number(m[1]), mm = m[2] ?? "00";
  if (Number(mm) > 59) return { value: v };
  if (m[3]) {
    if (h < 1 || h > 12) return { value: v };
    const pm = m[3].startsWith("p") || m[3].startsWith("م");
    return { value: `${pad2((h % 12) + (pm ? 12 : 0))}:${mm}` };
  }
  if (h >= 1 && h <= 11 && m[1].length === 1) return { ambiguous: true, am: `${pad2(h)}:${mm}`, pm: `${pad2(h + 12)}:${mm}` };
  return h <= 23 ? { value: `${pad2(h)}:${mm}` } : { value: v };
}

// Text input that normalises on blur/Enter and asks morning-or-evening for ambiguous times.
export function TimeField({ label, value, onChange, t, lang, className = "", id, inputProps = {} }) {
  const [ask, setAsk] = useState(null);
  const commit = () => {
    const r = normTime(value);
    if (r.ambiguous) { setAsk(r); return; }
    setAsk(null);
    if (r.value !== value) onChange(r.value);
  };
  const pick = (v) => { onChange(v); setAsk(null); };
  const bad = value !== "" && !isTime(value);
  return (
    <div className={`time-field ${className}`}>
      <label htmlFor={id}>{label}
        <input id={id} value={value} dir="ltr" maxLength={9} placeholder="HH:MM" autoComplete="off"
          aria-invalid={bad} onChange={(e) => { setAsk(null); onChange(e.target.value); }} onBlur={commit}
          onKeyDown={(e) => { if (e.key === "Enter" && !isTime(value)) { e.preventDefault(); commit(); } }} {...inputProps} />
      </label>
      {ask && (
        <div className="time-ask" role="alert">
          <span>{reasonText(lang, { code: "ambiguous_time", params: { am: ask.am, pm: ask.pm } })}</span>
          <span className="ask-btns">
            <button type="button" className="btn btn-quiet btn-sm" onMouseDown={(e) => e.preventDefault()} onClick={() => pick(ask.am)}>{t.amChoice(ask.am)}</button>
            <button type="button" className="btn btn-quiet btn-sm" onMouseDown={(e) => e.preventDefault()} onClick={() => pick(ask.pm)}>{t.pmChoice(ask.pm)}</button>
          </span>
        </div>
      )}
    </div>
  );
}
