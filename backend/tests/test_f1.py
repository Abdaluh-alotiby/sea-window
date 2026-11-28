"""F1 acceptance tests. Pure-rule tests always run; API tests use a real MongoDB (MONGODB_URI)."""
import copy
import os
import threading
import uuid

import pytest
from pymongo import MongoClient

from app import domain as d
from app.store import DomainError, SessionStore, StaleState, hm, make_trip, op_add_trip, op_cancel_demand, \
    op_create_request, op_release_reservation, op_reserve, seed_state


def key():
    return uuid.uuid4().hex


def fields(**over):
    base = {"label": "", "origin": "Harbour", "destination": "North", "date": "2026-11-28", "passengers": 3,
            "ready": hm("09:00"), "deadline": hm("10:30"), "priority": "normal"}
    base.update(over)
    return base


def view_of(state, rid):
    return d.request_view(state, d.find(state["requests"], rid))


# ---------------------------------------------------------------- pure rules

def test_seed_timeline_and_occupancy():
    s = seed_state()
    t1 = d.find(s["trips"], "T-1")
    assert (t1["board"], t1["depart"], t1["arrive"], t1["unload_end"], t1["return"]) == \
        (hm("09:15"), hm("09:30"), hm("10:00"), hm("10:15"), hm("10:45"))
    assert d.occupied_seats(s, "T-1") == 8 and d.validate_trip(s, t1) == []


def test_f1_01_six_person_group_waitlisted_with_reason():
    s = seed_state()
    v = view_of(s, "R-103")
    assert v["allocation"] == "waiting"
    codes = [r["code"] for tr in v["trip_reasons"] for r in tr["reasons"]]
    assert codes == ["not_enough_seats"]
    assert v["trip_reasons"][0]["reasons"][0]["params"] == {"needed": 6, "free": 4}


def test_f1_02_release_then_accept_six():
    s = seed_state()
    op_cancel_demand(s, "R-101")
    assert d.occupied_seats(s, "T-1") == 4
    offer = next(o for o in d.offers(s) if o["trip_id"] == "T-1")
    assert offer["free"] == 8 and offer["suggested"] == [{"request_id": "R-103", "passengers": 6}]
    op_reserve(s, "R-103", "T-1")
    assert d.occupied_seats(s, "T-1") == 10
    assert d.find(s["requests"], "R-101")["status"] == "cancelled"


def test_f1_03_repeat_accept_is_idempotent():
    s = seed_state()
    op_cancel_demand(s, "R-101")
    op_reserve(s, "R-103", "T-1")
    again = op_reserve(s, "R-103", "T-1")
    assert again.get("noop") is True
    assert len([r for r in d.active_reservations(s) if r["request_id"] == "R-103"]) == 1


def test_f1_04_incompatible_destination_and_deadline_not_offered():
    s = seed_state()
    # R-104 (South, deadline 15:30): T-3 arrives 15:55; T-1 has seats but goes North.
    v = view_of(s, "R-104")
    assert v["allocation"] == "waiting"
    t3 = next(tr for tr in v["trip_reasons"] if tr["trip_id"] == "T-3")
    assert [r["code"] for r in t3["reasons"]] == ["misses_deadline"]
    for offer in d.offers(s):
        assert all(x["request_id"] != "R-104" for x in offer["suggested"] + offer["skipped"])
    with pytest.raises(DomainError) as exc:
        op_reserve(s, "R-104", "T-1")
    assert exc.value.code == "not_eligible"


def test_f1_05_invalid_vessel_availability_and_restriction_block_booking():
    s = seed_state()
    t4 = d.find(s["trips"], "T-4")
    assert [i["code"] for i in d.validate_trip(s, t4)] == ["outside_availability"]
    t5 = d.find(s["trips"], "T-5")
    assert [i["code"] for i in d.validate_trip(s, t5)] == ["restriction"]
    op_create_request(s, fields(destination="South", ready=hm("10:30"), deadline=hm("12:30")), True, False)
    with pytest.raises(DomainError) as exc:
        op_reserve(s, "R-105", "T-4")
    assert exc.value.code == "not_eligible"
    assert exc.value.params["reasons"][0]["code"] == "trip_invalid"


def test_f1_05_overlapping_trip_rejected():
    s = seed_state()
    with pytest.raises(DomainError) as exc:
        op_add_trip(s, "B", "North", hm("10:00"))   # B busy 09:15-10:45 on T-1
    issues = exc.value.params["issues"]
    assert {i["code"] for i in issues} == {"boat_overlap"} and "T-1" in {i["params"]["other"] for i in issues}


def test_restriction_half_open_boundary():
    s = seed_state()
    # East restriction [12:00, 14:00): a trip departing exactly 14:00 (boarding 13:45) passes.
    ok = make_trip("T-x", "A", "East", hm("13:45"))
    s2 = copy.deepcopy(s)
    s2["trips"] = [t for t in s2["trips"] if t["id"] != "T-5"]
    assert all(i["code"] != "restriction" for i in d.validate_trip(s2, ok))
    early = make_trip("T-y", "A", "East", hm("13:44"))
    assert any(i["code"] == "restriction" for i in d.validate_trip(s2, early))


def test_f1_06_release_keeps_demand_cancel_removes_it():
    s = seed_state()
    op_release_reservation(s, "R-102")
    assert d.find(s["requests"], "R-102")["status"] == "confirmed"
    assert view_of(s, "R-102")["allocation"] == "awaiting_selection"
    op_cancel_demand(s, "R-101")
    assert d.find(s["requests"], "R-101")["status"] == "cancelled"


def test_booking_cutoff_and_locked_release():
    s = seed_state()
    s["clock"] = hm("09:15")   # T-1 boards 09:15: locked at the cutoff (boarding must be after clock)
    op_create_request(s, fields(passengers=2), True, False)
    with pytest.raises(DomainError) as exc:
        op_reserve(s, "R-105", "T-1")
    assert any(r["code"] == "booking_closed" for r in exc.value.params["reasons"])
    with pytest.raises(DomainError) as exc:
        op_cancel_demand(s, "R-101")
    assert exc.value.code == "operational_exception_locked"


def test_whole_group_never_split_and_capacity_never_exceeded():
    s = seed_state()
    op_create_request(s, fields(passengers=5), True, False)
    with pytest.raises(DomainError):
        op_reserve(s, "R-105", "T-1")   # 5 > 4 free: no partial booking
    assert d.occupied_seats(s, "T-1") == 8


def test_valid_demand_preserved_and_warning_requires_ack():
    s = seed_state()
    op_create_request(s, fields(passengers=30), True, False)   # 30 is valid demand
    assert view_of(s, "R-105")["allocation"] == "waiting"
    with pytest.raises(DomainError) as exc:
        op_create_request(s, fields(ready=hm("09:40"), deadline=hm("10:00")), True, False)
    assert exc.value.code == "warning_ack_required"
    op_create_request(s, fields(ready=hm("09:40"), deadline=hm("10:00")), True, True)
    with pytest.raises(DomainError) as exc:
        op_create_request(s, fields(date="2026-11-29"), True, False)
    assert exc.value.params["problems"][0]["code"] == "outside_planning_day"


def test_validator_catches_injected_faults():
    s = seed_state()
    t1 = d.find(s["trips"], "T-1")
    t1["arrive"] += 5
    assert any(i["code"] == "time_arithmetic" for i in d.validate_trip(s, t1))
    t1["arrive"] -= 5
    s["reservations"].append({"id": "RES-x", "request_id": "R-103", "trip_id": "T-1", "passengers": 6,
                              "status": "active"})
    assert any(i["code"] == "over_capacity" for i in d.validate_trip(s, t1))


def test_waitlist_priority_order_and_skip_explanation():
    s = seed_state()
    op_create_request(s, fields(passengers=10, priority="high"), True, False)   # R-105 high, 10 pax
    op_cancel_demand(s, "R-101")                                              # 8 free on T-1
    offer = next(o for o in d.offers(s) if o["trip_id"] == "T-1")
    assert offer["skipped"][0]["request_id"] == "R-105"
    assert offer["skipped"][0]["reason"]["code"] == "group_too_large"
    assert offer["suggested"][0]["request_id"] == "R-103"


# ---------------------------------------------------------------- MongoDB-backed

def mongo_store():
    uri = os.environ.get("MONGODB_URI", "mongodb://localhost:27017")
    client = MongoClient(uri, serverSelectionTimeoutMS=1500)
    try:
        client.admin.command("ping")
    except Exception:
        pytest.skip("MongoDB not reachable")
    return SessionStore(client["seawindow_test"]["sessions"])


def test_stale_revision_rejected():
    st = mongo_store()
    doc = st.create_session()
    st.mutate(doc["_id"], doc["revision"], key(), "cancel_demand", "t", lambda s: op_cancel_demand(s, "R-101"))
    with pytest.raises(StaleState):
        st.mutate(doc["_id"], doc["revision"], key(), "cancel_demand", "t", lambda s: op_cancel_demand(s, "R-102"))


def test_concurrent_attempts_cannot_overbook():
    st = mongo_store()
    doc = st.create_session()
    sid = doc["_id"]
    # Two 4-person demands both want the last 4 seats on T-1, from the same read revision.
    r = st.mutate(sid, doc["revision"], key(), "create_request", "t",
                  lambda s: op_create_request(s, fields(passengers=4), True, False))[1]
    r = st.mutate(sid, r["revision"], key(), "create_request", "t",
                  lambda s: op_create_request(s, fields(passengers=4), True, False))[1]
    rev = r["revision"]
    outcomes, barrier = [], threading.Barrier(8)

    def attempt(rid):
        barrier.wait()
        try:
            st.mutate(sid, rev, key(), f"reserve:{rid}:T-1", "t", lambda s: op_reserve(s, rid, "T-1"))
            outcomes.append("ok")
        except StaleState:
            outcomes.append("stale")
        except DomainError as e:
            outcomes.append(e.code)

    threads = [threading.Thread(target=attempt, args=(rid,)) for rid in ["R-105", "R-106"] * 4]
    [t.start() for t in threads]
    [t.join() for t in threads]
    final = st.get(sid)["state"]
    assert outcomes.count("ok") == 1, outcomes
    assert d.occupied_seats(final, "T-1") == 12


def test_duplicate_acceptance_same_key_returns_one_reservation():
    st = mongo_store()
    doc = st.create_session()
    sid = doc["_id"]
    doc = st.mutate(sid, doc["revision"], key(), "cancel_demand", "t", lambda s: op_cancel_demand(s, "R-101"))[1]
    k, rev = key(), doc["revision"]
    first, _, replay1 = st.mutate(sid, rev, k, "reserve:R-103:T-1", "t", lambda s: op_reserve(s, "R-103", "T-1"))
    second, _, replay2 = st.mutate(sid, rev, k, "reserve:R-103:T-1", "t", lambda s: op_reserve(s, "R-103", "T-1"))
    assert replay1 is False and replay2 is True and first == second
    final = st.get(sid)["state"]
    assert len([r for r in d.active_reservations(final) if r["request_id"] == "R-103"]) == 1
    assert d.occupied_seats(final, "T-1") == 10


def test_sessions_are_isolated():
    st = mongo_store()
    a, b = st.create_session(), st.create_session()
    st.mutate(a["_id"], a["revision"], key(), "cancel_demand", "t", lambda s: op_cancel_demand(s, "R-101"))
    assert d.occupied_seats(st.get(b["_id"])["state"], "T-1") == 8
    assert d.occupied_seats(st.get(a["_id"])["state"], "T-1") == 4


# ---------------------------------------------------------------- Phase 1 corrections

from app.store import op_confirm_request, op_edit_request  # noqa: E402


def draft(**over):
    base = {"label": "", "origin": "Harbour", "destination": None, "date": None, "passengers": None,
            "ready": None, "deadline": None, "priority": "normal"}
    base.update(over)
    return base


def test_incomplete_draft_saved_as_needs_clarification_and_never_bookable():
    s = seed_state()
    op_create_request(s, draft(destination="North", passengers=2), False, False)
    v = view_of(s, "R-105")
    assert v["allocation"] == "needs_clarification" and v["missing"] == ["date", "ready", "deadline"]
    with pytest.raises(DomainError) as exc:
        op_reserve(s, "R-105", "T-1")
    assert exc.value.code == "request_not_confirmed"
    op_cancel_demand(s, "R-101")   # free seats: the draft must not be offered them
    assert all(x["request_id"] != "R-105" for o in d.offers(s) for x in o["suggested"] + o["skipped"])


def test_draft_rejects_malformed_supplied_values():
    s = seed_state()
    with pytest.raises(DomainError) as exc:
        op_create_request(s, draft(passengers=0, ready="9am"), False, False)
    fields_with_problems = {p["params"]["field"] for p in exc.value.params["problems"]}
    assert fields_with_problems == {"passengers", "ready"}


def test_confirm_requires_all_fields_and_names_them():
    s = seed_state()
    with pytest.raises(DomainError) as exc:
        op_create_request(s, draft(destination="North"), True, False)
    missing = [p["params"]["field"] for p in exc.value.params["problems"] if p["code"] == "missing_field"]
    assert missing == ["date", "passengers", "ready", "deadline"]
    op_create_request(s, draft(destination="North"), False, False)
    with pytest.raises(DomainError) as exc:
        op_confirm_request(s, "R-105", False)
    assert exc.value.code == "invalid_request"


def test_complete_and_confirm_same_draft_without_duplicate():
    s = seed_state()
    op_create_request(s, draft(destination="East", passengers=3), False, False)
    count = len(s["requests"])
    op_edit_request(s, "R-105", fields(destination="East", ready=hm("09:45"), deadline=hm("11:00")),
                    confirm=True)
    assert len(s["requests"]) == count
    v = view_of(s, "R-105")
    assert v["status"] == "confirmed" and v["allocation"] == "awaiting_selection" and v["eligible_trips"] == ["T-2"]
    op_reserve(s, "R-105", "T-2")
    assert d.occupied_seats(s, "T-2") == 3


def test_single_unambiguous_booking_status_and_lock():
    s = seed_state()
    status = {t["id"]: d.trip_view(s, t)["booking_status"] for t in s["trips"]}
    assert status == {"T-1": "open", "T-2": "open", "T-3": "open", "T-4": "blocked", "T-5": "blocked"}
    s["clock"] = hm("09:15")
    t1 = d.trip_view(s, d.find(s["trips"], "T-1"))
    assert t1["booking_status"] == "closed" and t1["locked"] is True
    assert d.trip_view(s, d.find(s["trips"], "T-4"))["booking_status"] == "blocked"
    examples = [t["id"] for t in s["trips"] if d.trip_view(s, t)["validation_example"]]
    assert examples == ["T-4", "T-5"]


def test_waiting_request_cancellable_after_departure_closes():
    s = seed_state()
    s["clock"] = hm("09:15")
    op_cancel_demand(s, "R-103")   # unassigned waiting demand: no locked reservation involved
    assert d.find(s["requests"], "R-103")["status"] == "cancelled"


def test_offer_reports_seats_remaining_after_proposal():
    s = seed_state()
    op_cancel_demand(s, "R-101")
    offer = next(o for o in d.offers(s) if o["trip_id"] == "T-1")
    assert (offer["free"], offer["remaining"]) == (8, 2)


def test_draft_booking_error_is_a_client_error_not_500():
    # Regression: a 'status' error parameter used to overwrite the HTTP status (500 instead of 422).
    s = seed_state()
    op_create_request(s, draft(destination="North"), False, False)
    with pytest.raises(DomainError) as exc:
        op_reserve(s, "R-105", "T-1")
    assert exc.value.status == 422 and exc.value.params["request_status"] == "draft"
