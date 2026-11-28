"""Session state: seed scenario, F1 operations, and revision-checked atomic persistence.

Each demo session is ONE MongoDB document: {_id, revision, state, idempotency, audit}.
Every mutation reads the document, checks the client's expected revision, applies the
operation to a copy, revalidates, and writes back with a filter on the same revision
(single-document atomic compare-and-set). A losing concurrent writer matches nothing and
gets a stale-state error; no partial writes are possible.
"""
from __future__ import annotations

import copy
import secrets
from datetime import datetime, timezone

from pymongo.collection import Collection

from . import domain as d
from . import additional as ad
from . import recovery as rc

PLANNING_DATE = "2026-11-28"
MAX_IDEMPOTENCY = 100
MAX_AUDIT = 200


class DomainError(Exception):
    def __init__(self, code: str, status: int = 422, **params):
        super().__init__(code)
        self.code, self.status, self.params = code, status, params


class StaleState(Exception):
    pass


class NotFound(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def hm(text: str) -> int:
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def make_trip(trip_id: str, boat: str, destination: str, board: int) -> dict:
    return {"id": trip_id, "boat": boat, "destination": destination, "status": "offered",
            **d.derive_timeline(destination, board)}


# ---------------------------------------------------------------- seed (fictional demo data)

def seed_state() -> dict:
    def req(rid, label, pax, dest, ready, deadline, confirmed_at):
        return {"id": rid, "label": label, "origin": d.ORIGIN, "destination": dest, "date": PLANNING_DATE,
                "passengers": pax, "ready": hm(ready), "deadline": hm(deadline), "priority": "normal",
                "status": "confirmed", "confirmed_at": confirmed_at, "source": "seed"}

    state = {
        "scenario": "f1-booking",
        "date": PLANNING_DATE,
        "clock": hm("08:00"),
        "counters": {"request": 105, "trip": 6, "reservation": 3},
        "boats": {
            "A": {"id": "A", "seats": 16, "available_from": hm("07:00"), "available_until": hm("18:00")},
            "B": {"id": "B", "seats": 12, "available_from": hm("09:00"), "available_until": hm("12:00")},
        },
        "restrictions": [
            {"id": "X-1", "target_type": "destination", "target": "East", "start": hm("12:00"),
             "end": hm("14:00"), "reason": "weather"},
        ],
        "trips": [
            make_trip("T-1", "B", "North", hm("09:15")),
            make_trip("T-2", "A", "East", hm("10:00")),
            make_trip("T-3", "A", "South", hm("15:00")),
            {**make_trip("T-4", "B", "South", hm("11:00")), "validation_example": True},  # outside B availability
            {**make_trip("T-5", "A", "East", hm("12:30")), "validation_example": True},   # East restriction
        ],
        "requests": [
            req("R-101", "Maintenance crew", 4, "North", "09:00", "10:30", "2026-11-28T04:30:00.000000Z"),
            req("R-102", "Inspection team", 4, "North", "09:00", "10:30", "2026-11-28T04:35:00.000000Z"),
            req("R-103", "Well services crew", 6, "North", "09:00", "10:30", "2026-11-28T04:40:00.000000Z"),
            req("R-104", "Electrical team", 5, "South", "14:30", "15:30", "2026-11-28T04:45:00.000000Z"),
        ],
        "reservations": [
            {"id": "RES-1", "request_id": "R-101", "trip_id": "T-1", "passengers": 4, "status": "active",
             "created_at": "2026-11-28T04:50:00.000000Z"},
            {"id": "RES-2", "request_id": "R-102", "trip_id": "T-1", "passengers": 4, "status": "active",
             "created_at": "2026-11-28T04:51:00.000000Z"},
        ],
    }
    return state


def seed_f2_state() -> dict:
    """F2 worked example: Boat A will be unavailable 08:45-11:00 (entered by the coordinator)."""
    def req(rid, label, pax, dest, ready, deadline, at):
        return {"id": rid, "label": label, "origin": d.ORIGIN, "destination": dest, "date": PLANNING_DATE,
                "passengers": pax, "ready": hm(ready), "deadline": hm(deadline), "priority": "normal",
                "status": "confirmed", "confirmed_at": at, "source": "seed"}
    return {
        "scenario": "f2-recovery", "date": PLANNING_DATE, "clock": hm("08:40"),
        "counters": {"request": 104, "trip": 4, "reservation": 4, "disruption": 1, "proposal": 1},
        "boats": {"A": {"id": "A", "seats": 16, "available_from": hm("07:00"), "available_until": hm("18:00")},
                  "B": {"id": "B", "seats": 12, "available_from": hm("09:00"), "available_until": hm("12:00")}},
        "restrictions": [], "disruptions": [], "proposals": [], "input_revision": 1,
        "trips": [make_trip("T-1", "A", "North", hm("09:00")), make_trip("T-2", "B", "North", hm("09:15")),
                  make_trip("T-3", "A", "East", hm("13:00"))],
        "requests": [req("R-101", "Drilling crew", 6, "North", "09:00", "10:00", "2026-11-28T04:30:00.000000Z"),
                     req("R-102", "Inspection team", 4, "North", "09:00", "10:15", "2026-11-28T04:35:00.000000Z"),
                     req("R-103", "Survey team", 5, "East", "12:30", "15:00", "2026-11-28T04:40:00.000000Z")],
        "reservations": [
            {"id": "RES-1", "request_id": "R-101", "trip_id": "T-1", "passengers": 6, "status": "active", "created_at": "seed"},
            {"id": "RES-2", "request_id": "R-102", "trip_id": "T-2", "passengers": 4, "status": "active", "created_at": "seed"},
            {"id": "RES-3", "request_id": "R-103", "trip_id": "T-3", "passengers": 5, "status": "active", "created_at": "seed"}],
    }


def seed_f3_state() -> dict:
    """F3 worked example (spec section 8): no existing departure meets W-201..W-203's 12:00 deadline."""
    def req(rid, label, pax, dest, ready, deadline, at):
        return {"id": rid, "label": label, "origin": d.ORIGIN, "destination": dest, "date": PLANNING_DATE,
                "passengers": pax, "ready": hm(ready), "deadline": hm(deadline), "priority": "normal",
                "status": "confirmed", "confirmed_at": at, "source": "seed"}
    return {
        "scenario": "f3-additional", "date": PLANNING_DATE, "clock": hm("10:00"),
        "counters": {"request": 102, "trip": 3, "reservation": 2, "disruption": 1, "proposal": 1, "trip_proposal": 1},
        "boats": {"A": {"id": "A", "seats": 16, "available_from": hm("07:00"), "available_until": hm("18:00")},
                  "B": {"id": "B", "seats": 12, "available_from": hm("11:00"), "available_until": hm("13:00")}},
        "restrictions": [], "disruptions": [], "proposals": [], "trip_proposals": [], "input_revision": 1,
        "trips": [make_trip("T-1", "A", "North", hm("12:30")), make_trip("T-2", "A", "South", hm("14:15"))],
        "requests": [
            req("R-101", "Logistics team", 5, "North", "12:00", "14:00", "2026-11-28T04:00:00.000000Z"),
            req("W-201", "Drilling crew", 6, "North", "11:00", "12:00", "2026-11-28T05:00:00.000000Z"),
            req("W-202", "Inspection team", 4, "North", "11:00", "12:00", "2026-11-28T05:05:00.000000Z"),
            req("W-203", "Survey team", 3, "North", "11:00", "12:00", "2026-11-28T05:10:00.000000Z"),
            req("W-204", "Catering team", 2, "South", "14:00", "16:00", "2026-11-28T05:15:00.000000Z"),
        ],
        "reservations": [{"id": "RES-1", "request_id": "R-101", "trip_id": "T-1", "passengers": 5,
                          "status": "active", "created_at": "seed"}],
    }


# ---------------------------------------------------------------- F3 operations

def op_assess_trip(state, boat, destination, depart, expected_input_revision=None):
    if expected_input_revision is not None and expected_input_revision != state.get("input_revision", 1):
        raise DomainError("comparison_outdated", 409, expected=expected_input_revision,
                          current=state.get("input_revision", 1))
    if boat not in state["boats"]:
        raise DomainError("unknown_boat", boat=boat)
    if destination not in d.TRAVEL_MIN:
        raise DomainError("bad_destination", destination=destination)
    state["counters"].setdefault("trip_proposal", 1)
    pid = _next_id(state, "trip_proposal", "AT")
    p = ad.assess(state, boat, destination, depart)
    p.update({"id": pid, "status": "pending", "source_input_revision": state.get("input_revision", 1),
              "created_at": now_iso()})
    state["trip_proposals"] = (state.get("trip_proposals", []) + [p])[-10:]
    return {"proposal_id": pid}


def op_approve_trip_proposal(state, pid):
    p = d.find(state.get("trip_proposals", []), pid)
    if p is None:
        raise DomainError("proposal_not_found", 404, proposal_id=pid)
    if p["status"] == "approved":     # repeat approval returns the existing trip and reservations
        return {"proposal_id": pid, "trip_id": p["trip_id"], "reservations": p["reservation_ids"], "noop": True}
    if p["status"] != "pending":
        raise DomainError("proposal_not_pending", 409, proposal_id=pid)
    if p["source_input_revision"] != state.get("input_revision", 1):
        raise DomainError("proposal_outdated", 409, proposal_id=pid)
    issues = ad.validate(state, p)
    if issues:
        raise DomainError("proposal_invalid", 409, proposal_id=pid, issues=issues)
    trip = make_trip(_next_id(state, "trip", "T"), p["boat"], p["destination"], p["trip"]["board"])
    trip.update({"source": "additional", "proposal_id": pid})
    state["trips"].append(trip)
    res_ids = []
    for s in p["selected"]:
        res = {"id": _next_id(state, "reservation", "RES"), "request_id": s["request_id"], "trip_id": trip["id"],
               "passengers": s["passengers"], "status": "active", "created_at": now_iso(), "source": pid}
        state["reservations"].append(res)
        res_ids.append(res["id"])
    # Post-write invariant check by the independent validator; any failure aborts the whole write.
    if d.validate_trip(state, trip) or d.occupied_seats(state, trip["id"]) > state["boats"][trip["boat"]]["seats"]:
        raise DomainError("invariant_violation", 500, trip_id=trip["id"])
    versions = state.setdefault("plan_versions", [])
    version = (versions[-1]["version"] + 1) if versions else 2
    p.update({"status": "approved", "approved_at": now_iso(), "trip_id": trip["id"], "reservation_ids": res_ids,
              "version": version})
    versions.append({"version": version, "at": now_iso(), "proposal_id": pid, "snapshot": rc.snapshot(state)})
    state["plan_versions"] = versions[-10:]
    state["input_revision"] = state.get("input_revision", 1) + 1
    return {"proposal_id": pid, "trip_id": trip["id"], "reservations": res_ids, "version": version}


def op_reject_trip_proposal(state, pid):
    p = d.find(state.get("trip_proposals", []), pid)
    if p is None:
        raise DomainError("proposal_not_found", 404, proposal_id=pid)
    if p["status"] != "pending":
        raise DomainError("proposal_not_pending", 409, proposal_id=pid)
    p.update({"status": "rejected", "rejected_at": now_iso()})
    return {"proposal_id": pid}


# ---------------------------------------------------------------- F2 operations

def op_add_disruption(state, kind, target, start, end, note):
    if kind not in ("boat_unavailable", "restriction"):
        raise DomainError("bad_disruption_kind")
    if kind == "boat_unavailable" and target not in state["boats"]:
        raise DomainError("unknown_boat", boat=target)
    if kind == "restriction" and target not in d.TRAVEL_MIN:
        raise DomainError("bad_destination", destination=target)
    if end <= start:
        raise DomainError("disruption_end_before_start")
    state.setdefault("counters", {}).setdefault("disruption", 1)
    did = _next_id(state, "disruption", "D")
    state.setdefault("disruptions", []).append({"id": did, "kind": kind, "target": target, "target_type":
                                                "boat" if kind == "boat_unavailable" else "destination",
                                                "start": start, "end": end, "reason": note or "", "created_at": now_iso()})
    return {"disruption_id": did}


def op_save_boat(state, boat_id, seats, start, end):
    """Edit a boat or add a new one. Refused if it would invalidate a departure that has bookings."""
    if not isinstance(seats, int) or not 1 <= seats <= 60:
        raise DomainError("bad_seats")
    if end <= start:
        raise DomainError("disruption_end_before_start")
    import copy as _c
    trial = _c.deepcopy(state)
    if boat_id is None:
        used = set(state["boats"])
        boat_id = next(ch for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if ch not in used)
    trial["boats"][boat_id] = {"id": boat_id, "seats": seats, "available_from": start, "available_until": end}
    conflicts = [t["id"] for t in trial["trips"] if t["boat"] == boat_id and t.get("status") == "offered"
                 and d.active_reservations(trial, t["id"]) and d.validate_trip(trial, t)]
    if conflicts:
        raise DomainError("boat_change_conflicts", trips=conflicts)
    state["boats"] = trial["boats"]
    return {"boat_id": boat_id}


def op_remove_disruption(state, did):
    """Removing a disruption is a new planning input (pending proposals go stale); approved plans stay."""
    dz = d.find(state.get("disruptions", []), did)
    if dz is None:
        raise DomainError("disruption_not_found", 404, disruption_id=did)
    if dz.get("removed_at"):
        return {"disruption_id": did, "noop": True}
    dz["removed_at"] = now_iso()
    # Departures cancelled by a disruption are reopened (empty) if they now pass every check again.
    # Bookings already moved by an approved plan stay where they are; released groups are offered seats in F1.
    reopened, still = [], []
    for trip in state["trips"]:
        if trip.get("status") != "cancelled_disruption":
            continue
        trip["status"] = "offered"
        issues = d.validate_trip(state, trip)
        if not d.booking_open(state, trip):
            issues.append(d.reason("booking_closed", board=trip["board"], clock=state["clock"]))
        if issues:
            trip["status"] = "cancelled_disruption"
            still.append({"trip_id": trip["id"], "issues": issues})
        else:
            trip["reopened_at"] = now_iso()
            reopened.append(trip["id"])
    return {"disruption_id": did, "reopened": reopened, "still_cancelled": still}


def op_generate_proposal(state):
    if not rc.affected_commitments(state):
        raise DomainError("nothing_affected")
    state["counters"].setdefault("proposal", 1)
    pid = _next_id(state, "proposal", "P")
    p = rc.propose(state)
    p.update({"id": pid, "status": "pending", "source_input_revision": state.get("input_revision", 1),
              "created_at": now_iso()})
    state["proposals"] = (state.get("proposals", []) + [p])[-10:]
    return {"proposal_id": pid}


def op_approve_proposal(state, pid):
    p = d.find(state.get("proposals", []), pid)
    if p is None:
        raise DomainError("proposal_not_found", 404, proposal_id=pid)
    if p["status"] == "approved":
        return {"proposal_id": pid, "version": p.get("version"), "noop": True}
    if p["status"] != "pending":
        raise DomainError("proposal_not_pending", 409, proposal_id=pid)
    if p["source_input_revision"] != state.get("input_revision", 1):
        raise DomainError("proposal_outdated", 409, proposal_id=pid)
    if p["exceptions"]:
        raise DomainError("approval_blocked_exception", 409, proposal_id=pid)
    issues = rc.validate_proposal(state, p)
    if issues:
        raise DomainError("proposal_invalid", 409, proposal_id=pid, issues=issues)
    post = rc.apply_proposal(state, p)
    for k in ("trips", "reservations", "counters"):
        state[k] = post[k]
    versions = state.setdefault("plan_versions", [])
    version = (versions[-1]["version"] + 1) if versions else 2
    p.update({"status": "approved", "approved_at": now_iso(), "version": version})
    versions.append({"version": version, "at": now_iso(), "proposal_id": pid, "snapshot": rc.snapshot(state)})
    state["plan_versions"] = versions[-10:]
    state["input_revision"] = state.get("input_revision", 1) + 1
    return {"proposal_id": pid, "version": version}


def op_reject_proposal(state, pid):
    p = d.find(state.get("proposals", []), pid)
    if p is None:
        raise DomainError("proposal_not_found", 404, proposal_id=pid)
    if p["status"] != "pending":
        raise DomainError("proposal_not_pending", 409, proposal_id=pid)
    p.update({"status": "rejected", "rejected_at": now_iso()})
    return {"proposal_id": pid}


NO_INPUT_CHANGE = {"generate_proposal", "reject_proposal", "approve_proposal",
                   "assess_trip", "reject_trip_proposal", "approve_trip_proposal"}


# ---------------------------------------------------------------- operations (mutate a copy)

def _next_id(state: dict, kind: str, prefix: str) -> str:
    n = state["counters"][kind]
    state["counters"][kind] = n + 1
    return f"{prefix}-{n}"


def _get_request(state: dict, rid: str) -> dict:
    req = d.find(state["requests"], rid)
    if req is None:
        raise DomainError("request_not_found", 404, request_id=rid)
    return req


def _get_trip(state: dict, tid: str) -> dict:
    trip = d.find(state["trips"], tid)
    if trip is None:
        raise DomainError("trip_not_found", 404, trip_id=tid)
    return trip


FIELD_KEYS = ("label", "origin", "destination", "date", "passengers", "ready", "deadline", "priority")


def _validated(state: dict, fields: dict, confirm: bool, acknowledge_warnings: bool) -> None:
    """Drafts may be incomplete but never malformed; confirmation needs every required field."""
    problems = d.check_request_fields(state, fields, complete=confirm)
    if problems:
        raise DomainError("invalid_request", problems=problems)
    if confirm:
        warnings = d.request_warnings(fields)
        if warnings and not acknowledge_warnings:
            raise DomainError("warning_ack_required", warnings=warnings)


def op_create_request(state: dict, fields: dict, confirm: bool, acknowledge_warnings: bool) -> dict:
    _validated(state, fields, confirm, acknowledge_warnings)
    rid = _next_id(state, "request", "R")
    state["requests"].append({
        "id": rid, **{k: fields.get(k) for k in FIELD_KEYS}, "label": fields.get("label") or "",
        "status": "confirmed" if confirm else "draft", "confirmed_at": now_iso() if confirm else None,
        "source": "manual"})
    return {"request_id": rid, "status": "confirmed" if confirm else "draft"}


def op_edit_request(state: dict, rid: str, fields: dict, confirm: bool = False,
                    acknowledge_warnings: bool = False) -> dict:
    """Reopen a draft (or an unreserved request), update it in place, optionally confirm it.
    The request keeps its ID, so completing a draft never creates a duplicate."""
    req = _get_request(state, rid)
    if req["status"] == "cancelled":
        raise DomainError("request_cancelled", request_id=rid)
    if d.active_reservation_for(state, rid):
        raise DomainError("edit_requires_release", request_id=rid)
    _validated(state, fields, confirm, acknowledge_warnings)
    for key in FIELD_KEYS:
        req[key] = fields.get(key)
    req["label"] = fields.get("label") or ""
    if confirm:
        req["status"], req["confirmed_at"] = "confirmed", now_iso()
    else:
        req["status"], req["confirmed_at"] = "draft", None   # edits require reconfirmation
    return {"request_id": rid, "status": req["status"]}


def op_confirm_request(state: dict, rid: str, acknowledge_warnings: bool) -> dict:
    req = _get_request(state, rid)
    if req["status"] == "confirmed":
        return {"request_id": rid, "status": "confirmed", "noop": True}
    if req["status"] != "draft":
        raise DomainError("request_not_draft", request_id=rid, request_status=req["status"])
    _validated(state, req, True, acknowledge_warnings)
    req["status"], req["confirmed_at"] = "confirmed", now_iso()
    return {"request_id": rid, "status": "confirmed"}


def op_reserve(state: dict, rid: str, tid: str) -> dict:
    req = _get_request(state, rid)
    trip = _get_trip(state, tid)
    if req["status"] != "confirmed":
        raise DomainError("request_not_confirmed", request_id=rid, request_status=req["status"])
    existing = d.active_reservation_for(state, rid)
    if existing:
        if existing["trip_id"] == tid:   # repeat confirmation: return the existing reservation
            return {"reservation": existing, "noop": True}
        raise DomainError("already_reserved", 409, request_id=rid, trip_id=existing["trip_id"])
    blockers = d.trip_blockers(state, req, trip)
    if blockers:
        raise DomainError("not_eligible", request_id=rid, trip_id=tid, reasons=blockers)
    res = {"id": _next_id(state, "reservation", "RES"), "request_id": rid, "trip_id": tid,
           "passengers": req["passengers"], "status": "active", "created_at": now_iso()}
    state["reservations"].append(res)
    # Post-write invariant check by the independent validator.
    if d.validate_trip(state, trip) or d.occupied_seats(state, tid) > state["boats"][trip["boat"]]["seats"]:
        raise DomainError("invariant_violation", 500, trip_id=tid)
    return {"reservation": res}


def _release(state: dict, rid: str, status: str) -> dict | None:
    res = d.active_reservation_for(state, rid)
    if res is None:
        return None
    trip = _get_trip(state, res["trip_id"])
    if not d.booking_open(state, trip):
        raise DomainError("operational_exception_locked", 409, request_id=rid, trip_id=trip["id"],
                          board=trip["board"], clock=state["clock"])
    res["status"], res["released_at"], res["release_kind"] = "released", now_iso(), status
    return res


def op_release_reservation(state: dict, rid: str) -> dict:
    req = _get_request(state, rid)
    res = _release(state, rid, "released_demand_kept")
    if res is None:
        raise DomainError("no_active_reservation", request_id=rid)
    # Demand is retained; it keeps its original confirmation time in the waitlist order.
    return {"request_id": req["id"], "released": res["id"], "trip_id": res["trip_id"]}


def op_cancel_demand(state: dict, rid: str) -> dict:
    req = _get_request(state, rid)
    if req["status"] == "cancelled":
        return {"request_id": rid, "noop": True}
    res = _release(state, rid, "demand_cancelled")
    req["status"] = "cancelled"
    req["cancelled_at"] = now_iso()
    return {"request_id": rid, "released": res["id"] if res else None,
            "trip_id": res["trip_id"] if res else None}


def op_add_trip(state: dict, boat: str, destination: str, board: int) -> dict:
    if boat not in state["boats"]:
        raise DomainError("unknown_boat", boat=boat)
    if destination not in d.TRAVEL_MIN:
        raise DomainError("bad_destination", destination=destination)
    if board <= state["clock"]:
        raise DomainError("invalid_trip", issues=[d.reason("booking_closed", board=board, clock=state["clock"])])
    trip = make_trip("T-new", boat, destination, board)
    issues = d.validate_trip(state, trip)
    if issues:
        raise DomainError("invalid_trip", issues=issues)
    trip["id"] = _next_id(state, "trip", "T")
    trip["source"] = "manual"
    state["trips"].append(trip)
    return {"trip_id": trip["id"]}


def op_set_clock(state: dict, clock: int) -> dict:
    if clock < state["clock"]:
        raise DomainError("clock_backwards", clock=clock, current=state["clock"])
    if clock >= 24 * 60:
        raise DomainError("bad_time")
    if clock == state["clock"]:
        return {"clock": clock, "noop": True}
    state["clock"] = clock
    return {"clock": clock}


# ---------------------------------------------------------------- persistence

class SessionStore:
    def __init__(self, collection: Collection):
        self.coll = collection

    def create_session(self, scenario: str = "f1-booking") -> dict:
        state = {"f2-recovery": seed_f2_state, "f3-additional": seed_f3_state}.get(scenario, seed_state)()
        state.setdefault("input_revision", 1)
        state["plan_versions"] = [{"version": 1, "at": now_iso(), "proposal_id": None, "snapshot": rc.snapshot(state)}]
        doc = {"_id": secrets.token_urlsafe(12), "revision": 1, "state": state,
               "idempotency": [], "audit": [{"at": now_iso(), "actor": "system", "action": "session_created"}],
               "created_at": now_iso(), "updated_at": now_iso()}
        self.coll.insert_one(doc)
        return doc

    def get(self, sid: str) -> dict:
        doc = self.coll.find_one({"_id": sid})
        if doc is None:
            raise NotFound(sid)
        return doc

    @staticmethod
    def _replay(doc: dict, key: str, action: str):
        for entry in doc.get("idempotency", []):
            if entry["key"] == key:
                if entry["action"] != action:
                    raise DomainError("idempotency_key_reused", 409, key=key)
                return entry["result"]
        return None

    def mutate(self, sid: str, expected_revision: int, idempotency_key: str, action: str,
               actor: str, fn) -> tuple[dict, dict, bool]:
        """Returns (result, current_doc, replayed)."""
        doc = self.get(sid)
        hit = self._replay(doc, idempotency_key, action)
        if hit is not None:
            return hit, doc, True
        if doc["revision"] != expected_revision:
            raise StaleState()
        state = copy.deepcopy(doc["state"])
        result = fn(state)   # may raise DomainError; nothing is written in that case
        if result.get("noop"):
            return result, doc, True
        if action.split(":")[0] not in NO_INPUT_CHANGE:     # planning facts changed: pending proposals go stale
            state["input_revision"] = state.get("input_revision", 1) + 1
        entry = {"key": idempotency_key, "action": action, "result": result, "at": now_iso()}
        audit = {"at": now_iso(), "actor": actor, "action": action, "result": result,
                 "revision": expected_revision + 1}
        update = {
            "$set": {"state": state, "updated_at": now_iso()},
            "$inc": {"revision": 1},
            "$push": {"idempotency": {"$each": [entry], "$slice": -MAX_IDEMPOTENCY},
                      "audit": {"$each": [audit], "$slice": -MAX_AUDIT}},
        }
        written = self.coll.find_one_and_update(
            {"_id": sid, "revision": expected_revision}, update, return_document=True)
        if written is None:
            # Lost a race. If the winner was this same logical action (same key), replay it.
            fresh = self.get(sid)
            hit = self._replay(fresh, idempotency_key, action)
            if hit is not None:
                return hit, fresh, True
            raise StaleState()
        return result, written, False
