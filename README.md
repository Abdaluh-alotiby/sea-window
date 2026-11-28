# Sea Window — Smarter Offshore Transport Planning

Sea Window helps a harbour marine coordinator use existing boat departures well, keep waiting passenger groups visible with a reason, and offer released seats to the right group. Every booking is checked against capacity, vessel availability, operating restrictions, the booking cutoff and the group's time window before it is saved.

**Current release: Phase 3 — F1 Booking and Waitlist Allocation, F2 Disruption Recovery and F3 Unserved Demand Resolution.** Live: https://sea-window.up.railway.app · Evidence: [M2-F1](submissions/M2-F1.md), [M3-F2](submissions/M3-F2.md), [M4-F3](submissions/M4-F3.md). The AI request assistant (separate bonus) is not built yet and is not shown in the app.

> All data is fictional demo data for one planning day (28 November 2026). It is not KGOC operating data. Schedules are planning outputs, not voyage authorization; the vessel master's judgement and operational authorization remain separate.

## Problem

Coordinators balance passenger requests, limited boat seats, changing availability and operating restrictions. When requests and schedules are handled separately, a boat can leave with empty seats while another team waits, and the reason a group was not booked is often not written down. (Problem hypothesis to validate with operations staff, not a measured KGOC finding.)

## F1 — Booking and Waitlist Allocation

**Input:** coordinator-offered departures (boat, destination, boarding time), confirmed passenger requests (destination, passengers, ready time, latest arrival, priority), and cancellations.

**Output:** a confirmed reservation for the whole group on a compatible departure, or a waiting-list entry with the specific reason (for example "needs 6 seats, 4 free" or "arrives 15:55, after the 15:30 deadline"). When seats are released, eligible waiting groups are offered to the coordinator, who confirms; the server rechecks everything before reserving.

What F1 checks, every time:

- destination and planning date match;
- group is ready by boarding, and the boat arrives at the platform by the latest arrival;
- the departure itself is valid: derived times, boat availability for boarding-to-return, no overlapping trips for the same boat, no operating restriction over departure-to-return;
- booking cutoff: boarding must be strictly after the demo clock;
- the whole group fits the free seats (groups are never split);
- the request has no other active reservation.

Release vs. cancel: **Release seats, keep request** returns the group to the waiting list (it keeps its original place in line). **Cancel request** removes the demand. Neither is allowed after the trip's booking cutoff; that is reported as an operational exception.

Waiting-list policy (demo policy, not an official rule): explicit priority, then confirmation time, then request ID; only whole groups that fit are offered, and a higher-ranked group that does not fit is shown as skipped with its reason.

## F2 — Disruption Recovery

Open **Disruptions & recovery** (`/?view=f2`) and press **Load the disruption example (new session)**.
1. **Record a disruption:** a boat outage or an operating restriction.
2. **See the effect:** the app lists the bookings it breaks.
3. **Generate a recovery proposal.** It shows what each affected booking would change to, unresolved groups with the specific checks that failed, and boat-time figures (recovery, cancelled, net).
4. **Approve or reject it.** Approval is stale-checked and atomic, and creates a new plan version.

Removing a disruption marks pending proposals as outdated, and reopens the departures it cancelled if they pass every check again.

## F3 — Unserved Demand Resolution

Open **Additional departure** (`/?view=f3`) and press **Load the additional-departure example (new session)**.
- **Waiting groups:** the app lists them. A group that an existing departure can take is sent back to Bookings.
- **Proposing a departure:** choose a boat, destination and departure time. The app shows the valid window and explains any time that won't work.
- **Choosing a boat:** **Compare boats** assesses every boat at that time and changes nothing. **Review this option** or **Assess this departure** opens a proposal with the selected whole groups, unselected groups with reasons, the timeline and the added boat time.
- **Approval:** **Approve and create departure** creates the departure and its reservations in one atomic step. It is refused for an outdated or invalid proposal, and never creates duplicates.

## AI request assistant (optional bonus, off by default)

When enabled, a **Draft a request from a message (AI)** panel appears in Bookings:
1. The backend sends the message over HTTPS to an n8n workflow (`n8n/sea-window-ai-draft.json`), with a shared-secret header.
2. n8n calls OpenAI using the credential stored in n8n, then posts the draft back to `/api/ai/callback` with the same header.
3. The app checks the draft and opens it in the normal request form. A person must confirm it, and AI never books anything.

It is enabled only when both `N8N_WEBHOOK_URL` and `AI_SHARED_SECRET` are set on the web service. In n8n, the shared secret goes in a Header Auth credential named "Sea Window shared secret", with the header `X-Sea-Window-Token`. F1, F2 and F3 work fully without it.

## How to use

1. Open the app. A new demo session is created (its ID is in the URL; the selected request is added as `&request=…`).
2. **Passenger requests** is the working queue: filters *Needs attention*, *Reserved*, *Drafts*, *Cancelled*, *All*. *Needs attention* is in waiting-list order (priority, then confirmation time); an optional display sort never changes how seats are offered.
3. Select a request: the panel beside the queue (a focused view on phones) shows every departure to its destination with boarding, arrival, free seats now and after this booking, and either **Confirm reservation: R-… on T-…** or the concrete reasons it cannot be booked.
4. When seats are released, a notice names the waiting group that now fits; **Review** opens it.
5. **New passenger request** opens a dialog. **Save draft** keeps an incomplete request as *Needs clarification*; **Complete draft** reopens it; **Confirm request** checks every required field on the server.
6. **Offered departures** are compact rows with one status (*Booking open*, *Booking closed*, *Booking blocked*); expand a row for its timeline, seat map and reservations. Seeded invalid departures sit under *Validation examples*.
7. **Guided tour** (جولة إرشادية) is an optional six-step walkthrough with a spotlight on each real control, run in a separate, freshly seeded practice session; it advances only after the backend confirms each action and offers **Return to my session** at any time. **عربي / English** switches language (or use `&lang=ar`). Session, revision and release are under **Diagnostics**.

## Architecture (FARM)

| Part | Technology | Notes |
|---|---|---|
| Frontend | React 19 + Vite 8 + Framer Motion 14 (state-change transitions; honours reduced motion) | Built to static files at image build time; served by FastAPI from the same origin (`/api` for the API). |
| Backend | FastAPI 0.165 on Python 3.13 | `app/domain.py` (pure rules and the independent validator), `app/store.py` (operations and persistence), `app/main.py` (API + SPA fallback). |
| Database | MongoDB (PyMongo 4.20) | One document per demo session holding the whole day state and a `revision` counter. |
| Hosting | Railway | One web service built from `Dockerfile`, plus a private MongoDB service with a persistent volume. Healthcheck: `/api/health` (pings the database). |

### Consistency

Every write sends the revision it read and a fresh idempotency key. The server rechecks the rules on the current state and writes with a filter on the expected revision (single-document atomic update). If another change landed first, the write matches nothing and the API returns `409 stale_revision` with the current state. Repeating an action with the same key returns the stored result; repeating a reservation for a group that already holds those seats returns the existing reservation. No sequence of multi-document writes is relied on.

### API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | readiness (database ping) |
| POST | `/api/sessions` | create a seeded demo session |
| GET | `/api/sessions/{id}` | full view: trips, requests with reasons, offers, audit |
| POST | `/api/sessions/{id}/requests` | create a request (draft or confirmed) |
| PUT | `/api/sessions/{id}/requests/{rid}` | edit an unreserved request (returns it to draft) |
| POST | `/api/sessions/{id}/requests/{rid}/confirm` | confirm a draft |
| POST | `/api/sessions/{id}/reservations` | reserve a whole group on a trip |
| POST | `/api/sessions/{id}/requests/{rid}/release` | release seats, keep demand |
| POST | `/api/sessions/{id}/requests/{rid}/cancel` | cancel demand (releases seats) |
| POST | `/api/sessions/{id}/trips` | add an offered departure (validated) |
| POST | `/api/sessions/{id}/clock` | move the demo clock forward |

## Run locally

Requirements: Python 3.13, Node 24, a MongoDB server.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
$env:MONGODB_URI = "mongodb://localhost:27017"
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

```powershell
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173 (Vite proxies `/api` to port 8000). For a production-style run, `npm run build` and open http://localhost:8000.

Tests:

```powershell
cd backend
.venv\Scripts\python -m pytest -q
.venv\Scripts\python tests\live_check.py http://localhost:8000
```

## Environment variables

| Name | Where | Purpose |
|---|---|---|
| `MONGODB_URI` | web service | MongoDB connection string. On Railway, set it to a reference to the MongoDB service's `MONGO_URL` variable. Never commit it. |
| `MONGODB_DB` | web service (optional) | Database name, default `seawindow`. |
| `PORT` | supplied by Railway | Port the web process binds to on `0.0.0.0`. |
| `RAILWAY_GIT_COMMIT_SHA` / `APP_VERSION` | optional | Release identifier shown in the footer and `/api/health`. |

No secret is needed in the browser; nothing is read from browser build variables.

## Known limitations

- **F2:** the recovery search is bounded (a few candidate times per boat); it is not a full-day optimiser.
- **F3:** assesses one proposed departure, or compares boats at one time; groups fill seats in queue order, not optimal packing.
- **AI assistant:** off in the submitted release; it has not been tested end to end.

- One fictional day, one harbour, three destinations, two passenger boats. No cargo, multi-stop routes, GPS, live weather, notifications or passenger identities.
- Restrictions are seeded coordinator inputs; F1 does not edit them (F2 will).
- The demo actor name is not authentication. Anyone with a session URL can change that session.
- Offers are recommendations, not seat holds; a confirmation can fail if seats changed, and the updated state is shown.
- Drafts can be saved incomplete and completed later (same request ID). Editing a request that already holds seats requires releasing them first.
- The waiting-list order is a demo policy, not an official KGOC priority rule.
- `railway.json` (healthcheck and Dockerfile build) uses Railway's Config as Code, which Railway says keeps working until 2026-12-01; migrate it with `railway config migrate` before then.
