"""Live F1 -> F2 integration scenario A-I against a deployed Sea Window (creates a new demo session)."""
import sys, uuid
import httpx

c = httpx.Client(base_url=sys.argv[1] if len(sys.argv) > 1 else "https://sea-window.up.railway.app", timeout=30)
ok = []


def post(sid, path, rev, **b):
    r = c.post(f"/api/sessions/{sid}{path}", json={"expected_revision": rev, "idempotency_key": uuid.uuid4().hex, **b})
    return r.status_code, r.json()


def chk(n, cond):
    ok.append(cond); print(("PASS " if cond else "FAIL ") + n)


def req(label, dest, pax, ready, deadline):
    return {"label": label, "origin": "Harbour", "destination": dest, "date": "2026-11-28", "passengers": pax,
            "ready": ready, "deadline": deadline, "priority": "normal"}


v = c.post("/api/sessions").json(); sid = v["session_id"]
_, b = post(sid, "/requests", v["revision"], confirm=True, request=req("Pump repair crew", "North", 3, "09:00", "11:30")); v = b["view"]
_, b = post(sid, "/reservations", v["revision"], request_id="R-105", trip_id="T-1"); v = b["view"]
chk("B: R-105 on T-1, 11/12", [t["occupied"] for t in v["trips"] if t["id"] == "T-1"] == [11])
_, b = post(sid, "/disruptions", v["revision"], kind="boat_unavailable", target="B", start="09:00", end="09:30", reason="Pump fault"); v = b["view"]
_, b = post(sid, "/proposals", v["revision"]); v = b["view"]; p1 = v["proposals"][0]; t = p1["new_trips"][0]
chk("D: P-1 recovers R-101, R-102, R-105 on B 09:30/09:45/10:15/11:00",
    {x["request_id"] for x in p1["changes"]} == {"R-101", "R-102", "R-105"} and (t["board"], t["depart"], t["arrive"], t["return"]) == (570, 585, 615, 660) and not p1["unresolved"])
m = p1["metrics"]
chk("D: recovery 90, cancelled 90, net 0", (m["added_boat_minutes"], m["removed_boat_minutes"], m["net_boat_minutes"]) == (90, 90, 0))
_, b = post(sid, "/requests", v["revision"], confirm=True, request=req("Afternoon survey pair", "South", 2, "14:30", "16:30")); v = b["view"]
_, b = post(sid, "/reservations", v["revision"], request_id=b["result"]["request_id"], trip_id="T-3"); v = b["view"]
chk("E/F: P-1 outdated", v["proposals"][0]["outdated"])
code, b = post(sid, f"/proposals/{p1['id']}/approve", v["revision"]); chk("F: P-1 approval refused (409)", code == 409); v = b["view"]
_, b = post(sid, "/proposals", v["revision"]); v = b["view"]; p2 = v["proposals"][0]
code, b = post(sid, f"/proposals/{p2['id']}/approve", v["revision"]); v = b["view"]
tr = {t["id"]: t for t in v["trips"]}
chk("G: v2, T-6 11/12, T-1 cancelled, South on T-3", code == 200 and v["plan_versions"][0]["version"] == 2
    and tr["T-6"]["occupied"] == 11 and tr["T-1"]["booking_status"] == "cancelled" and tr["T-3"]["occupied"] == 2)
_, b = post(sid, "/disruptions", v["revision"], kind="boat_unavailable", target="B", start="09:30", end="12:00", reason="Repair extended"); v = b["view"]
_, b = post(sid, "/proposals", v["revision"]); v = b["view"]; p3 = v["proposals"][0]
chk("H: 3 unresolved, each with probe reasons naming failed checks", len(p3["unresolved"]) == 3 and all(
    any(r["code"] == "probe_blocked" and r["params"]["issues"] for r in u["reasons"]) for u in p3["unresolved"]))
_, b = post(sid, f"/proposals/{p3['id']}/reject", v["revision"]); v = b["view"]
_, b = post(sid, "/disruptions/D-2/remove", v["revision"])
f = c.get(f"/api/sessions/{sid}").json(); props = {p["id"]: p for p in f["proposals"]}
chk("I: after refresh v2 unchanged, decisions, reasons and metrics persist",
    f["plan_versions"][0]["version"] == 2 and props[p2["id"]]["status"] == "approved" and props[p3["id"]]["status"] == "rejected"
    and props[p3["id"]]["unresolved"] == p3["unresolved"] and props[p3["id"]]["metrics"] == p3["metrics"]
    and not f["affected"] and [t["occupied"] for t in f["trips"] if t["id"] == "T-6"] == [11])
print(f"{sum(ok)}/{len(ok)} scenario checks; session {sid}")
