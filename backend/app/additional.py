"""F3 Unserved Demand Resolution: assess ONE coordinator-proposed additional departure for waiting demand.

The coordinator picks a boat, destination and departure time. `assess` derives the timeline, checks the
trip, sends groups that an existing departure can already take back to Bookings (F1), and selects
compatible whole groups by the waiting-list policy (priority, confirmation time, request ID).
`validate` is separate from `assess`: before approval it re-derives everything from the current state
and never trusts the saved proposal's numbers. Existing trips and reservations are never changed.
"""
from __future__ import annotations

from . import domain as d


def waiting_requests(state: dict) -> list[dict]:
    """Confirmed requests without an active reservation, in waiting-list order."""
    waiting = [r for r in state["requests"]
               if r["status"] == "confirmed" and d.active_reservation_for(state, r["id"]) is None]
    return sorted(waiting, key=d.waitlist_order_key)


def existing_options(state: dict, req: dict) -> list[str]:
    """Existing offered departures this request can be booked on right now (handled by F1)."""
    return [t["id"] for t in state["trips"] if t.get("status") == "offered" and not d.trip_blockers(state, req, t)]


def demand_overview(state: dict) -> list[dict]:
    """Every waiting or draft request and whether an existing departure can already serve it."""
    out = []
    for r in waiting_requests(state):
        out.append({"request_id": r["id"], "passengers": r["passengers"], "destination": r["destination"],
                    "ready": r["ready"], "deadline": r["deadline"], "existing": existing_options(state, r)})
    for r in state["requests"]:
        if r["status"] == "draft":
            out.append({"request_id": r["id"], "passengers": r.get("passengers"), "destination": r.get("destination"),
                        "ready": r.get("ready"), "deadline": r.get("deadline"), "existing": [], "draft": True})
    return out


def candidate_trip(boat: str, destination: str, depart: int) -> dict:
    return {"id": "NEW", "boat": boat, "destination": destination, "status": "offered", "source": "additional",
            **d.derive_timeline(destination, depart - d.BOARDING_MIN)}


def trip_checks(state: dict, trip: dict) -> list[dict]:
    """Availability (whole boarding-to-return interval), overlaps, restrictions, outages and the cutoff."""
    issues = d.validate_trip(state, trip)
    if not d.booking_open(state, trip):
        issues.append(d.reason("booking_closed", board=trip["board"], clock=state["clock"]))
    return issues


def assess(state: dict, boat: str, destination: str, depart: int) -> dict:
    trip = candidate_trip(boat, destination, depart)
    issues = trip_checks(state, trip)
    seats = state["boats"][boat]["seats"] if boat in state["boats"] else 0
    remaining = seats
    selected, unselected = [], []
    for req in waiting_requests(state):
        why = []
        if req["date"] != state["date"]:
            why.append(d.reason("other_date", date=req["date"]))
        elif options := existing_options(state, req):
            why.append(d.reason("existing_departure", trips=options))
        elif req["destination"] != destination:
            why.append(d.reason("wrong_destination", trip_destination=destination))
        else:
            if req["ready"] > trip["board"]:
                why.append(d.reason("not_ready", ready=req["ready"], board=trip["board"]))
            if trip["arrive"] > req["deadline"]:
                why.append(d.reason("misses_deadline", arrive=trip["arrive"], deadline=req["deadline"]))
            if not why and issues:
                why.append(d.reason("additional_trip_invalid"))
            if not why and req["passengers"] > remaining:
                why.append(d.reason("group_too_large", needed=req["passengers"], free=remaining))
        if why:
            unselected.append({"request_id": req["id"], "passengers": req["passengers"], "reasons": why})
        else:
            selected.append({"request_id": req["id"], "passengers": req["passengers"],
                             "ready": req["ready"], "deadline": req["deadline"]})
            remaining -= req["passengers"]
    for req in state["requests"]:
        if req["status"] == "draft":
            unselected.append({"request_id": req["id"], "passengers": req.get("passengers"),
                               "reasons": [d.reason("needs_clarification", missing=d.missing_fields(req))]})
    occupied = seats - remaining
    feasible = not issues and bool(selected)
    return {
        "boat": boat, "destination": destination, "depart": depart, "trip": trip, "trip_issues": issues,
        "selected": selected, "unselected": unselected,
        "metrics": {
            "groups": len(selected), "passengers": occupied, "seats": seats, "occupied": occupied,
            "free": remaining, "utilization": round(occupied * 100 / seats, 1) if seats else 0,
            "added_trips": 1 if feasible else 0,
            "added_boat_minutes": (trip["return"] - trip["board"]) if feasible else 0,
            "added_travel_minutes": 2 * d.TRAVEL_MIN[destination] if feasible else 0,
            "timeline_boat_minutes": trip["return"] - trip["board"],
        },
        "baseline": {"trips": len([t for t in state["trips"] if t.get("status") == "offered"]),
                     "reservations": len(d.active_reservations(state))},
    }


def validate(state: dict, p: dict) -> list[dict]:
    """Independent recheck against the CURRENT state, recomputed from the boat, destination and time."""
    issues: list[dict] = []
    if p["boat"] not in state["boats"]:
        return [d.reason("unknown_boat", boat=p["boat"])]
    trip = candidate_trip(p["boat"], p["destination"], p["depart"])
    for key in ("board", "depart", "arrive", "unload_end", "return"):
        if p["trip"].get(key) != trip[key]:
            issues.append(d.reason("time_arithmetic", field=key, stored=p["trip"].get(key), expected=trip[key]))
            break
    issues += trip_checks(state, trip)
    if not p["selected"]:
        issues.append(d.reason("proposal_empty"))
    seen, total = set(), 0
    for s in p["selected"]:
        rid = s["request_id"]
        req = d.find(state["requests"], rid)
        if req is None or rid in seen:
            issues.append(d.reason("duplicate_allocation", request_id=rid))
            continue
        seen.add(rid)
        if req["status"] != "confirmed" or d.active_reservation_for(state, rid):
            issues.append(d.reason("request_not_waiting", request_id=rid))
        if req["passengers"] != s["passengers"]:
            issues.append(d.reason("passengers_changed", request_id=rid))
        if req["destination"] != trip["destination"] or req["ready"] > trip["board"] or trip["arrive"] > req["deadline"]:
            issues.append(d.reason("request_incompatible", request_id=rid))
        if req["status"] == "confirmed" and (options := existing_options(state, req)):
            issues.append(d.reason("existing_departure", request_id=rid, trips=options))
        total += req["passengers"]
    seats = state["boats"][p["boat"]]["seats"]
    if total > seats:
        issues.append(d.reason("over_capacity", occupied=total, seats=seats))
    return issues


def compare(state: dict, destination: str, depart: int) -> dict:
    """Assess every boat at ONE destination and departure time with the normal F3 rules. Read-only.

    Only feasible options are compared; one is marked `serves_most` only when it serves strictly more
    eligible passengers than every other feasible option. Seat-utilisation percentage is not a criterion.
    """
    waiting = waiting_requests(state)
    existing = [{"request_id": r["id"], "passengers": r["passengers"], "destination": r["destination"],
                 "trips": opts} for r in waiting if (opts := existing_options(state, r))]
    directed = {x["request_id"] for x in existing}
    need = sum(r["passengers"] for r in waiting if r["destination"] == destination
               and r["date"] == state["date"] and r["id"] not in directed)
    rows = []
    for boat in state["boats"]:
        p = assess(state, boat, destination, depart)
        feasible = not p["trip_issues"] and bool(p["selected"])
        served = sum(g["passengers"] for g in p["selected"]) if feasible else 0
        skipped = [u for u in p["unselected"]
                   if not any(r["code"] in ("existing_departure", "wrong_destination", "needs_clarification", "other_date")
                              for r in u["reasons"])]
        rows.append({"boat": boat, "seats": p["metrics"]["seats"], "feasible": feasible, "trip_issues": p["trip_issues"],
                     "selected": p["selected"] if feasible else [], "groups": len(p["selected"]) if feasible else 0,
                     "passengers": served, "remaining": need - served, "occupied": served,
                     "free": p["metrics"]["seats"] - served, "trip": p["trip"],
                     "boat_minutes": p["metrics"]["timeline_boat_minutes"] if feasible else 0,
                     "skipped": [] if p["trip_issues"] else skipped, "serves_most": False})
    ok = [r for r in rows if r["feasible"]]
    if len(ok) >= 2:
        top = max(r["passengers"] for r in ok)
        best = [r for r in ok if r["passengers"] == top]
        if len(best) == 1 and any(r["passengers"] < top for r in ok):
            best[0]["serves_most"] = True
    return {"rows": rows, "existing": existing, "destination_demand": need}
