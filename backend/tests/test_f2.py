"""F2 regression: integration scenario F1 -> F2 (specific reasons, persistence, boat-minute metrics)."""
import copy

from app import domain as d
from app import recovery as rc
from app.store import (hm, op_add_disruption, op_approve_proposal, op_create_request, op_generate_proposal,
                       op_reject_proposal, op_remove_disruption, op_reserve, seed_state)


def scenario():
    s = seed_state()
    s.setdefault("input_revision", 1)
    req = {"label": "Pump repair crew", "origin": "Harbour", "destination": "North", "date": "2026-11-28",
           "passengers": 3, "ready": hm("09:00"), "deadline": hm("11:30"), "priority": "normal"}
    op_create_request(s, req, True, False)
    op_reserve(s, "R-105", "T-1")
    op_add_disruption(s, "boat_unavailable", "B", hm("09:00"), hm("09:30"), "Pump fault")
    return s


def test_shared_replacement_and_net_minutes():
    s = scenario()
    assert d.occupied_seats(s, "T-1") == 11
    p = rc.propose(s)
    assert {c["request_id"] for c in p["changes"]} == {"R-101", "R-102", "R-105"} and not p["unresolved"]
    t = p["new_trips"][0]
    assert (t["boat"], t["board"], t["depart"], t["arrive"], t["return"]) == ("B", hm("09:30"), hm("09:45"), hm("10:15"), hm("11:00"))
    m = p["metrics"]
    assert (m["added_boat_minutes"], m["removed_boat_minutes"], m["net_boat_minutes"]) == (90, 90, 0)


def test_unresolved_reasons_are_specific_and_persist():
    s = scenario()
    op_generate_proposal(s)
    op_approve_proposal(s, s["proposals"][-1]["id"])
    new_trip = [t for t in s["trips"] if t.get("source") == "recovery"][0]
    assert d.occupied_seats(s, new_trip["id"]) == 11 and d.find(s["trips"], "T-1")["status"] == "cancelled_disruption"
    op_add_disruption(s, "boat_unavailable", "B", hm("09:30"), hm("12:00"), "Repair extended")
    op_generate_proposal(s)
    p3 = copy.deepcopy(s["proposals"][-1])
    assert {u["request_id"] for u in p3["unresolved"]} == {"R-101", "R-102", "R-105"}
    for u in p3["unresolved"]:
        probes = [r for r in u["reasons"] if r["code"] == "probe_blocked"]
        assert probes and all(r["params"]["issues"] for r in probes)
        issue_codes = {i["code"] for r in probes for i in r["params"]["issues"]}
        assert issue_codes & {"outside_availability", "boat_unavailable", "boat_overlap"}
    op_reject_proposal(s, p3["id"])
    op_remove_disruption(s, "D-2")
    assert s["proposals"][-1]["status"] == "rejected" and s["proposals"][-1]["unresolved"] == p3["unresolved"]
    assert s["plan_versions"][-1]["version"] == 2 and d.occupied_seats(s, new_trip["id"]) == 11
    assert not rc.affected_commitments(s)


def test_removing_disruption_reopens_cancelled_departure():
    from app.store import seed_f2_state
    s = seed_f2_state()
    op_add_disruption(s, "boat_unavailable", "A", hm("08:45"), hm("11:00"), "Engine maintenance")
    op_generate_proposal(s)
    op_approve_proposal(s, s["proposals"][-1]["id"])
    assert d.find(s["trips"], "T-1")["status"] == "cancelled_disruption"
    out = op_remove_disruption(s, "D-1")
    assert out["reopened"] == ["T-1"] and not out["still_cancelled"]
    assert d.find(s["trips"], "T-1")["status"] == "offered" and not d.validate_trip(s, d.find(s["trips"], "T-1"))
    assert d.occupied_seats(s, "T-1") == 0                                   # approved plan is not undone
    assert d.active_reservation_for(s, "R-101")["trip_id"] == "T-2"


def test_removed_disruption_keeps_departure_cancelled_when_still_invalid():
    s = scenario()                                   # D-1: Boat B out 09:00-09:30
    op_generate_proposal(s)
    op_approve_proposal(s, s["proposals"][-1]["id"])
    op_add_disruption(s, "boat_unavailable", "B", hm("09:30"), hm("12:00"), "Repair extended")
    out = op_remove_disruption(s, "D-2")
    assert [x["trip_id"] for x in out["still_cancelled"]] == ["T-1"] and not out["reopened"]
    codes = {i["code"] for i in out["still_cancelled"][0]["issues"]}
    assert codes & {"boat_unavailable", "boat_overlap"}
    assert d.find(s["trips"], "T-1")["status"] == "cancelled_disruption"
