"""Live F3 checks (F3-01..F3-08) against a deployed Sea Window. Each check uses a new demo session."""
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx

c = httpx.Client(base_url=sys.argv[1] if len(sys.argv) > 1 else "https://sea-window.up.railway.app", timeout=30)
ok = []


def chk(name, cond):
    ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name)


def new():
    return c.post("/api/sessions", json={"scenario": "f3-additional"}).json()


def post(sid, path, rev, **b):
    r = c.post(f"/api/sessions/{sid}{path}", json={"expected_revision": rev, "idempotency_key": uuid.uuid4().hex, **b})
    return r.status_code, r.json()


def assess(v, boat="B", dest="North", dep="11:15"):
    code, b = post(v["session_id"], "/trip-proposals", v["revision"], boat=boat, destination=dest, depart=dep)
    return b["view"], b["view"]["trip_proposals"][0]


def unsel(p, rid):
    return {r["code"]: r["params"] for u in p["unselected"] if u["request_id"] == rid for r in u["reasons"]}


# F3-01 and F3-02
v = new(); sid = v["session_id"]
v, p = assess(v)
t, m = p["trip"], p["metrics"]
chk("F3-01 timeline 11:00/11:15/11:45/12:00/12:30", (t["board"], t["depart"], t["arrive"], t["unload_end"], t["return"]) == (660, 675, 705, 720, 750))
chk("F3-01 W-201 + W-202 selected, 10 pax, 2 free, 83.3%", [s["request_id"] for s in p["selected"]] == ["W-201", "W-202"]
    and (m["passengers"], m["free"], m["utilization"]) == (10, 2, 83.3))
chk("F3-01 1 added trip, 90 boat min, 60 travel min", (m["added_trips"], m["added_boat_minutes"], m["added_travel_minutes"]) == (1, 90, 60))
chk("F3-01 W-203 waits: needs 3, only 2 left", unsel(p, "W-203").get("group_too_large") == {"needed": 3, "free": 2})
chk("F3-01 nothing reserved before approval", all(r["allocation"] == "waiting" for r in v["requests"] if r["id"] in ("W-201", "W-202", "W-203")))
chk("F3-02 W-204 directed to existing T-2", unsel(p, "W-204").get("existing_departure") == {"trips": ["T-2"]}
    and next(x for x in v["demand"] if x["request_id"] == "W-204")["existing"] == ["T-2"])

# F3-05 concurrent and repeated approval, then F3-08
baseline = ([{k: t[k] for k in ("id", "boat", "board")} for t in v["trips"]], [r["id"] for t in v["trips"] for r in t["reservations"]])
rev = v["revision"]
with ThreadPoolExecutor(2) as ex:
    codes = list(ex.map(lambda _: post(sid, f"/trip-proposals/{p['id']}/approve", rev)[0], range(2)))
f = c.get(f"/api/sessions/{sid}").json()
code, b = post(sid, f"/trip-proposals/{p['id']}/approve", f["revision"])
f = c.get(f"/api/sessions/{sid}").json()
added = [t for t in f["trips"] if t.get("source") == "additional"]
chk(f"F3-05 two concurrent approvals {sorted(codes)} + a repeat -> exactly one trip, two reservations",
    sorted(codes) == [200, 409] and code == 200 and b["replayed"] and len(added) == 1 and len(added[0]["reservations"]) == 2)
chk("F3-08 baseline trips and reservations unchanged",
    [{k: t[k] for k in ("id", "boat", "board")} for t in f["trips"] if t["id"] in ("T-1", "T-2")] == baseline[0]
    and [r["id"] for t in f["trips"] if t["id"] in ("T-1", "T-2") for r in t["reservations"]] == baseline[1])
alloc = {r["id"]: r["allocation"] for r in f["requests"]}
chk("F3-08 W-201/W-202 reserved, W-203 still waiting, plan version 2",
    alloc["W-201"] == alloc["W-202"] == "reserved" and alloc["W-203"] == "waiting" and f["plan_versions"][0]["version"] == 2)

# F3-03 availability ends 12:15 / overlap with T-1
v = new(); sid = v["session_id"]
_, b = post(sid, "/boats", v["revision"], boat_id="B", seats=12, available_from="11:00", available_until="12:15"); v = b["view"]
v, p = assess(v)
code, _ = post(sid, f"/trip-proposals/{p['id']}/approve", v["revision"])
chk("F3-03 availability ends 12:15 -> outside_availability, approval refused", [i["code"] for i in p["trip_issues"]] == ["outside_availability"] and code == 409)
v = new(); sid = v["session_id"]
v, p = assess(v, boat="A", dep="12:15")
code, b = post(sid, f"/trip-proposals/{p['id']}/approve", v["revision"])
chk("F3-03 Boat A overlapping T-1 -> refused, no trip added", any(i["code"] == "boat_overlap" for i in p["trip_issues"]) and code == 409
    and len(b["view"]["trips"]) == 2)

# F3-04 deadline and cutoff
v = new(); sid = v["session_id"]
v, p = assess(v, dep="11:45")
code, _ = post(sid, f"/trip-proposals/{p['id']}/approve", v["revision"])
chk("F3-04 depart 11:45 -> arrives 12:15, all miss 12:00, nothing selected, refused",
    not p["selected"] and all("misses_deadline" in unsel(p, r) for r in ("W-201", "W-202", "W-203")) and code == 409)
v, p = assess(v, boat="A", dep="10:10")
chk("F3-04 boarding 09:55 at/before 10:00 clock -> booking_closed", "booking_closed" in [i["code"] for i in p["trip_issues"]] and not p["selected"])

# F3-06 stale: request cancelled after the proposal
v = new(); sid = v["session_id"]
v, p = assess(v)
_, b = post(sid, "/requests/W-202/cancel", v["revision"]); v = b["view"]
code, b = post(sid, f"/trip-proposals/{p['id']}/approve", v["revision"])
chk("F3-06 cancel after proposal -> outdated, approval 409, no partial write",
    b["view"]["trip_proposals"][0]["outdated"] and code == 409 and b["error"]["code"] == "proposal_outdated"
    and not [t for t in b["view"]["trips"] if t.get("source") == "additional"])

# F3-07 reject
v = new(); sid = v["session_id"]
v, p = assess(v)
code, b = post(sid, f"/trip-proposals/{p['id']}/reject", v["revision"])
f = c.get(f"/api/sessions/{sid}").json()
chk("F3-07 reject -> no trip, all four still waiting, persisted after refresh",
    code == 200 and f["trip_proposals"][0]["status"] == "rejected" and len(f["trips"]) == 2
    and sum(1 for r in f["requests"] if r["id"].startswith("W-") and r["allocation"] in ("waiting", "awaiting_selection")) == 4)

print(f"{sum(ok)}/{len(ok)} F3 live checks passed")
