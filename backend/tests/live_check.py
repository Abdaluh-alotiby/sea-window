"""End-to-end F1 check against a running Sea Window deployment (real API + real MongoDB).

Usage:  python tests/live_check.py https://<app-domain>
Prints one line per check and exits non-zero if any check fails. Creates fresh demo sessions only.
"""
import concurrent.futures as cf
import sys
import uuid

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
client = httpx.Client(base_url=BASE, timeout=30)
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}")


def post(sid, path, rev, key=None, **body):
    r = client.post(f"/api/sessions/{sid}{path}",
                    json={"expected_revision": rev, "idempotency_key": key or uuid.uuid4().hex, **body})
    return r.status_code, r.json()


def trip(view, tid):
    return next(t for t in view["trips"] if t["id"] == tid)


def req(view, rid):
    return next(r for r in view["requests"] if r["id"] == rid)


h = client.get("/api/health")
check("health endpoint reports database ok", h.status_code == 200 and h.json().get("database") == "ok", h.text)
spa = client.get("/some/frontend/route")
check("frontend route serves index.html", spa.status_code == 200 and "<div id=\"root\">" in spa.text)
api404 = client.get("/api/does-not-exist")
check("unknown /api route returns JSON 404, not index.html",
      api404.status_code == 404 and api404.headers["content-type"].startswith("application/json"))

# ---- required demonstration
v = client.post("/api/sessions").json()
sid = v["session_id"]
t1 = trip(v, "T-1")
check("seed: Boat B North T-1 has 12 seats, 8 occupied, 4 free",
      (t1["seats"], t1["occupied"], t1["free"]) == (12, 8, 4), f"{t1['occupied']}/{t1['seats']}")
r103 = req(v, "R-103")
check("six-person group R-103 waitlisted with reason 'needs 6, 4 free'",
      r103["allocation"] == "waiting" and r103["trip_reasons"][0]["reasons"][0] ==
      {"code": "not_enough_seats", "params": {"needed": 6, "free": 4}})

code, body = post(sid, "/requests/R-101/cancel", v["revision"])
v = body["view"]
t1 = trip(v, "T-1")
check("cancel four-person R-101: 4 occupied, 8 free", code == 200 and (t1["occupied"], t1["free"]) == (4, 8))
offer = next((o for o in v["offers"] if o["trip_id"] == "T-1"), None)
check("released capacity offered to R-103", offer is not None and offer["suggested"][0]["request_id"] == "R-103")

key = uuid.uuid4().hex
rev = v["revision"]
code, body = post(sid, "/reservations", rev, key, request_id="R-103", trip_id="T-1")
v = body["view"]
t1 = trip(v, "T-1")
check("confirm offer: 10 occupied, 2 free", code == 200 and (t1["occupied"], t1["free"]) == (10, 2))
code2, body2 = post(sid, "/reservations", rev, key, request_id="R-103", trip_id="T-1")
t1b = trip(body2["view"], "T-1")
check("repeat confirmation (same key) replays, no duplicate",
      code2 == 200 and body2["replayed"] and body2["result"] == body["result"] and t1b["occupied"] == 10)
code3, body3 = post(sid, "/reservations", body2["view"]["revision"], request_id="R-103", trip_id="T-1")
check("repeat confirmation (new key) returns existing reservation, no duplicate",
      code3 == 200 and body3["replayed"] and trip(body3["view"], "T-1")["occupied"] == 10)

fresh = client.get(f"/api/sessions/{sid}").json()
check("reload: saved state is the same (10/12, R-103 reserved, R-101 cancelled)",
      trip(fresh, "T-1")["occupied"] == 10 and req(fresh, "R-103")["allocation"] == "reserved"
      and req(fresh, "R-101")["allocation"] == "cancelled" and fresh["revision"] == body3["view"]["revision"])

# ---- incompatible destination / deadline
v = client.post("/api/sessions").json()
s2 = v["session_id"]
code, body = post(s2, "/reservations", v["revision"], request_id="R-104", trip_id="T-1")
check("incompatible destination rejected (South request on North trip)",
      code == 422 and body["error"]["code"] == "not_eligible"
      and body["error"]["params"]["reasons"][0]["code"] == "wrong_destination")
code, body = post(s2, "/reservations", v["revision"], request_id="R-104", trip_id="T-3")
check("deadline miss rejected (T-3 arrives 15:55 > 15:30)",
      code == 422 and any(r["code"] == "misses_deadline" for r in body["error"]["params"]["reasons"]))
check("waitlisted R-104 is never offered the North trip's free seats",
      all(x["request_id"] != "R-104" for o in v["offers"] for x in o["suggested"] + o["skipped"]))

# ---- invalid vessel availability / restriction / overlap
check("T-4 blocked: outside Boat B availability", [i["code"] for i in trip(v, "T-4")["issues"]] == ["outside_availability"])
check("T-5 blocked: East operating restriction", [i["code"] for i in trip(v, "T-5")["issues"]] == ["restriction"])
code, body = post(s2, "/trips", v["revision"], boat="B", destination="North", board="10:00")
check("overlapping departure rejected with reason", code == 422 and body["error"]["code"] == "invalid_trip"
      and body["error"]["params"]["issues"][0]["code"] == "boat_overlap")
code, body = post(s2, "/requests", v["revision"], confirm=True, request={
    "origin": "Harbour", "destination": "South", "date": "2026-11-28", "passengers": 3,
    "ready": "10:30", "deadline": "12:30", "priority": "normal"})
v = body["view"]
new_id = body["result"]["request_id"]
code, body = post(s2, "/reservations", v["revision"], request_id=new_id, trip_id="T-4")
check("booking on invalid-availability trip blocked", code == 422 and
      body["error"]["params"]["reasons"][0]["code"] == "trip_invalid")

# ---- stale update
code, body = post(s2, "/requests/R-102/release", v["revision"] - 1)
check("stale revision rejected with current view", code == 409 and body["error"]["code"] == "stale_revision"
      and "view" in body)

# ---- concurrency: many parallel attempts on the last 4 seats of T-1
v = client.post("/api/sessions").json()
s3 = v["session_id"]
for _ in range(2):
    code, body = post(s3, "/requests", v["revision"], confirm=True, request={
        "origin": "Harbour", "destination": "North", "date": "2026-11-28", "passengers": 4,
        "ready": "09:00", "deadline": "10:30", "priority": "normal"})
    v = body["view"]
ids = [r["id"] for r in v["requests"] if r["passengers"] == 4 and r["allocation"] == "awaiting_selection"]
rev = v["revision"]
with cf.ThreadPoolExecutor(max_workers=10) as pool:
    futures = [pool.submit(post, s3, "/reservations", rev, None, request_id=ids[i % 2], trip_id="T-1")
               for i in range(10)]
    codes = [f.result()[0] for f in futures]
final = client.get(f"/api/sessions/{s3}").json()
check("10 concurrent attempts on 4 free seats: exactly one succeeds, no overbooking",
      codes.count(200) == 1 and trip(final, "T-1")["occupied"] == 12 and trip(final, "T-1")["free"] == 0,
      f"status codes {sorted(codes)}")

# ---- session isolation
other = client.get(f"/api/sessions/{s2}").json()
check("other visitor sessions unaffected", trip(other, "T-1")["occupied"] == 8)

# ---- Phase 1 corrections: one booking status per trip
v = client.post("/api/sessions").json()
s4 = v["session_id"]
statuses = {t["id"]: t["booking_status"] for t in v["trips"]}
check("single booking status: T-1..T-3 open, T-4/T-5 blocked (never also 'open')",
      statuses == {"T-1": "open", "T-2": "open", "T-3": "open", "T-4": "blocked", "T-5": "blocked"}, str(statuses))
check("T-4/T-5 flagged as validation examples, operational trips not",
      [t["id"] for t in v["trips"] if t["validation_example"]] == ["T-4", "T-5"])

# ---- incomplete drafts
code, body = post(s4, "/requests", v["revision"], confirm=False, request={
    "label": "Survey team with a deliberately long name to test wrapping", "origin": "Harbour",
    "destination": "East", "date": None, "passengers": 3, "ready": None, "deadline": None, "priority": "high"})
v = body["view"]
did = body["result"]["request_id"] if code == 200 else None
dr = req(v, did) if did else {}
check("incomplete draft saved (no date/times) as Needs clarification",
      code == 200 and dr.get("allocation") == "needs_clarification" and dr.get("missing") == ["date", "ready", "deadline"],
      f"{code} {dr.get('allocation')} {dr.get('missing')}")
code, body = post(s4, "/requests", v["revision"], confirm=False, request={
    "origin": "Harbour", "destination": "East", "passengers": 0, "ready": "9am", "priority": "normal"})
fields = sorted(p["params"]["field"] for p in body.get("error", {}).get("params", {}).get("problems", []))
check("malformed values rejected even in a draft, per field", code == 422 and fields == ["passengers", "ready"], str(fields))
code, body = post(s4, "/reservations", v["revision"], request_id=did, trip_id="T-2")
check("unconfirmed draft cannot be booked", code == 422 and body["error"]["code"] == "request_not_confirmed")
code, body = post(s4, f"/requests/{did}/confirm", v["revision"])
missing = [p["params"]["field"] for p in body["error"]["params"].get("problems", []) if p["code"] == "missing_field"]
check("confirming an incomplete draft is refused by the backend, naming missing fields",
      code == 422 and missing == ["date", "ready", "deadline"], str(missing))
fresh = client.get(f"/api/sessions/{s4}").json()
check("draft persists after reload", req(fresh, did)["allocation"] == "needs_clarification")
n_before = len(fresh["requests"])
r = client.put(f"/api/sessions/{s4}/requests/{did}", json={
    "expected_revision": fresh["revision"], "idempotency_key": uuid.uuid4().hex, "confirm": True, "request": {
        "label": "Survey team", "origin": "Harbour", "destination": "East", "date": "2026-11-28",
        "passengers": 3, "ready": "09:45", "deadline": "11:00", "priority": "high"}})
v = r.json()["view"]
check("completing + confirming the same draft keeps its ID, no duplicate, becomes bookable",
      r.status_code == 200 and len(v["requests"]) == n_before and req(v, did)["status"] == "confirmed"
      and req(v, did)["eligible_trips"] == ["T-2"])
code, body = post(s4, "/reservations", v["revision"], request_id=did, trip_id="T-2")
check("completed draft books on T-2", code == 200 and trip(body["view"], "T-2")["occupied"] == 3)
v = body["view"]

# ---- booking cutoff: closed status, locked reservations, waiting demand still cancellable
code, body = post(s4, "/clock", v["revision"], clock="09:15")
v = body["view"]
t1 = trip(v, "T-1")
check("at the cutoff T-1 shows Booking closed and locked", t1["booking_status"] == "closed" and t1["locked"])
code, body = post(s4, "/requests/R-102/release", v["revision"])
check("release on a locked trip rejected by backend (operational exception)",
      code == 409 and body["error"]["code"] == "operational_exception_locked")
code, body = post(s4, "/requests/R-102/cancel", v["revision"])
check("cancel on a locked trip rejected by backend", code == 409 and body["error"]["code"] == "operational_exception_locked")
code, body = post(s4, "/requests/R-103/cancel", v["revision"])
check("unassigned waiting request can still be cancelled after its departure closed",
      code == 200 and req(body["view"], "R-103")["allocation"] == "cancelled")

print(f"\n{sum(results)}/{len(results)} checks passed against {BASE}")
sys.exit(0 if all(results) else 1)
