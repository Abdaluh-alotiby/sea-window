"""F2 Disruption Recovery: affected commitments, bounded recovery proposals, independent validation.

Policy (demo, stated in the UI): affected requests are processed by explicit priority, then deadline.
Options per request are compared by (1) fewer changes to unaffected commitments, (2) less added boat time,
(3) earlier arrival: join a valid departure unchanged; a new recovery departure at bounded candidate times;
or retime a departure carrying other commitments. Bounded search, not a day-wide optimiser.
"""
from __future__ import annotations

import copy

from . import domain as d

DISRUPTION_CODES = ("boat_unavailable", "restriction")


def _dur(t):
    return t["return"] - t["board"]


def _brief(t):
    return {k: t[k] for k in ("id", "boat", "destination", "board", "depart", "arrive", "unload_end", "return")}


def affected_commitments(state):
    out = []
    for res in d.active_reservations(state):
        trip = d.find(state["trips"], res["trip_id"])
        if not trip or trip.get("status") != "offered":
            continue
        issues = [i for i in d.validate_trip(state, trip) if i["code"] in DISRUPTION_CODES]
        if issues:
            out.append({"reservation_id": res["id"], "request_id": res["request_id"], "trip_id": trip["id"],
                        "passengers": res["passengers"], "issues": issues, "locked": not d.booking_open(state, trip)})
    return out


def _candidates(state, boat_id, req, original):
    boat = state["boats"][boat_id]
    c = {req["ready"], boat["available_from"], state["clock"] + 1, original}
    for dz in state.get("disruptions", []):
        if dz.get("removed_at"):
            continue
        if dz["kind"] == "boat_unavailable" and dz["target"] == boat_id:
            c.add(dz["end"])
        if dz["kind"] == "restriction" and dz["target"] == req["destination"]:
            c.add(dz["end"] - d.BOARDING_MIN)
    for t in state["trips"]:
        if t["boat"] == boat_id and t.get("status") == "offered":
            c.add(t["return"])
    return sorted(x for x in c if x is not None and state["clock"] < x < 24 * 60 and x >= req["ready"])


def _fits(state, t, req):
    return d.booking_open(state, t) and req["ready"] <= t["board"] and t["arrive"] <= req["deadline"]


def _free(state, t):
    return state["boats"][t["boat"]]["seats"] - d.occupied_seats(state, t["id"])


def propose(state):
    work = copy.deepcopy(state)
    affected = affected_commitments(state)
    exceptions = [a for a in affected if a["locked"]]
    todo = [a for a in affected if not a["locked"]]
    disrupted = sorted({a["trip_id"] for a in todo})
    for a in todo:
        d.find(work["reservations"], a["reservation_id"])["status"] = "released"
    for tid in disrupted:
        d.find(work["trips"], tid)["status"] = "disrupted"
    reqs = {r["id"]: r for r in state["requests"]}
    todo.sort(key=lambda a: (d.PRIORITY_RANK[reqs[a["request_id"]]["priority"]], reqs[a["request_id"]]["deadline"],
                             a["request_id"]))
    changes, new_trips, retimes, unresolved = [], [], [], []
    for a in todo:
        req, orig = reqs[a["request_id"]], d.find(state["trips"], a["trip_id"])
        pax, opts = req["passengers"], []
        for t in work["trips"]:                                   # 1. join unchanged
            if t.get("status") == "offered" and t["destination"] == req["destination"] and not d.validate_trip(work, t) \
                    and _fits(work, t, req) and _free(work, t) >= pax:
                opts.append(((0, 0, t["arrive"]), "join_new" if t.get("proposed") else "join", t, None))
        for boat_id, boat in state["boats"].items():              # 2. new recovery departure
            if boat["seats"] < pax:
                continue
            for b in _candidates(work, boat_id, req, orig["board"]):
                t = {"id": "NEW", "boat": boat_id, "destination": req["destination"], "status": "offered",
                     **d.derive_timeline(req["destination"], b)}
                if not d.validate_trip(work, t) and _fits(work, t, req):
                    opts.append(((0, _dur(t), t["arrive"]), "new", t, None))
                    break
        for t in work["trips"]:                                   # 3. retime a departure with other bookings
            others = d.active_reservations(work, t["id"])
            if t.get("status") != "offered" or t.get("proposed") or t["destination"] != req["destination"] \
                    or not others or not d.booking_open(work, t) \
                    or state["boats"][t["boat"]]["seats"] < pax + sum(r["passengers"] for r in others):
                continue
            for b in _candidates(work, t["boat"], req, t["board"]):
                if b == t["board"]:
                    continue
                moved = {**t, **d.derive_timeline(t["destination"], b)}
                trial = copy.deepcopy(work)
                trial["trips"] = [moved if x["id"] == t["id"] else x for x in trial["trips"]]
                if not d.validate_trip(trial, moved) and _fits(trial, moved, req) \
                        and all(_fits(trial, moved, reqs[r["request_id"]]) for r in others):
                    opts.append(((len(others), 0, moved["arrive"]), "retime", moved, t))
                    break
        if not opts:
            unresolved.append({"request_id": req["id"], "passengers": pax, "from": _brief(orig),
                               "reasons": _explain(work, req)})
            continue
        opts.sort(key=lambda o: o[0])
        _, kind, target, before = opts[0]
        if kind == "new":
            target = {**target, "id": f"NEW-{len(new_trips) + 1}", "proposed": True}
            work["trips"].append(target)
            new_trips.append(_brief(target))
        elif kind == "retime":
            work["trips"] = [target if x["id"] == target["id"] else x for x in work["trips"]]
            retimes.append({"trip_id": target["id"], "from": _brief(before), "to": _brief(target),
                            "unaffected_changed": [r["request_id"] for r in d.active_reservations(work, target["id"])]})
        work["reservations"].append({"id": f"P{len(changes)}", "request_id": req["id"], "trip_id": target["id"],
                                     "passengers": pax, "status": "active"})
        changes.append({"request_id": req["id"], "passengers": pax, "kind": kind, "from": _brief(orig),
                        "to": _brief(target), "deadline": req["deadline"]})
    removed = [d.find(state["trips"], tid) for tid in disrupted]
    p = {"changes": changes, "new_trips": new_trips, "retimes": retimes, "unresolved": unresolved,
         "exceptions": [{"request_id": a["request_id"], "trip_id": a["trip_id"], "issues": a["issues"]} for a in exceptions],
         "disrupted_trips": disrupted,
         "metrics": {"affected": len(affected), "recovered": len(changes), "unresolved": len(unresolved),
                     "passengers_recovered": sum(c["passengers"] for c in changes),
                     "new_departures": len(new_trips), "added_boat_minutes": sum(_dur(t) for t in new_trips),
                     "cancelled_departures": len(removed), "removed_boat_minutes": sum(_dur(t) for t in removed),
                     "unaffected_changed": sum(len(r["unaffected_changed"]) for r in retimes)}}
    post = apply_proposal(state, p)
    p["metrics"]["net_boat_minutes"] = (sum(_dur(t) for t in post["trips"] if t.get("status") == "offered")
                                        - sum(_dur(t) for t in state["trips"] if t.get("status") == "offered"))
    p["validation"] = validate_proposal(state, p)
    return p


def _explain(work, req):
    out = []
    for t in work["trips"]:
        if t.get("status") == "offered" and t["destination"] == req["destination"]:
            b = d.trip_blockers(work, req, t)
            if b:
                out.append(d.reason("join_blocked", trip_id=t["id"], reasons=b))
    for boat_id, boat in work["boats"].items():
        if boat["seats"] < req["passengers"]:
            out.append(d.reason("boat_too_small", boat=boat_id, seats=boat["seats"], needed=req["passengers"]))
            continue
        found = False
        for b in range(max(work["clock"] + 1, req["ready"]), 23 * 60, 5):
            t = {"id": "X", "boat": boat_id, "destination": req["destination"], "status": "offered",
                 **d.derive_timeline(req["destination"], b)}
            if not d.validate_trip(work, t):
                out.append(d.reason("earliest_departure", boat=boat_id, board=t["board"], arrive=t["arrive"],
                                    deadline=req["deadline"]))
                found = True
                break
        if not found:   # report the real checks that fail for this boat's first possible departure
            outs = [x["end"] for x in work.get("disruptions", []) if not x.get("removed_at")
                    and x["kind"] == "boat_unavailable" and x["target"] == boat_id and x["end"] > work["clock"]]
            b0 = max([work["clock"] + 1, req["ready"], boat["available_from"]] + outs)
            probe = {"id": "X", "boat": boat_id, "destination": req["destination"], "status": "offered",
                     **d.derive_timeline(req["destination"], b0)}
            out.append(d.reason("probe_blocked", boat=boat_id, board=b0, arrive=probe["arrive"], ret=probe["return"], deadline=req["deadline"],
                                issues=d.validate_trip(work, probe)))
    return out


def apply_proposal(state, p):
    post, idmap = copy.deepcopy(state), {}
    for t in p["new_trips"]:
        n = post["counters"]["trip"]
        post["counters"]["trip"] = n + 1
        idmap[t["id"]] = f"T-{n}"
        post["trips"].append({**t, "id": idmap[t["id"]], "status": "offered", "source": "recovery"})
    for r in p["retimes"]:
        trip = d.find(post["trips"], r["trip_id"])
        trip.update({k: r["to"][k] for k in ("board", "depart", "arrive", "unload_end", "return")})
    gone = {c["request_id"] for c in p["changes"]} | {u["request_id"] for u in p["unresolved"]}
    for res in d.active_reservations(post):
        if res["request_id"] in gone and res["trip_id"] in p["disrupted_trips"]:
            res["status"], res["release_kind"] = "released", "disruption"
    for tid in p["disrupted_trips"]:
        d.find(post["trips"], tid)["status"] = "cancelled_disruption"
    for c in p["changes"]:
        n = post["counters"]["reservation"]
        post["counters"]["reservation"] = n + 1
        post["reservations"].append({"id": f"RES-{n}", "request_id": c["request_id"],
                                     "trip_id": idmap.get(c["to"]["id"], c["to"]["id"]),
                                     "passengers": c["passengers"], "status": "active", "source": "recovery"})
    return post


def validate_proposal(state, p):
    """Independent recheck of the whole resulting plan."""
    issues = []
    if p["exceptions"]:
        issues.append(d.reason("locked_trip_conflict", count=len(p["exceptions"])))
    post = apply_proposal(state, p)
    count = {}
    for res in d.active_reservations(post):
        count[res["request_id"]] = count.get(res["request_id"], 0) + 1
        trip, req = d.find(post["trips"], res["trip_id"]), d.find(post["requests"], res["request_id"])
        if trip.get("status") != "offered":
            continue
        for i in d.validate_trip(post, trip):
            issues.append(d.reason("plan_trip_invalid", trip_id=trip["id"], issue=i))
        if req["ready"] > trip["board"] or trip["arrive"] > req["deadline"]:
            issues.append(d.reason("plan_window_violation", request_id=req["id"]))
    issues += [d.reason("plan_duplicate_allocation", request_id=r) for r, n in count.items() if n > 1]
    covered = {c["request_id"] for c in p["changes"]} | {u["request_id"] for u in p["unresolved"]} \
        | {e["request_id"] for e in p["exceptions"]}
    issues += [d.reason("plan_affected_omitted", request_id=a["request_id"])
               for a in affected_commitments(state) if a["request_id"] not in covered]
    return issues


def snapshot(state):
    return {"trips": [_brief(t) | {"status": t.get("status")} for t in state["trips"]],
            "reservations": [{k: r[k] for k in ("id", "request_id", "trip_id", "passengers")}
                             for r in d.active_reservations(state)]}
