import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { motion } from "framer-motion";

// Guided tour of the real F1 workflow. It never calls the API: the user performs every action with the
// app's own controls, and App advances action steps only when the session state from the backend changes.
export const TOUR_STEPS = [
  { n: 1, kind: "action", targets: ["#row-R-103"] },
  { n: 2, kind: "info", targets: ['[data-option="T-1"]'] },
  { n: 3, kind: "action", targets: ['[data-trip="T-1"] [data-cancel="R-101"]'] },
  { n: 4, kind: "info", targets: [".released", "#row-R-103"] },
  { n: 5, kind: "action", targets: ['[data-option="T-1"] .btn-primary'] },
  { n: 6, kind: "info", targets: [".booked .option-seats", ".booked .seatmap"] },
];

export const TOUR_STEPS_F2 = [
  { n: 1, kind: "action", targets: ['[data-tour="record"]'] },
  { n: 2, kind: "info", targets: ['[data-tour="affected"]'] },
  { n: 3, kind: "action", targets: ['[data-tour="generate"]'] },
  { n: 4, kind: "info", targets: ['[data-tour="proposal"]'] },
  { n: 5, kind: "action", targets: ['[data-tour="approve"]'] },
  { n: 6, kind: "info", targets: ['[data-tour="history"]'] },
];

const reduced = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

function unionRect(selectors) {
  const rects = selectors.map((s) => document.querySelector(s)).filter((el) => el && el.offsetParent !== null)
    .map((el) => el.getBoundingClientRect()).filter((r) => r.width > 0 && r.height > 0);
  if (!rects.length) return null;
  const top = Math.min(...rects.map((r) => r.top)), left = Math.min(...rects.map((r) => r.left));
  const bottom = Math.max(...rects.map((r) => r.bottom)), right = Math.max(...rects.map((r) => r.right));
  return { top, left, bottom, right, width: right - left, height: bottom - top };
}

export function TourOverlay({ t, tour, narrow, failure, changed, onNext, onBack, onCurrent, onExit, onRestart,
  onReturn, onContinue, onBegin, onCancelIntro }) {
  const STEPS = tour.kind === "f2" ? TOUR_STEPS_F2 : TOUR_STEPS;
  const step = tour.intro ? null : STEPS[tour.view - 1];
  const reviewing = !tour.intro && tour.view < tour.step;
  const [rect, setRect] = useState(null);
  const [card, setCard] = useState({ w: 360, h: 240 });
  const cardRef = useRef(null);
  const s = t.tour;

  // Track the highlighted element every frame (layout changes after backend updates, scrolling, resize).
  // Once per step, scroll only if the target is not clear of the header area and of the explanation panel.
  useEffect(() => {
    if (!step || changed) { setRect(null); return undefined; }
    let raf, last = "", settled = false, tries = 0, stable = 0;
    const loop = () => {
      const r = unionRect(step.targets);
      const key = r ? `${Math.round(r.top)},${Math.round(r.left)},${Math.round(r.width)},${Math.round(r.height)}` : "none";
      if (key !== last) { last = key; setRect(r); stable = 0; } else stable += 1;
      if (r && !settled && stable > 3) {            // wait until the layout stops moving
        const vh = window.innerHeight;
        const cardH = narrow ? (cardRef.current?.offsetHeight || 0) : 0;
        const topLimit = narrow ? 88 : 64, bottomLimit = vh - cardH - 12;   // room for the top toast on phones
        const fits = r.top >= topLimit && (r.bottom <= bottomLimit || r.height > bottomLimit - topLimit && r.top < topLimit + 40);
        if (fits || tries >= 6) settled = true;
        else {
          tries += 1;
          const el = document.querySelector(step.targets[0]);
          const box = el?.closest(".detail-focus");
          const delta = narrow || r.height > bottomLimit - topLimit
            ? r.top - topLimit - 8
            : r.top - Math.max(topLimit, (vh - r.height) / 2);
          (box || window).scrollBy({ top: delta, behavior: "auto" });
          stable = 0;
        }
      }
      raf = requestAnimationFrame(loop);
    };
    loop();
    return () => cancelAnimationFrame(raf);
  }, [step, changed, narrow, tour.view]);

  useLayoutEffect(() => {
    if (cardRef.current) setCard({ w: cardRef.current.offsetWidth, h: cardRef.current.offsetHeight });
  }, [tour.view, tour.intro, failure, changed, reviewing, rect === null]);

  // Focus: an action step focuses the real control (Enter activates it); otherwise the card's main button.
  useEffect(() => {
    const id = setTimeout(() => {
      if (step && step.kind === "action" && !reviewing && !changed) {
        const el = document.querySelector(step.targets[0]);
        if (el) { el.focus({ preventScroll: true }); return; }
      }
      cardRef.current?.querySelector("[data-primary]")?.focus({ preventScroll: true });
    }, 60);
    return () => clearTimeout(id);
  }, [tour.view, tour.intro, changed, reviewing, step]);

  const vw = window.innerWidth, vh = window.innerHeight;
  const pad = 8;
  const hole = rect && !tour.intro && !changed
    ? { top: Math.round(rect.top - pad), left: Math.round(rect.left - pad), right: Math.round(rect.right + pad), bottom: Math.round(rect.bottom + pad) }
    : null;   // whole pixels, so the four dimming panels meet without a visible seam

  // Card placement: beside the target, inside the viewport, never over the highlighted control.
  let pos = null;
  const sheet = narrow;
  if (!sheet && hole) {
    const gap = 16, w = card.w, h = card.h;
    const clampY = (y) => Math.min(Math.max(16, y), vh - h - 16);
    const clampX = (x) => Math.min(Math.max(16, x), vw - w - 16);
    if (hole.right + gap + w <= vw - 16) pos = { left: hole.right + gap, top: clampY(hole.top) };
    else if (hole.left - gap - w >= 16) pos = { left: hole.left - gap - w, top: clampY(hole.top) };
    else if (hole.bottom + gap + h <= vh - 16) pos = { left: clampX(hole.left), top: hole.bottom + gap };
    else if (hole.top - gap - h >= 16) pos = { left: clampX(hole.left), top: hole.top - gap - h };
  }
  const centered = !sheet && !pos;
  const blocking = tour.intro || changed || !hole;

  const f2 = tour.kind === "f2";
  const text = tour.intro ? { title: f2 ? s.introTitle2 : s.introTitle, body: f2 ? s.introBody2 : s.introBody }
    : changed ? { title: s.changedTitle, body: s.changedBody }
    : (f2 ? s.steps2 : s.steps)[tour.view - 1];

  return (
    <div className="tour" data-reduced={reduced() ? "1" : undefined}>
      {hole ? (
        <>
          <div className="tour-block tour-block-clear" style={{ top: 0, left: 0, right: 0, height: Math.max(0, hole.top) }} aria-hidden="true" />
          <div className="tour-block tour-block-clear" style={{ top: hole.bottom, left: 0, right: 0, bottom: 0 }} aria-hidden="true" />
          <div className="tour-block tour-block-clear" style={{ top: hole.top, left: 0, width: Math.max(0, hole.left), height: hole.bottom - hole.top }} aria-hidden="true" />
          <div className="tour-block tour-block-clear" style={{ top: hole.top, left: hole.right, right: 0, height: hole.bottom - hole.top }} aria-hidden="true" />
          <motion.div key={`ring-${tour.view}`} className="tour-ring" aria-hidden="true"
            style={{ top: hole.top, left: hole.left, width: hole.right - hole.left, height: hole.bottom - hole.top }}
            initial={{ opacity: 0, scale: 1.04 }} animate={{ opacity: 1, scale: 1 }} />
        </>
      ) : (
        <div className={`tour-block${blocking ? "" : " tour-pass"}`} style={{ inset: 0 }} aria-hidden="true" />
      )}
      <motion.section key={`card-${tour.intro ? "intro" : tour.view}-${changed ? "c" : ""}`}
        initial={{ opacity: 0, y: sheet ? 16 : 6 }} animate={{ opacity: 1, y: 0 }}
        ref={cardRef} className={`tour-card${sheet ? " tour-sheet" : ""}${centered ? " tour-center" : ""}`}
        style={pos ? { top: pos.top, left: pos.left } : undefined} role="dialog" aria-modal="false"
        aria-labelledby="tour-title" aria-describedby="tour-body">
        <div className="tour-meta">
          <span className="tour-tag">{s.practice}</span>
          {!tour.intro && <span>{s.stepOf(tour.view, STEPS.length)}</span>}
          <button className="btn btn-text tour-exit" onClick={tour.intro ? onCancelIntro : onExit}>{tour.intro ? s.cancel : s.exit}</button>
        </div>
        <h2 id="tour-title">{text.title}</h2>
        <p id="tour-body">{text.body}</p>
        {!tour.intro && !changed && text.caution && <p className="tour-caution">{text.caution}</p>}
        {reviewing && <p className="tour-note">{s.reviewing}</p>}
        {!tour.intro && !changed && !reviewing && step?.kind === "action" && !failure && <p className="tour-hint">{text.hint}</p>}
        {!tour.intro && !changed && !reviewing && !hole && step?.kind === "action" && <p className="tour-note">{s.lost}</p>}
        {failure && !reviewing && <p className="tour-fail" role="alert">{s.failure(failure)}</p>}
        <div className="tour-actions">
          {tour.intro && <button className="btn btn-primary" data-primary onClick={onBegin}>{s.begin}</button>}
          {changed && <button className="btn btn-primary" data-primary onClick={onRestart}>{s.restart}</button>}
          {!tour.intro && !changed && (
            <>
              {tour.view > 1 && <button className="btn btn-quiet" onClick={onBack}>{s.back}</button>}
              {reviewing && <button className="btn btn-primary" data-primary onClick={onCurrent}>{s.current}</button>}
              {!reviewing && step?.kind === "info" && tour.view < STEPS.length && (
                <button className="btn btn-primary" data-primary onClick={onNext}>{tour.view === 4 && !f2 ? s.openRequest : s.next}</button>
              )}
              {!reviewing && tour.view === STEPS.length && (
                <>
                  <button className="btn btn-primary" data-primary onClick={onContinue}>{s.continue}</button>
                  <button className="btn btn-quiet" onClick={onReturn}>{s.returnMine}</button>
                </>
              )}
            </>
          )}
        </div>
        {!tour.intro && (
          <div className="tour-foot">
            {!changed && <button className="btn btn-text" onClick={onRestart}>{s.restartShort}</button>}
            {(reviewing || tour.view < STEPS.length) && <button className="btn btn-text" onClick={onReturn}>{s.returnMine}</button>}
          </div>
        )}
      </motion.section>
    </div>
  );
}
