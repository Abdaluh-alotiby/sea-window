"""Live acceptance for the F3 boat comparison (A-G). Each part uses a new demo session."""
import sys, uuid
from concurrent.futures import ThreadPoolExecutor
import httpx

c = httpx.Client(base_url=sys.argv[1] if len(sys.argv) > 1 else "https://sea-window.up.railway.app", timeout=30)
ok = []
def chk(n, cond): ok.append(bool(cond)); print(("PASS " if cond else "FAIL ") + n)
def new(): return c.post("/api/sessions", json={"scenario": "f3-additional"}).json()
def post(sid, path, rev, **b):
    r = c.post(f"/api/sessions/{sid}{path}", json={"expected_revision": rev, "idempotency_key": uuid.uuid4().hex, **b})
    return r.status_code, r.json()
def compare(sid, dest="North", dep="11:15"):
    return c.post(f"/api/sessions/{sid}/trip-compare", json={"destination": dest, "depart": dep}).json()["comparison"]

# A-C
v = new(); sid = v["session_id"]
cm = compare(sid); rows = {r["boat"]: r for r in cm["rows"]}; a, b = rows["A"], rows["B"]
after = c.get(f"/api/sessions/{sid}").json()
chk("A-C comparison is read-only (revision, trips, proposals unchanged)", after["revision"] == v["revision"] and after["trips"] == v["trips"] and not after["trip_proposals"])
chk("C Boat B: W-201+W-202, 10 pax, 2 free, 3 North still waiting", [g["request_id"] for g in b["selected"]] == ["W-201", "W-202"] and (b["passengers"], b["free"], b["remaining"]) == (10, 2, 3))
chk("C Boat A: W-201+W-202+W-203, 13 pax, 3 free, 0 North waiting", [g["request_id"] for g in a["selected"]] == ["W-201", "W-202", "W-203"] and (a["passengers"], a["free"], a["remaining"]) == (13, 3, 0))
chk("C both: board 11:00, arrive 11:45, return 12:30, 90 boat min", all((r["trip"]["board"], r["trip"]["arrive"], r["trip"]["return"], r["boat_minutes"]) == (660, 705, 750, 90) for r in (a, b)))
chk("C W-204 directed to existing T-2, not counted", [(x["request_id"], x["trips"]) for x in cm["existing"]] == [("W-204", ["T-2"])] and cm["destination_demand"] == 13)
chk("C only Boat A marked 'serves more'", a["serves_most"] and not b["serves_most"])
# D-E
code, res = post(sid, "/trip-proposals", v["revision"], boat="A", destination="North", depart="11:15", expected_input_revision=cm["input_revision"])
p = res["view"]["trip_proposals"][0]; rev = res["view"]["revision"]
chk("D review Boat A -> normal pending proposal, nothing reserved", code == 200 and p["status"] == "pending" and p["boat"] == "A" and len(p["selected"]) == 3
    and all(r["allocation"] == "waiting" for r in res["view"]["requests"] if r["id"] in ("W-201", "W-202", "W-203")))
with ThreadPoolExecutor(2) as ex:
    codes = sorted(ex.map(lambda _: post(sid, f"/trip-proposals/{p['id']}/approve", rev)[0], range(2)))
f = c.get(f"/api/sessions/{sid}").json()
add = [t for t in f["trips"] if t.get("source") == "additional"]
base = [(t["id"], t["boat"], t["board"], t["occupied"]) for t in f["trips"] if t["id"] in ("T-1", "T-2")]
chk(f"E concurrent approvals {codes} -> one departure with 3 reservations", codes == [200, 409] and len(add) == 1 and len(add[0]["reservations"]) == 3 and add[0]["boat"] == "A")
chk("E existing trips unchanged, plan v2, persisted after refresh", base == [("T-1", "A", 750, 5), ("T-2", "A", 855, 0)] and f["plan_versions"][0]["version"] == 2 and f["trip_proposals"][0]["status"] == "approved")
# F
v = new(); sid = v["session_id"]
cm = compare(sid, dep="12:15"); rows = {r["boat"]: r for r in cm["rows"]}
chk("F 12:15: A blocked by overlap with T-1, B by availability; none highlighted",
    not rows["A"]["feasible"] and any(i["code"] == "boat_overlap" and i["params"]["other"] == "T-1" for i in rows["A"]["trip_issues"])
    and not rows["B"]["feasible"] and any(i["code"] == "outside_availability" for i in rows["B"]["trip_issues"]) and not any(r["serves_most"] for r in rows.values()))
code, res = post(sid, "/trip-proposals", v["revision"], boat="A", destination="North", depart="12:15", expected_input_revision=cm["input_revision"])
p = res["view"]["trip_proposals"][0]
code2, res2 = post(sid, f"/trip-proposals/{p['id']}/approve", res["view"]["revision"])
chk("F blocked option cannot be approved (409), no trip added", code2 == 409 and len(res2["view"]["trips"]) == 2)
# G: F1 booking after comparing + review
v = new(); sid = v["session_id"]
cm = compare(sid)
code, res = post(sid, "/trip-proposals", v["revision"], boat="A", destination="North", depart="11:15", expected_input_revision=cm["input_revision"]); v = res["view"]; pid = v["trip_proposals"][0]["id"]
code, res = post(sid, "/reservations", v["revision"], request_id="W-204", trip_id="T-2"); v = res["view"]
code1, res1 = post(sid, "/trip-proposals", v["revision"], boat="B", destination="North", depart="11:15", expected_input_revision=cm["input_revision"])
code2, res2 = post(sid, f"/trip-proposals/{pid}/approve", res1["view"]["revision"])
chk("G F1 booking -> review from old comparison refused (409 comparison_outdated)", code1 == 409 and res1["error"]["code"] == "comparison_outdated")
chk("G F1 booking -> pending proposal outdated, approval refused, no partial write", code2 == 409 and res2["error"]["code"] == "proposal_outdated" and not [t for t in res2["view"]["trips"] if t.get("source") == "additional"])
# G: F2 disruption after review
v = new(); sid = v["session_id"]
cm = compare(sid)
code, res = post(sid, "/trip-proposals", v["revision"], boat="A", destination="North", depart="11:15", expected_input_revision=cm["input_revision"]); v = res["view"]; pid = v["trip_proposals"][0]["id"]
code, res = post(sid, "/disruptions", v["revision"], kind="boat_unavailable", target="B", start="11:00", end="11:30", reason="Test"); v = res["view"]
code2, res2 = post(sid, f"/trip-proposals/{pid}/approve", v["revision"])
chk("G F2 disruption -> proposal outdated, approval refused", v["trip_proposals"][0]["outdated"] and code2 == 409)
print(f"{sum(ok)}/{len(ok)} comparison acceptance checks passed")
