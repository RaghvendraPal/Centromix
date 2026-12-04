import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..core import agent, guard, llm
from ..core.auth import get_current_user
from ..core.db import SessionLocal
from ..core.models import ChatSession, User
from ..llm_providers import all_specs
from .schemas import AUTHED, ChatOut, Out, errors

router = APIRouter(tags=["chat"], responses={**AUTHED, **errors(503)})


# ---- stateless chat (kept for API users) ------------------------------------------------------------------------------
class ChatIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"messages": [{"role": "user", "content": "Summarize my Webex mentions today"}]}]})
    messages: list[dict]  # full history; the last item is the new user message
    approve: bool | None = None  # answer to a previous needs_confirmation
    provider: str | None = Field(None, description="LLM provider id; default: the active one.")


@router.post("/chat", response_model=ChatOut, summary="Chat with the agent (stateless)",
             description="Runs the tool-calling agent over every enabled, connected MCP. Stateless: send the full `messages` "
                         "history each time. When the agent wants to run a write action the response has "
                         "`status: needs_confirmation` and `pending`; call again with the returned `messages` and "
                         "`approve: true|false`. The UI uses the saved sessions below instead.")
async def chat(body: ChatIn, request: Request):
    return await agent.chat(body.messages, request.app.state.manager, request.app.state.registry, body.approve, body.provider)


# ---- providers a user can pick -----------------------------------------------------------------------------------------
class ChatProviderOut(Out):
    id: str
    label: str
    active: bool = Field(description="True for the provider the admin made the default.")


@router.get("/chat/providers", response_model=list[ChatProviderOut], summary="LLM providers available for chat",
            description="Only providers that are fully configured (every required field set), default first. No secrets.")
def providers():
    active = llm.active_id()
    out = []
    for pid, spec in all_specs().items():
        cfg = llm.saved_values(pid)
        if all(cfg.get(f.name) for f in spec.fields if f.required):
            out.append({"id": pid, "label": spec.label, "active": pid == active})
    return sorted(out, key=lambda p: (not p["active"], p["label"]))


# ---- saved sessions ---------------------------------------------------------------------------------------------------
class SessionBrief(Out):
    id: str
    title: str
    provider: str
    updated_at: datetime


class SessionOut(SessionBrief):
    messages: list[dict]
    pending: list[dict] | None = None
    routes: dict[str, dict] = Field(default_factory=dict, description="Per user message (by its index in `messages`): the agents "
                                    "that handled it, `{agents: [id], reason, mode}`. `mode` is `routed`, `single` or `fallback`.")


class SendIn(BaseModel):
    message: str | None = Field(None, description="The new user message. Omit when answering an approval request.")
    approve: bool | None = Field(None, description="Answer to a pending write action.")
    provider: str | None = Field(None, description="Use this provider from now on in this session.")
    voice: bool = Field(False, description="The message was spoken and the answer will be read aloud: the assistant answers in a few short, plain sentences.")


class CreateIn(BaseModel):
    provider: str | None = None


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=400, description="What Remi said (a greeting, or asking whether there is anything else).")


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


def _mine(db, sid: str, user: User) -> ChatSession:
    row = db.get(ChatSession, sid)
    if not row or row.user_id != user.id:  # someone else's session looks the same as a missing one
        raise HTTPException(404, "chat session not found")
    return row


@router.get("/chat/sessions", response_model=list[SessionBrief], summary="My chat sessions",
            description="The signed-in user's saved sessions, most recently used first.")
def list_sessions(user: User = Depends(get_current_user)):
    with SessionLocal() as db:
        rows = db.query(ChatSession).filter(ChatSession.user_id == user.id).order_by(ChatSession.updated_at.desc()).all()
        return [SessionBrief(id=r.id, title=r.title, provider=r.provider, updated_at=r.updated_at) for r in rows]


@router.post("/chat/sessions", response_model=SessionOut, status_code=201, summary="Start a new chat session",
             description="Creates an empty session for the signed-in user. `provider` sets which LLM it starts with (optional).")
def create_session(body: CreateIn, user: User = Depends(get_current_user)):
    with SessionLocal() as db:
        row = ChatSession(id=uuid.uuid4().hex, user_id=user.id, provider=body.provider or "", messages=[])
        db.add(row)
        db.commit()
        return SessionOut(id=row.id, title=row.title, provider=row.provider, updated_at=row.updated_at, messages=[], pending=None)


@router.get("/chat/sessions/{sid}", response_model=SessionOut, responses=errors(404), summary="Open a chat session",
            description="The full saved history (including tool calls) and any write actions waiting for approval.")
def get_session(sid: str, user: User = Depends(get_current_user)):
    with SessionLocal() as db:
        r = _mine(db, sid, user)
        return SessionOut(id=r.id, title=r.title, provider=r.provider, updated_at=r.updated_at, messages=r.messages, pending=r.pending, routes=r.routes or {})


@router.patch("/chat/sessions/{sid}", response_model=SessionBrief, responses=errors(404), summary="Rename a chat session",
               description="Changes the title shown in the sessions list. Only the owner of the session can do this.")
def rename_session(sid: str, body: RenameIn, user: User = Depends(get_current_user)):
    with SessionLocal() as db:
        r = _mine(db, sid, user)
        r.title = body.title.strip()
        db.commit()
        return SessionBrief(id=r.id, title=r.title, provider=r.provider, updated_at=r.updated_at)


@router.delete("/chat/sessions/{sid}", status_code=204, responses=errors(404), summary="Delete a chat session",
               description="Permanently deletes the session and its saved history. Only the owner can do this.")
def delete_session(sid: str, user: User = Depends(get_current_user)):
    with SessionLocal() as db:
        db.delete(_mine(db, sid, user))
        db.commit()


@router.post("/chat/sessions/{sid}/note", response_model=SessionBrief, status_code=201, responses=errors(404),
             summary="Add something Remi said to a session",
             description="Appends a line spoken by the voice assistant (its greeting, \"any further commands?\") as an assistant message, so the whole "
                         "voice conversation is in the same chat. The model is not called.")
def add_note(sid: str, body: NoteIn, user: User = Depends(get_current_user)):
    with SessionLocal() as db:
        r = _mine(db, sid, user)
        r.messages = [*r.messages, {"role": "assistant", "content": [{"type": "text", "text": body.text.strip()}], "voice_note": True}]
        r.updated_at = datetime.utcnow()
        db.commit()
        return SessionBrief(id=r.id, title=r.title, provider=r.provider, updated_at=r.updated_at)


@router.post("/chat/sessions/{sid}/send", response_model=SessionOut, responses=errors(404, 422, 502),
             summary="Send a message in a session",
             description="Appends your message, runs the agent (which may use tools of every connected MCP) with the chosen "
                         "provider, and saves the result. If the agent wants to run a write action the response has "
                         "`pending`; answer with `approve: true|false`. Nothing is saved when the model call fails.")
async def send(sid: str, body: SendIn, request: Request, user: User = Depends(get_current_user)):
    if body.message is None and body.approve is None:
        raise HTTPException(422, "send a `message` or an `approve` answer")
    with SessionLocal() as db:
        r = _mine(db, sid, user)
        messages, pending, provider, title = list(r.messages), r.pending, body.provider or r.provider or None, r.title
        routes_now = dict(r.routes or {})
    if body.message is not None:
        if pending:
            raise HTTPException(422, "answer the pending approval request first")
        messages.append({"role": "user", "content": body.message})
    elif not pending:
        raise HTTPException(422, "nothing is waiting for approval")
    if provider and provider not in all_specs():
        raise HTTPException(422, f"unknown provider '{provider}'")
    last_route = routes_now[max(routes_now, key=int)] if routes_now else {}  # an approval continues with the same skills
    guard.begin()
    for_model = [m for m in messages if not m.get("voice_note")]  # what Remi said aloud is shown in the chat but is not part of what the model reads
    sent = len(for_model)  # the agent appends to this list
    res = await agent.chat(for_model, request.app.state.manager, request.app.state.registry,
                           body.approve if body.message is None else None, provider, last_route.get("skills"), voice=body.voice)
    res = {**res, "messages": [*messages, *res["messages"][sent:]]}
    with SessionLocal() as db:
        r = _mine(db, sid, user)
        r.messages = res["messages"]
        r.pending = res.get("pending") if res["status"] == "needs_confirmation" else None
        masked, held = guard.total(), guard.withheld()
        extra = {"masked": masked, "withheld": held}
        route = {**res["route"], **extra} if res.get("route") else ({"mode": "masked", **extra} if masked or held else None)
        if route and body.message is not None:  # remember which agents handled this request, and how many values were masked
            r.routes = {**(r.routes or {}), str(len(messages) - 1): route}
        r.provider = provider or r.provider
        if title == "New chat" and body.message:
            r.title = " ".join(body.message.split())[:60] or "New chat"
        r.updated_at = datetime.utcnow()
        db.commit()
        return SessionOut(id=r.id, title=r.title, provider=r.provider, updated_at=r.updated_at, messages=r.messages, pending=r.pending, routes=r.routes or {})
