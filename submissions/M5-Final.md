# M5 — Final Submission: Sea Window

## 1. Published app and access

**https://sea-window.up.railway.app**

- **No login.** Every visitor automatically gets their own demo session. **New demo session** starts a fresh one; nobody else's session is reset.
- **Direct links:**
  - **Bookings:** https://sea-window.up.railway.app
  - **Disruptions & recovery:** https://sea-window.up.railway.app/?view=f2 → **Load the disruption example (new session)**
  - **Additional departure:** https://sea-window.up.railway.app/?view=f3 → **Load the additional-departure example (new session)**
- **Language:** English and Arabic (right-to-left), switched in the top bar. **Guided tour** walks through Bookings and recovery.
- **Release:** Railway deployment `02ba0a6c-5d75-422d-9327-3fa612499d22` (28 Nov 2026).
- **Data:** fictional demo data for one planning day. It is not KGOC data, and schedules are planning outputs, not voyage authorization.

## 2. Before and after (user workflow)

- **Before:** the coordinator matches passenger requests to boat seats by hand, re-plans by hand after a boat or weather disruption, and rarely records why a group waited.
- **After:** Sea Window checks every booking, recovery and additional departure against capacity, boat availability, overlaps, restrictions and deadlines, and shows the reason for each decision.
  - Waiting groups stay visible.
  - Nothing changes until the coordinator approves a checked proposal.
  - No time, fuel or emissions saving is claimed.

## 3. Features

| Feature | Tab | Evidence |
|---|---|---|
| **F1** Booking and Waitlist Allocation | Bookings | [M2-F1.md](M2-F1.md) |
| **F2** Disruption Recovery | Disruptions & recovery | [M3-F2.md](M3-F2.md) and [M5-F2-changes-since-M3.md](M5-F2-changes-since-M3.md) |
| **F3** Unserved Demand Resolution (with boat comparison) | Additional departure | [M4-F3.md](M4-F3.md) |

**Changes since the milestone submissions:**
- **F2:** specific reasons for unresolved bookings; clear boat-minute figures (recovery, cancelled, net); removing a disruption reopens the departures it cancelled if they pass every check again.
- **All time fields:** "9:00" asks morning or evening, and "9 pm" or "9 م" becomes 21:00.
- **F3:** boat comparison before approval, and departure-time guidance (the valid window, plus too early, too late, overlap, restriction, deadline and ready-time messages).

## 4. README

[README.md](../README.md) covers:
- the app name, problem, features and how to use them;
- setup and environment variables;
- known limitations.

## 5. Source code

- **Repository (public):** https://github.com/Abdaluh-alotiby/sea-window. It has a detailed commit history, one commit per area: rules engine, F2, F3, API, tests, frontend, the n8n workflow, and documentation.
- **ZIP:** `submissions/sea-window-source.zip`. It contains the `backend/` (FastAPI), `frontend/` (React and Vite), `n8n/` workflow file, `Dockerfile`, `railway.json`, `README.md` and `submissions/`.
- **Excluded:** `node_modules/`, `.venv/`, build output and any `.env` file. The source contains **no secrets**; all credentials come from environment variables set in Railway or n8n.

## 6. Verification

- **Live checks against the deployed app and its MongoDB** (release `383063a7…`, the last full run):

  | Check | Result |
  |---|---|
  | F1 | 34/34 |
  | F2 scenario A–I | 8/8 |
  | F3 F3-01 to F3-08 | 15/15 |
  | F3 boat comparison | 14/14 |

- **Automated tests:** 39 passed, 4 skipped (those need a local MongoDB).
- **Screens:** English and Arabic, desktop and 390px phone width, checked in the live app.
- **Final release:** `02ba0a6c` adds only the F3 departure-time guidance and the inactive AI code. Its health check reports database ok and AI off. The full live checks were **not rerun on this release**, because there was no time.

## 7. AI bonus status

The AI request assistant is **not enabled** in this release; the panel is hidden while AI is off.
- **Built:** the backend → n8n (HTTPS, shared-secret header) → OpenAI → inbound callback, with an editable draft and human confirmation.
- **Not done:** it hasn't been tested end to end, so it isn't claimed for the bonus.
- **No effect on the core features:** F1, F2 and F3 work fully without AI.

## 8. Known limitations

- **F2:** bounded recovery search, not a full-day optimiser.
- **F3:** one proposed departure, or a boat comparison at one time; groups fill seats in queue order.
- **Scope:** one fictional day and one harbour. No authentication; demo actor names only.
- **Tours:** the Additional departure tab has no guided tour.
