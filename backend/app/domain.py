"""Sea Window F1 rules: timelines, trip validation, request eligibility and waitlist offers.

Pure functions over a plain session-state dict. No I/O. Times are integer minutes after
midnight (Asia/Kuwait) on the single planning day. Intervals are half-open [start, end).
Every rule returns machine-readable reason codes with parameters; the UI localizes them.
"""
from __future__ import annotations

BOARDING_MIN = 15
UNLOADING_MIN = 15
TRAVEL_MIN = {"North": 30, "East": 45, "South": 40}
DESTINATIONS = tuple(TRAVEL_MIN)
ORIGIN = "Harbour"
PRIORITY_RANK = {"high": 0, "normal": 1}


def reason(code: str, **params) -> dict:
    return {"code": code, "params": params}


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def derive_timeline(destination: str, board: int) -> dict:
    depart = board + BOARDING_MIN
    arrive = depart + TRAVEL_MIN[destination]
    unload_end = arrive + UNLOADING_MIN
    return {"board": board, "depart": depart, "arrive": arrive,
            "unload_end": unload_end, "return": unload_end + TRAVEL_MIN[destination]}


def min_trip_minutes(destination: str) -> int:
    """Shortest time from readiness (boarding start) to arrival."""
    return BOARDING_MIN + TRAVEL_MIN[destination]


# ---------------------------------------------------------------- reservations

def active_reservations(state: dict, trip_id: str | None = None) -> list[dict]:
    return [r for r in state["reservations"]
            if r["status"] == "active" and (trip_id is None or r["trip_id"] == trip_id)]


def occupied_seats(state: dict, trip_id: str) -> int:
    return sum(r["passengers"] for r in active_reservations(state, trip_id))


def active_reservation_for(state: dict, request_id: str) -> dict | None:
    for r in active_reservations(state):
        if r["request_id"] == request_id:
            return r
    return None


def find(items: list[dict], item_id: str) -> dict | None:
    return next((x for x in items if x["id"] == item_id), None)


# ---------------------------------------------------------------- trip validity

def validate_trip(state: dict, trip: dict) -> list[dict]:
    """Independent check of one offered trip. Recomputes everything from boarding time."""
    issues: list[dict] = []
    boat = state["boats"].get(trip["boat"])
    if boat is None:
        return [reason("unknown_boat", boat=trip["boat"])]
    if trip["destination"] not in TRAVEL_MIN:
        return [reason("unknown_destination", destination=trip["destination"])]
    if boat["seats"] <= 0:
        issues.append(reason("not_passenger_boat", boat=trip["boat"]))

    expected = derive_timeline(trip["destination"], trip["board"])
    for key, value in expected.items():
        if trip.get(key) != value:
            issues.append(reason("time_arithmetic", field=key, stored=trip.get(key), expected=value))
            break

    start, end = boat["available_from"], boat["available_until"]
    if trip["board"] < start or expected["return"] > end:
        issues.append(reason("outside_availability", boat=trip["boat"], start=start, end=end,
                             board=trip["board"], ret=expected["return"]))

    for other in state["trips"]:
        if other["id"] == trip["id"] or other["boat"] != trip["boat"] or other["status"] != "offered":
            continue
        if overlaps(trip["board"], expected["return"], other["board"], other["return"]):
            issues.append(reason("boat_overlap", boat=trip["boat"], other=other["id"],
                                 other_board=other["board"], other_ret=other["return"]))

    for rs in state["restrictions"]:
        hits_target = (rs["target_type"] == "destination" and rs["target"] == trip["destination"]) or \
                      (rs["target_type"] == "boat" and rs["target"] == trip["boat"])
        if hits_target and overlaps(expected["depart"], expected["return"], rs["start"], rs["end"]):
            issues.append(reason("restriction", restriction=rs["id"], target=rs["target"],
                                 start=rs["start"], end=rs["end"], note=rs["reason"]))

    for dz in state.get("disruptions", []):
        if dz.get("removed_at"):
            continue
        if dz["kind"] == "boat_unavailable" and dz["target"] == trip["boat"] \
                and overlaps(trip["board"], expected["return"], dz["start"], dz["end"]):
            issues.append(reason("boat_unavailable", boat=trip["boat"], start=dz["start"], end=dz["end"],
                                 disruption=dz["id"], note=dz["reason"]))
        if dz["kind"] == "restriction" and dz["target"] == trip["destination"] \
                and overlaps(expected["depart"], expected["return"], dz["start"], dz["end"]):
            issues.append(reason("restriction", restriction=dz["id"], target=dz["target"], start=dz["start"],
                                 end=dz["end"], note=dz["reason"]))

    occupied = occupied_seats(state, trip["id"])
    if occupied > boat["seats"]:
        issues.append(reason("over_capacity", occupied=occupied, seats=boat["seats"]))
    return issues


def booking_open(state: dict, trip: dict) -> bool:
    """Booking cutoff: boarding must be strictly after the demo clock."""
    return trip["board"] > state["clock"]


# ---------------------------------------------------------------- request checks

REQUIRED_TO_CONFIRM = ("destination", "date", "passengers", "ready", "deadline")


def missing_fields(fields: dict) -> list[str]:
    return [f for f in REQUIRED_TO_CONFIRM if fields.get(f) in (None, "")]


def _is_minute(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 24 * 60


def check_request_fields(state: dict, fields: dict, *, complete: bool = True) -> list[dict]:
    """Field checks. Supplied values must be well-formed even in a draft; missing values are
    allowed only when complete=False (saving a draft). Valid demand is kept even if no trip can
    serve it. Every problem names the field it belongs to."""
    problems = []
    if complete:
        problems += [reason("missing_field", field=f) for f in missing_fields(fields)]
    if fields.get("origin") != ORIGIN:
        problems.append(reason("bad_origin", field="origin", origin=fields.get("origin")))
    dest = fields.get("destination")
    if dest not in (None, "") and dest not in TRAVEL_MIN:
        problems.append(reason("bad_destination", field="destination", destination=dest))
    date = fields.get("date")
    if date not in (None, "") and date != state["date"]:
        problems.append(reason("outside_planning_day", field="date", date=date, day=state["date"]))
    pax = fields.get("passengers")
    if pax is not None and (not isinstance(pax, int) or isinstance(pax, bool) or pax < 1 or pax > 500):
        problems.append(reason("bad_passengers", field="passengers", passengers=pax))
    ready, deadline = fields.get("ready"), fields.get("deadline")
    for name, value in (("ready", ready), ("deadline", deadline)):
        if value is not None and not _is_minute(value):
            problems.append(reason("bad_time", field=name))
    if _is_minute(ready) and _is_minute(deadline) and deadline <= ready:
        problems.append(reason("deadline_before_ready", field="deadline", ready=ready, deadline=deadline))
    if fields.get("priority") not in PRIORITY_RANK:
        problems.append(reason("bad_priority", field="priority", priority=fields.get("priority")))
    return problems


def request_warnings(fields: dict) -> list[dict]:
    """Valid but unservable-looking demand: confirmable after the coordinator sees the warning."""
    warnings = []
    dest = fields.get("destination")
    if dest in TRAVEL_MIN and isinstance(fields.get("ready"), int) and isinstance(fields.get("deadline"), int):
        earliest = fields["ready"] + min_trip_minutes(dest)
        if earliest > fields["deadline"]:
            warnings.append(reason("deadline_unreachable", earliest=earliest, deadline=fields["deadline"]))
    return warnings


def trip_blockers(state: dict, request: dict, trip: dict, *, ignore_capacity: bool = False) -> list[dict]:
    """Why this request cannot be reserved on this trip (empty list = eligible)."""
    blockers = []
    if trip["destination"] != request["destination"]:
        blockers.append(reason("wrong_destination", trip_destination=trip["destination"]))
        return blockers
    if trip["status"] != "offered":
        blockers.append(reason("trip_not_offered"))
    invalid = validate_trip(state, trip)
    if invalid:
        blockers.append(reason("trip_invalid", issues=invalid))
    if not booking_open(state, trip):
        blockers.append(reason("booking_closed", board=trip["board"], clock=state["clock"]))
    if request["ready"] > trip["board"]:
        blockers.append(reason("not_ready", ready=request["ready"], board=trip["board"]))
    if trip["arrive"] > request["deadline"]:
        blockers.append(reason("misses_deadline", arrive=trip["arrive"], deadline=request["deadline"]))
    if not ignore_capacity:
        seats = state["boats"][trip["boat"]]["seats"]
        free = seats - occupied_seats(state, trip["id"])
        if request["passengers"] > free:
            blockers.append(reason("not_enough_seats", needed=request["passengers"], free=free))
    return blockers


def request_view(state: dict, request: dict) -> dict:
    """Derived allocation status with reasons."""
    out = dict(request)
    res = active_reservation_for(state, request["id"])
    out["warnings"] = request_warnings(request)
    out["missing"] = missing_fields(request)
    out["eligible_trips"] = []
    out["trip_reasons"] = []
    if request["status"] == "cancelled":
        out["allocation"] = "cancelled"
        return out
    if request["status"] == "draft":   # drafts never take seats and are never offered capacity
        out["allocation"] = "needs_clarification" if out["missing"] else "draft"
        return out
    if res:
        out["allocation"] = "reserved"
        out["reservation"] = res
        return out
    same_dest = [t for t in state["trips"] if t["destination"] == request["destination"]]
    for trip in same_dest:
        blockers = trip_blockers(state, request, trip)
        if blockers:
            out["trip_reasons"].append({"trip_id": trip["id"], "reasons": blockers})
        else:
            out["eligible_trips"].append(trip["id"])
    if out["eligible_trips"]:
        out["allocation"] = "awaiting_selection"
    else:
        out["allocation"] = "waiting"
        if not same_dest:
            out["trip_reasons"].append({"trip_id": None,
                                        "reasons": [reason("no_departure_to", destination=request["destination"])]})
    return out


def waitlist_order_key(request: dict):
    return (PRIORITY_RANK[request["priority"]], request["confirmed_at"], request["id"])


def offers(state: dict) -> list[dict]:
    """For each bookable trip with free seats, rank compatible waiting groups (whole groups only).

    Policy (demo, not an official rule): explicit priority, then confirmation time, then request
    ID. A group is suggested only if it fits the seats left after higher-ranked suggestions.
    An offer is a recommendation, not a seat hold.
    """
    waiting = [r for r in state["requests"]
               if r["status"] == "confirmed" and active_reservation_for(state, r["id"]) is None]
    waiting.sort(key=waitlist_order_key)
    result = []
    for trip in state["trips"]:
        if trip["status"] != "offered" or validate_trip(state, trip) or not booking_open(state, trip):
            continue
        seats = state["boats"][trip["boat"]]["seats"]
        free = seats - occupied_seats(state, trip["id"])
        if free <= 0:
            continue
        remaining = free
        suggested, skipped = [], []
        for req in waiting:
            if trip_blockers(state, req, trip, ignore_capacity=True):
                continue
            if req["passengers"] <= remaining:
                suggested.append({"request_id": req["id"], "passengers": req["passengers"]})
                remaining -= req["passengers"]
            else:
                skipped.append({"request_id": req["id"], "passengers": req["passengers"],
                                "reason": reason("group_too_large", needed=req["passengers"], free=remaining)})
        if suggested or skipped:
            result.append({"trip_id": trip["id"], "free": free, "remaining": remaining,
                           "suggested": suggested, "skipped": skipped})
    return result


SEEDED_VALIDATION_EXAMPLES = ("T-4", "T-5")


def trip_view(state: dict, trip: dict) -> dict:
    """One unambiguous booking status: blocked (invalid) > closed (at/after cutoff) > open."""
    seats = state["boats"][trip["boat"]]["seats"]
    occupied = occupied_seats(state, trip["id"])
    issues = validate_trip(state, trip)
    is_open = booking_open(state, trip)
    status = "cancelled" if trip.get("status") != "offered" else "blocked" if issues else ("open" if is_open else "closed")
    example = bool(issues) and trip.get("source") != "manual" and \
        trip.get("validation_example", trip["id"] in SEEDED_VALIDATION_EXAMPLES)
    return {**trip, "seats": seats, "occupied": occupied, "free": seats - occupied,
            "issues": issues, "valid": not issues, "booking_open": is_open, "booking_status": status,
            "locked": not is_open, "validation_example": example,
            "reservations": [r for r in active_reservations(state, trip["id"])]}
