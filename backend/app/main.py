"""Sea Window API (Phase 1: F1 Booking and Waitlist Allocation) and static React host."""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import urllib.error
import urllib.request
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Path as PathParam, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator
from pymongo import MongoClient

from . import domain as d
from . import additional as ad
from . import recovery as rc
from .store import op_assess_trip, op_approve_trip_proposal, op_reject_trip_proposal
from .store import op_save_boat
from .store import op_add_disruption, op_approve_proposal, op_generate_proposal, op_reject_proposal, op_remove_disruption
from .store import DomainError, NotFound, SessionStore, StaleState, hm, op_add_trip, op_cancel_demand, \
    op_confirm_request, op_create_request, op_edit_request, op_release_reservation, op_reserve, op_set_clock

APP_VERSION = (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or os.environ.get("RAILWAY_DEPLOYMENT_ID")
               or os.environ.get("APP_VERSION") or "local")[:12]
STATIC_DIR = Path(os.environ.get("STATIC_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
SID = r"^[A-Za-z0-9_-]{8,40}$"
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    uri = os.environ.get("MONGODB_URI") or os.environ.get("MONGO_URL") or "mongodb://localhost:27017"
    client = MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=False)
    db = client[os.environ.get("MONGODB_DB", "seawindow")]
    app.state.client = client
    app.state.store = SessionStore(db["sessions"])
    yield   # repeat-safe startup: nothing is reset or seeded here
    client.close()


app = FastAPI(title="Sea Window", version="phase-1", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError):
    fields = [".".join(str(p) for p in e.get("loc", [])[1:]) for e in exc.errors()]
    return JSONResponse(status_code=422, content={"error": {"code": "invalid_input", "params": {"fields": fields}}})


def store(request: Request) -> SessionStore:
    return request.app.state.store


# ---------------------------------------------------------------- input models

def _time(value: str) -> int:
    if not isinstance(value, str) or not TIME_RE.match(value):
        raise ValueError("time must be HH:MM (24-hour)")
    return hm(value)


class Mutation(BaseModel):
    expected_revision: int
    idempotency_key: str = Field(min_length=8, max_length=80)
    actor: str = Field(default="Coordinator", max_length=40)


def _minutes_or_raw(value: str | None):
    """Valid HH:MM -> minutes; empty -> None (missing); anything else is passed through so the
    domain check reports it as a malformed value on that specific field."""
    if value is None or value.strip() == "":
        return None
    return hm(value) if TIME_RE.match(value.strip()) else value


class RequestFields(BaseModel):
    """Drafts may omit fields; the domain layer decides what is required (on confirmation)."""
    label: str = Field(default="", max_length=60)
    origin: str = "Harbour"
    destination: str | None = None
    date: str | None = None
    passengers: int | None = None
    ready: str | None = Field(default=None, max_length=10)
    deadline: str | None = Field(default=None, max_length=10)
    priority: Literal["normal", "high"] = "normal"

    def as_state(self) -> dict:
        blank = lambda v: None if v is None or str(v).strip() == "" else v  # noqa: E731
        return {"label": self.label.strip(), "origin": self.origin, "destination": blank(self.destination),
                "date": blank(self.date), "passengers": self.passengers,
                "ready": _minutes_or_raw(self.ready), "deadline": _minutes_or_raw(self.deadline),
                "priority": self.priority}


class CreateRequest(Mutation):
    request: RequestFields
    confirm: bool = False
    acknowledge_warnings: bool = False


class EditRequest(Mutation):
    request: RequestFields
    confirm: bool = False
    acknowledge_warnings: bool = False


class ConfirmRequest(Mutation):
    acknowledge_warnings: bool = False


class Reserve(Mutation):
    request_id: str
    trip_id: str


class AddTrip(Mutation):
    boat: str
    destination: str
    board: str

    @field_validator("board")
    @classmethod
    def check_time(cls, v):
        _time(v)
        return v


class SetClock(Mutation):
    clock: str

    @field_validator("clock")
    @classmethod
    def check_time(cls, v):
        _time(v)
        return v


# ---------------------------------------------------------------- views and errors

def session_view(doc: dict) -> dict:
    state = doc["state"]
    return {
        "session_id": doc["_id"], "revision": doc["revision"], "scenario": state["scenario"],
        "date": state["date"], "clock": state["clock"], "boats": state["boats"],
        "restrictions": state["restrictions"], "rules": {
            "boarding": d.BOARDING_MIN, "unloading": d.UNLOADING_MIN, "travel": d.TRAVEL_MIN},
        "trips": [d.trip_view(state, t) for t in state["trips"]],
        "requests": [d.request_view(state, r) for r in state["requests"]],
        "offers": d.offers(state),
        "input_revision": state.get("input_revision", 1),
        "disruptions": state.get("disruptions", []),
        "affected": rc.affected_commitments(state),
        "proposals": [{**p, "outdated": p["status"] == "pending" and p["source_input_revision"] != state.get("input_revision", 1)}
                      for p in reversed(state.get("proposals", []))],
        "demand": ad.demand_overview(state),
        "trip_proposals": [{**p, "outdated": p["status"] == "pending" and p["source_input_revision"] != state.get("input_revision", 1)}
                           for p in reversed(state.get("trip_proposals", []))],
        "ai_enabled": bool(ai_config()[0]),
        "plan_versions": [{k: v[k] for k in ("version", "at", "proposal_id")} for v in reversed(state.get("plan_versions", []))],
        "audit": doc.get("audit", [])[-15:][::-1],
        "version": APP_VERSION,
    }


def error(status: int, code: str, doc: dict | None = None, **params) -> JSONResponse:
    body = {"error": {"code": code, "params": params}}
    if doc is not None:
        body["view"] = session_view(doc)
    return JSONResponse(status_code=status, content=body)


def run(request: Request, sid: str, body: Mutation, action: str, fn):
    st = store(request)
    try:
        result, doc, replayed = st.mutate(sid, body.expected_revision, body.idempotency_key, action,
                                          body.actor, fn)
    except NotFound:
        return error(404, "session_not_found")
    except StaleState:
        return error(409, "stale_revision", st.get(sid), expected=body.expected_revision)
    except DomainError as exc:
        return error(exc.status, exc.code, st.get(sid), **exc.params)
    return {"result": result, "replayed": replayed, "view": session_view(doc)}


# ---------------------------------------------------------------- routes

@app.get("/api/health")
def health(request: Request):
    try:
        request.app.state.client.admin.command("ping")
    except Exception:  # noqa: BLE001 - readiness must fail closed
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": "unreachable"})
    return {"status": "ok", "database": "ok", "phase": 4, "ai": bool(ai_config()[0]), "version": APP_VERSION}


class NewSession(BaseModel):
    scenario: Literal["f1-booking", "f2-recovery", "f3-additional"] = "f1-booking"


@app.post("/api/sessions", status_code=201)
def create_session(request: Request, body: NewSession | None = None):
    return session_view(store(request).create_session((body or NewSession()).scenario))


class AddDisruption(Mutation):
    kind: Literal["boat_unavailable", "restriction"]
    target: str
    start: str
    end: str
    reason: str = Field(default="", max_length=80)

    @field_validator("start", "end")
    @classmethod
    def check_time(cls, v):
        _time(v)
        return v


@app.post("/api/sessions/{sid}/disruptions")
def add_disruption(request: Request, body: AddDisruption, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "add_disruption",
               lambda s: op_add_disruption(s, body.kind, body.target, hm(body.start), hm(body.end), body.reason))


class SaveBoat(Mutation):
    boat_id: str | None = Field(default=None, max_length=2)
    seats: int
    available_from: str
    available_until: str

    @field_validator("available_from", "available_until")
    @classmethod
    def check_time(cls, v):
        _time(v)
        return v


@app.post("/api/sessions/{sid}/boats")
def save_boat(request: Request, body: SaveBoat, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "save_boat", lambda s: op_save_boat(
        s, body.boat_id, body.seats, hm(body.available_from), hm(body.available_until)))


@app.post("/api/sessions/{sid}/disruptions/{did}/remove")
def remove_disruption(request: Request, body: Mutation, did: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, f"remove_disruption:{did}", lambda s: op_remove_disruption(s, did))


@app.post("/api/sessions/{sid}/proposals")
def generate_proposal(request: Request, body: Mutation, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "generate_proposal", op_generate_proposal)


@app.post("/api/sessions/{sid}/proposals/{pid}/approve")
def approve_proposal(request: Request, body: Mutation, pid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, f"approve_proposal:{pid}", lambda s: op_approve_proposal(s, pid))


@app.post("/api/sessions/{sid}/proposals/{pid}/reject")
def reject_proposal(request: Request, body: Mutation, pid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, f"reject_proposal:{pid}", lambda s: op_reject_proposal(s, pid))


class AssessTrip(Mutation):
    boat: str = Field(max_length=2)
    destination: Literal["North", "East", "South"]
    depart: str
    expected_input_revision: int | None = None    # set when reviewing an option from a boat comparison

    @field_validator("depart")
    @classmethod
    def check_time(cls, v):
        _time(v)
        return v


@app.post("/api/sessions/{sid}/trip-proposals")
def assess_trip(request: Request, body: AssessTrip, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "assess_trip",
               lambda s: op_assess_trip(s, body.boat, body.destination, hm(body.depart), body.expected_input_revision))


class CompareTrips(BaseModel):
    destination: Literal["North", "East", "South"]
    depart: str

    @field_validator("depart")
    @classmethod
    def check_time(cls, v):
        _time(v)
        return v


@app.post("/api/sessions/{sid}/trip-compare")
def compare_trips(request: Request, body: CompareTrips, sid: str = PathParam(pattern=SID)):
    """Read-only: assesses every boat at one destination and time. Creates, reserves and approves nothing."""
    try:
        doc = store(request).get(sid)
    except NotFound:
        return error(404, "session_not_found")
    state = doc["state"]
    return {"comparison": {**ad.compare(state, body.destination, hm(body.depart)), "destination": body.destination,
                           "depart": body.depart, "input_revision": state.get("input_revision", 1),
                           "revision": doc["revision"]}}


@app.post("/api/sessions/{sid}/trip-proposals/{pid}/approve")
def approve_trip_proposal(request: Request, body: Mutation, pid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, f"approve_trip_proposal:{pid}", lambda s: op_approve_trip_proposal(s, pid))


@app.post("/api/sessions/{sid}/trip-proposals/{pid}/reject")
def reject_trip_proposal(request: Request, body: Mutation, pid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, f"reject_trip_proposal:{pid}", lambda s: op_reject_trip_proposal(s, pid))


# ---------------------------------------------------------------- FAI: AI request assistant (separate bonus)
# Flow: browser -> POST /ai/drafts -> backend calls the n8n webhook over HTTPS with a shared-secret header ->
# n8n calls OpenAI with the credential stored in n8n -> n8n posts the draft to /api/ai/callback with the same
# header. The draft is only shown in the editable request form; a person must confirm it. Nothing here books,
# recovers or approves anything, and F1/F2/F3 work without it. Secrets come only from environment variables.
AI_MAX_MESSAGE = 1000
AI_MAX_JOBS_PER_SESSION = 30
AI_TIMEOUT_S = 60
AI_TIME_RE = re.compile(r"^\d{1,2}(:\d{2})?\s*(am|pm|a\.m\.|p\.m\.|ص|م|صباحا|صباحًا|مساء|مساءً|ظهرا|ظهرًا)?$", re.I)


def ai_config():
    url, secret = os.environ.get("N8N_WEBHOOK_URL"), os.environ.get("AI_SHARED_SECRET")
    return (url, secret) if url and secret else (None, None)


def ai_jobs(request: Request):
    return request.app.state.client[os.environ.get("MONGODB_DB", "seawindow")]["ai_jobs"]


def _clean_draft(raw: dict, message: str, planning_date: str) -> dict:
    """Deterministic checks on the model output. Unknown or malformed values become empty (never guessed)."""
    raw = raw if isinstance(raw, dict) else {}
    draft = raw.get("draft") if isinstance(raw.get("draft"), dict) else {}
    label = draft.get("label")
    out = {"label": label.strip()[:60] if isinstance(label, str) else "",
           "origin": "Harbour",
           "destination": draft.get("destination") if draft.get("destination") in d.DESTINATIONS else "",
           "date": draft.get("date") if isinstance(draft.get("date"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", draft["date"]) else "",
           "passengers": draft.get("passengers") if isinstance(draft.get("passengers"), int) and 1 <= draft["passengers"] <= 999 else "",
           "priority": draft.get("priority") if draft.get("priority") in ("normal", "high") else "normal"}
    for k in ("ready", "deadline"):
        v = draft.get(k)
        out[k] = v.strip() if isinstance(v, str) and AI_TIME_RE.match(v.strip()) else ""
    notes = []
    if out["date"] and out["date"] != planning_date:
        notes.append({"code": "ai_other_date", "params": {"date": out["date"], "planning": planning_date}})
    missing = [k for k in ("destination", "date", "passengers", "ready", "deadline") if out[k] in ("", None)]
    clar = [c.strip()[:200] for c in raw.get("clarifications", []) if isinstance(c, str) and c.strip()][:5] \
        if isinstance(raw.get("clarifications"), list) else []
    evidence = []
    ev = raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {}
    for k, q in list(ev.items())[:8]:
        if isinstance(q, str) and q.strip():
            evidence.append({"field": str(k)[:20], "quote": q.strip()[:120], "found": q.strip() in message})
    return {"draft": out, "missing": missing, "clarifications": clar, "evidence": evidence, "notes": notes}


class AiDraftIn(BaseModel):
    message: str = Field(min_length=3, max_length=AI_MAX_MESSAGE)
    lang: Literal["en", "ar"] = "en"


@app.post("/api/sessions/{sid}/ai/drafts")
def ai_draft(request: Request, body: AiDraftIn, sid: str = PathParam(pattern=SID)):
    url, secret = ai_config()
    if not url:
        return error(503, "ai_disabled")
    try:
        doc = store(request).get(sid)
    except NotFound:
        return error(404, "session_not_found")
    jobs = ai_jobs(request)
    if jobs.count_documents({"session_id": sid}) >= AI_MAX_JOBS_PER_SESSION:
        return error(429, "ai_limit", limit=AI_MAX_JOBS_PER_SESSION)
    job_id = secrets.token_urlsafe(12)
    now = datetime.now(timezone.utc)
    jobs.insert_one({"_id": job_id, "session_id": sid, "status": "pending", "message": body.message,
                     "lang": body.lang, "created_at": now})
    host = os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    callback = f"https://{host}/api/ai/callback" if host else str(request.base_url).rstrip("/") + "/api/ai/callback"
    payload = json.dumps({"job_id": job_id, "message": body.message, "lang": body.lang,
                          "planning_date": doc["state"]["date"], "callback_url": callback}).encode()
    req = urllib.request.Request(url, data=payload, method="POST",
                                 headers={"Content-Type": "application/json", "X-Sea-Window-Token": secret})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:   # noqa: S310 - fixed HTTPS URL from server config
            ok = 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        ok = False
    if not ok:
        jobs.update_one({"_id": job_id}, {"$set": {"status": "error", "error": "ai_unreachable"}})
        return error(502, "ai_unreachable", job_id=job_id)
    return {"job_id": job_id, "status": "pending"}


@app.get("/api/sessions/{sid}/ai/drafts/{job_id}")
def ai_draft_status(request: Request, job_id: str, sid: str = PathParam(pattern=SID)):
    job = ai_jobs(request).find_one({"_id": job_id, "session_id": sid})
    if job is None:
        return error(404, "ai_job_not_found")
    status = job["status"]
    created = job["created_at"].replace(tzinfo=timezone.utc) if job["created_at"].tzinfo is None else job["created_at"]
    if status == "pending" and (datetime.now(timezone.utc) - created).total_seconds() > AI_TIMEOUT_S:
        status = "timeout"
    return {"job_id": job_id, "status": status, "message": job["message"], "result": job.get("result"),
            "error": job.get("error")}


@app.post("/api/ai/callback")
async def ai_callback(request: Request):
    _, secret = ai_config()
    token = request.headers.get("X-Sea-Window-Token", "")
    if not secret or not hmac.compare_digest(token.encode(), secret.encode()):
        return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "params": {}}})
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(status_code=400, content={"error": {"code": "bad_json", "params": {}}})
    jobs = ai_jobs(request)
    job = jobs.find_one({"_id": str(body.get("job_id", ""))[:40]})
    if job is None:
        return JSONResponse(status_code=404, content={"error": {"code": "ai_job_not_found", "params": {}}})
    if job["status"] != "pending":
        return {"ok": True, "noop": True}
    if body.get("error"):
        jobs.update_one({"_id": job["_id"]}, {"$set": {"status": "error", "error": "ai_bad_output"}})
        return {"ok": True}
    planning = store(request).get(job["session_id"])["state"]["date"]
    result = _clean_draft(body, job["message"], planning)
    jobs.update_one({"_id": job["_id"]}, {"$set": {"status": "done", "result": result,
                                                    "completed_at": datetime.now(timezone.utc)}})
    return {"ok": True}


@app.get("/api/sessions/{sid}")
def get_session(request: Request, sid: str = PathParam(pattern=SID)):
    try:
        return session_view(store(request).get(sid))
    except NotFound:
        return error(404, "session_not_found")


@app.post("/api/sessions/{sid}/requests")
def create_request(request: Request, body: CreateRequest, sid: str = PathParam(pattern=SID)):
    fields = body.request.as_state()
    return run(request, sid, body, "create_request",
               lambda s: op_create_request(s, fields, body.confirm, body.acknowledge_warnings))


@app.put("/api/sessions/{sid}/requests/{rid}")
def edit_request(request: Request, body: EditRequest, rid: str, sid: str = PathParam(pattern=SID)):
    fields = body.request.as_state()
    return run(request, sid, body, "edit_request",
               lambda s: op_edit_request(s, rid, fields, body.confirm, body.acknowledge_warnings))


@app.post("/api/sessions/{sid}/requests/{rid}/confirm")
def confirm_request(request: Request, body: ConfirmRequest, rid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "confirm_request",
               lambda s: op_confirm_request(s, rid, body.acknowledge_warnings))


@app.post("/api/sessions/{sid}/requests/{rid}/release")
def release_reservation(request: Request, body: Mutation, rid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "release_reservation", lambda s: op_release_reservation(s, rid))


@app.post("/api/sessions/{sid}/requests/{rid}/cancel")
def cancel_demand(request: Request, body: Mutation, rid: str, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "cancel_demand", lambda s: op_cancel_demand(s, rid))


@app.post("/api/sessions/{sid}/reservations")
def reserve(request: Request, body: Reserve, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, f"reserve:{body.request_id}:{body.trip_id}",
               lambda s: op_reserve(s, body.request_id, body.trip_id))


@app.post("/api/sessions/{sid}/trips")
def add_trip(request: Request, body: AddTrip, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "add_trip", lambda s: op_add_trip(s, body.boat, body.destination, hm(body.board)))


@app.post("/api/sessions/{sid}/clock")
def set_clock(request: Request, body: SetClock, sid: str = PathParam(pattern=SID)):
    return run(request, sid, body, "set_clock", lambda s: op_set_clock(s, hm(body.clock)))


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_not_found(rest: str):
    return error(404, "not_found")


# ---------------------------------------------------------------- React app (SPA fallback after /api)

@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    index = STATIC_DIR / "index.html"
    if path:
        candidate = (STATIC_DIR / path).resolve()
        if candidate.is_file() and STATIC_DIR.resolve() in candidate.parents:
            return FileResponse(candidate)
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return JSONResponse(status_code=503, content={"error": {"code": "frontend_not_built", "params": {}}})
