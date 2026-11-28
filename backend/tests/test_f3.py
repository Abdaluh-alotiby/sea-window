"""F3 Unserved Demand Resolution: acceptance tests F3-01..F3-08 and validator fault injection."""
import copy

import pytest

from app import additional as ad
from app import domain as d
from app.store import (DomainError, hm, op_approve_trip_proposal, op_assess_trip, op_cancel_demand,
                       op_reject_trip_proposal, op_save_boat, seed_f3_state)


def fresh():
    return seed_f3_state()


def assess(s, boat="B", dest="North", dep="11:15"):
    pid = op_assess_trip(s, boat, dest, hm(dep))["proposal_id"]
    return d.find(s["trip_proposals"], pid)


def reasons_for(p, rid):
    return {r["code"]: r["params"] for u in p["unselected"] if u["request_id"] == rid for r in u["reasons"]}


def test_f3_01_worked_example():
    s = fresh()
    p = assess(s)
    t = p["trip"]
    assert (t["board"], t["depart"], t["arrive"], t["unload_end"], t["return"]) == tuple(
        hm(x) for x in ("11:00", "11:15", "11:45", "12:00", "12:30"))
    assert not p["trip_issues"]
    assert [x["request_id"] for x in p["selected"]] == ["W-201", "W-202"]
    m = p["metrics"]
    assert (m["passengers"], m["occupied"], m["free"], m["utilization"]) == (10, 10, 2, 83.3)
    assert (m["added_trips"], m["added_boat_minutes"], m["added_travel_minutes"]) == (1, 90, 60)
    assert reasons_for(p, "W-203")["group_too_large"] == {"needed": 3, "free": 2}
    # A proposal reserves nothing: all three groups are still waiting.
    assert all(d.active_reservation_for(s, r) is None for r in ("W-201", "W-202", "W-203"))


def test_f3_02_existing_departure_goes_to_f1():
    s = fresh()
    p = assess(s)
    assert reasons_for(p, "W-204")["existing_departure"] == {"trips": ["T-2"]}
    assert "W-204" not in [x["request_id"] for x in p["selected"]]
    assert next(x for x in ad.demand_overview(s) if x["request_id"] == "W-204")["existing"] == ["T-2"]


def test_f3_03_availability_and_overlap_make_proposal_invalid():
    s = fresh()
    op_save_boat(s, "B", 12, hm("11:00"), hm("12:15"))
    p = assess(s)
    assert [i["code"] for i in p["trip_issues"]] == ["outside_availability"] and not p["selected"]
    with pytest.raises(DomainError) as e:
        op_approve_trip_proposal(s, p["id"])
    assert e.value.code == "proposal_invalid"
    s = fresh()
    before = copy.deepcopy((s["trips"], s["reservations"]))
    p = assess(s, boat="A", dep="12:15")
    assert {i["code"]: i["params"]["other"] for i in p["trip_issues"]} == {"boat_overlap": "T-1"}
    with pytest.raises(DomainError):
        op_approve_trip_proposal(s, p["id"])
    assert (s["trips"], s["reservations"]) == before


def test_f3_04_deadline_and_cutoff():
    s = fresh()
    p = assess(s, dep="11:45")
    assert not p["selected"] and p["metrics"]["added_trips"] == 0
    for rid in ("W-201", "W-202", "W-203"):
        assert reasons_for(p, rid)["misses_deadline"] == {"arrive": hm("12:15"), "deadline": hm("12:00")}
    with pytest.raises(DomainError):
        op_approve_trip_proposal(s, p["id"])
    s = fresh()
    s["boats"]["B"]["available_from"] = hm("09:00")
    p = assess(s, dep="10:10")                     # boards 09:55, before the 10:00 clock
    assert "booking_closed" in [i["code"] for i in p["trip_issues"]] and not p["selected"]


def test_f3_05_repeat_approval_creates_one_trip():
    s = fresh()
    p = assess(s)
    first = op_approve_trip_proposal(s, p["id"])
    again = op_approve_trip_proposal(s, p["id"])
    assert again["noop"] and again["trip_id"] == first["trip_id"] and again["reservations"] == first["reservations"]
    assert len([t for t in s["trips"] if t.get("source") == "additional"]) == 1
    assert len(d.active_reservations(s, first["trip_id"])) == 2


def test_f3_06_stale_or_changed_input_blocks_approval():
    s = fresh()
    p = assess(s)
    op_cancel_demand(s, "W-202")
    s["input_revision"] += 1                       # what SessionStore.mutate does for every input change
    with pytest.raises(DomainError) as e:
        op_approve_trip_proposal(s, p["id"])
    assert e.value.code == "proposal_outdated"
    s["input_revision"] = p["source_input_revision"]   # even if the revision check were bypassed...
    assert "request_not_waiting" in [i["code"] for i in ad.validate(s, p)]   # ...the validator still catches it
    assert not [t for t in s["trips"] if t.get("source") == "additional"]


def test_f3_07_reject_keeps_demand_waiting():
    s = fresh()
    p = assess(s)
    op_reject_trip_proposal(s, p["id"])
    assert p["status"] == "rejected" and not [t for t in s["trips"] if t.get("source") == "additional"]
    assert [x["id"] for x in ad.waiting_requests(s)] == ["W-201", "W-202", "W-203", "W-204"]


def test_f3_08_approval_keeps_baseline_and_reserves_atomically():
    s = fresh()
    baseline = copy.deepcopy((s["trips"], s["reservations"]))
    p = assess(s)
    out = op_approve_trip_proposal(s, p["id"])
    assert s["trips"][:2] == baseline[0] and s["reservations"][:1] == baseline[1]
    new = d.find(s["trips"], out["trip_id"])
    assert (new["boat"], new["board"], new["return"]) == ("B", hm("11:00"), hm("12:30"))
    assert {r["request_id"] for r in d.active_reservations(s, new["id"])} == {"W-201", "W-202"}
    assert [x["id"] for x in ad.waiting_requests(s)] == ["W-203", "W-204"]
    assert s["plan_versions"][-1]["proposal_id"] == p["id"]


def test_validator_catches_injected_faults():
    s = fresh()
    p = assess(s)
    bad = copy.deepcopy(p)
    bad["selected"].append(dict(bad["selected"][0]))                         # duplicate allocation
    bad["selected"].append({"request_id": "W-203", "passengers": 3})       # overcapacity (13 > 12)
    bad["trip"]["arrive"] += 5                                              # wrong derived time
    codes = {i["code"] for i in ad.validate(s, bad)}
    assert {"duplicate_allocation", "over_capacity", "time_arithmetic"} <= codes
    assert ad.validate(s, p) == []


# ---------------------------------------------------------------- boat comparison (read-only)

def test_compare_boats_worked_example_is_read_only():
    s = fresh()
    before = copy.deepcopy(s)
    c = ad.compare(s, "North", hm("11:15"))
    assert s == before                                    # nothing created, reserved or approved
    rows = {r["boat"]: r for r in c["rows"]}
    a, b = rows["A"], rows["B"]
    assert [g["request_id"] for g in b["selected"]] == ["W-201", "W-202"]
    assert (b["passengers"], b["free"], b["remaining"]) == (10, 2, 3)
    assert [g["request_id"] for g in a["selected"]] == ["W-201", "W-202", "W-203"]
    assert (a["passengers"], a["free"], a["remaining"]) == (13, 3, 0)
    for r in (a, b):
        assert (r["trip"]["board"], r["trip"]["arrive"], r["trip"]["return"], r["boat_minutes"]) == (660, 705, 750, 90)
    assert a["serves_most"] and not b["serves_most"]
    assert [(x["request_id"], x["trips"]) for x in c["existing"]] == [("W-204", ["T-2"])]
    assert c["destination_demand"] == 13                  # W-204 (existing T-2) is not counted as unmet demand
    assert [u["request_id"] for u in b["skipped"]] == ["W-203"]


def test_compare_blocked_options_explain_and_are_not_highlighted():
    s = fresh()
    rows = {r["boat"]: r for r in ad.compare(s, "North", hm("12:15"))["rows"]}
    assert not rows["A"]["feasible"] and "boat_overlap" in [i["code"] for i in rows["A"]["trip_issues"]]
    assert not rows["B"]["feasible"] and "outside_availability" in [i["code"] for i in rows["B"]["trip_issues"]]
    assert not any(r["serves_most"] for r in rows.values())


def test_review_from_stale_comparison_is_refused():
    s = fresh()
    seen = s["input_revision"]
    s["input_revision"] += 1                              # e.g. an F1 booking or F2 disruption after comparing
    with pytest.raises(DomainError) as e:
        op_assess_trip(s, "A", "North", hm("11:15"), expected_input_revision=seen)
    assert e.value.code == "comparison_outdated" and not s["trip_proposals"]


def test_review_boat_a_then_approve_reserves_three_groups_once():
    s = fresh()
    pid = op_assess_trip(s, "A", "North", hm("11:15"), expected_input_revision=s["input_revision"])["proposal_id"]
    out = op_approve_trip_proposal(s, pid)
    again = op_approve_trip_proposal(s, pid)
    assert again["noop"] and again["trip_id"] == out["trip_id"]
    assert {r["request_id"] for r in d.active_reservations(s, out["trip_id"])} == {"W-201", "W-202", "W-203"}
    assert [t["id"] for t in s["trips"]].count(out["trip_id"]) == 1
