"""FastAPI backend for the DineMate restaurant ordering agent."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, Field

from dinemate import agent


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- API schemas ----------
class MenuItemResponse(BaseModel):
    name: str
    stock: int


class MenuResponse(BaseModel):
    items: list[MenuItemResponse]
    total_stock: int


class ChatMessage(BaseModel):
    id: str
    role: Literal["user", "assistant", "system"]
    content: str
    timestamp: str
    kind: Literal["greeting", "reply", "confirm", "outcome", "error"] = "reply"
    meta: dict[str, Any] | None = None


class WorkflowEvent(BaseModel):
    id: str
    node: str
    label: str
    detail: str
    status: Literal["info", "success", "warning", "error"]
    timestamp: str


class SessionResponse(BaseModel):
    session_id: str
    table_label: str
    status: Literal["awaiting_input", "awaiting_confirmation", "completed"]
    outcome: Literal["served", "human_staff", "cancelled"] | None = None
    prompt: str | None = None
    items: dict[str, int] = Field(default_factory=dict)
    order_attempts: int = 0
    cook_retries: int = 0
    messages: list[ChatMessage] = Field(default_factory=list)
    events: list[WorkflowEvent] = Field(default_factory=list)
    created_at: str
    updated_at: str


class CreateSessionRequest(BaseModel):
    table_label: str | None = Field(default=None, max_length=40)


class SendMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)


class SendMessageResponse(BaseModel):
    session: SessionResponse
    menu: MenuResponse


class HealthResponse(BaseModel):
    status: Literal["ok"]
    model: str
    active_sessions: int
    groq_configured: bool


@dataclass
class _SessionRecord:
    session_id: str
    table_label: str
    status: Literal["awaiting_input", "awaiting_confirmation", "completed"]
    outcome: Literal["served", "human_staff", "cancelled"] | None = None
    prompt: str | None = None
    items: dict[str, int] = field(default_factory=dict)
    order_attempts: int = 0
    cook_retries: int = 0
    messages: list[ChatMessage] = field(default_factory=list)
    events: list[WorkflowEvent] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def to_response(self) -> SessionResponse:
        return SessionResponse(
            session_id=self.session_id,
            table_label=self.table_label,
            status=self.status,
            outcome=self.outcome,
            prompt=self.prompt,
            items=dict(self.items),
            order_attempts=self.order_attempts,
            cook_retries=self.cook_retries,
            messages=list(self.messages),
            events=list(self.events),
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


# ---------- in-memory session store (mirrors InMemorySaver) ----------
logger = logging.getLogger("dinemate.api")
_sessions: dict[str, _SessionRecord] = {}
_table_counter = 0
MAX_SESSIONS = max(1, int(os.getenv("MAX_SESSIONS", "200")))


def _delete_checkpointer_thread(thread_id: str) -> None:
    checkpointer = getattr(agent.app, "checkpointer", None)
    delete_thread = getattr(checkpointer, "delete_thread", None)
    if callable(delete_thread):
        try:
            delete_thread(thread_id)
        except Exception:
            logger.debug("Failed to delete checkpointer thread %s", thread_id, exc_info=True)


def _prune_sessions_if_needed() -> None:
    while len(_sessions) >= MAX_SESSIONS:
        completed = [s for s in _sessions.values() if s.status == "completed"]
        candidates = completed or list(_sessions.values())
        oldest = min(candidates, key=lambda s: s.updated_at)
        _sessions.pop(oldest.session_id, None)
        _delete_checkpointer_thread(oldest.session_id)


def _build_menu_response() -> MenuResponse:
    menu = agent.get_menu()
    items = [MenuItemResponse(name=name, stock=stock) for name, stock in menu.items()]
    return MenuResponse(items=items, total_stock=sum(menu.values()))


def _extract_interrupt_prompt(state_snapshot: Any) -> str | None:
    for task in getattr(state_snapshot, "tasks", ()) or ():
        interrupts = getattr(task, "interrupts", ()) or ()
        if interrupts:
            return str(interrupts[0].value)
    return None


def _nodes_to_events(
    updates: list[dict[str, Any]],
    state_values: dict[str, Any],
) -> list[WorkflowEvent]:
    events: list[WorkflowEvent] = []
    now = _utc_now()
    node_names = [next(iter(chunk.keys())) for chunk in updates if chunk]

    for idx, chunk in enumerate(updates):
        if not chunk:
            continue
        node, payload = next(iter(chunk.items()))
        if node == "__interrupt__":
            continue
        if node == "customer":
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="customer",
                    label="Customer Message",
                    detail=str((payload or {}).get("text", "")),
                    status="info",
                    timestamp=now,
                )
            )
        elif node == "understand":
            reply = (payload or {}).get("reply")
            items = (payload or {}).get("items")
            if items:
                summary = ", ".join(f"{qty}x {dish}" for dish, qty in items.items())
                detail = f"Parsed order: {summary}"
                status: Literal["info", "success", "warning", "error"] = "success"
            elif reply and reply.startswith("Menu:"):
                detail = "Recognized menu inquiry"
                status = "info"
            elif reply:
                detail = "Off-topic or unrecognized order"
                status = "warning"
            else:
                detail = "Customer requested cancellation"
                status = "warning"
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="understand",
                    label="Intent Parsed",
                    detail=detail,
                    status=status,
                    timestamp=now,
                )
            )
        elif node == "check_stock":
            next_node = node_names[idx + 1] if idx + 1 < len(node_names) else ""
            in_stock = next_node != "explain"
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="check_stock",
                    label="Stock Checked",
                    detail="All requested items are in stock"
                    if in_stock
                    else "Insufficient stock or unavailable dish",
                    status="success" if in_stock else "warning",
                    timestamp=now,
                )
            )
        elif node == "explain":
            attempts = (payload or {}).get("order_attempts", state_values.get("order_attempts", 0))
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="explain",
                    label="Order Issue",
                    detail=f"Attempt {attempts}/3 — explained stock or menu gap",
                    status="warning" if attempts < 3 else "error",
                    timestamp=now,
                )
            )
        elif node == "confirm":
            next_node = node_names[idx + 1] if idx + 1 < len(node_names) else ""
            confirmed = next_node == "reserve"
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="confirm",
                    label="Customer Confirmation",
                    detail="Order confirmed by customer"
                    if confirmed
                    else "Customer declined confirmation",
                    status="success" if confirmed else "info",
                    timestamp=now,
                )
            )
        elif node == "reserve":
            next_node = node_names[idx + 1] if idx + 1 < len(node_names) else ""
            reserved = next_node == "cook"
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="reserve",
                    label="Stock Reserved",
                    detail="Reserved all items atomically in SQLite"
                    if reserved
                    else "Stock ran out before reservation",
                    status="success" if reserved else "warning",
                    timestamp=now,
                )
            )
        elif node == "cook":
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="cook",
                    label="Kitchen Cooking",
                    detail="Cooking...",
                    status="info",
                    timestamp=now,
                )
            )
        elif node == "notify":
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="notify",
                    label="Kitchen Notice",
                    detail="Your food will be ready soon.",
                    status="info",
                    timestamp=now,
                )
            )
        elif node == "serve":
            reply = (payload or {}).get("reply")
            if reply:
                events.append(
                    WorkflowEvent(
                        id=uuid4().hex[:10],
                        node="serve",
                        label="Order Served",
                        detail=reply,
                        status="success",
                        timestamp=now,
                    )
                )
            else:
                events.append(
                    WorkflowEvent(
                        id=uuid4().hex[:10],
                        node="serve",
                        label="Serving Failed",
                        detail="Plate failed quality check; checking re-cook",
                        status="warning",
                        timestamp=now,
                    )
                )
        elif node == "retry_check":
            retries = (payload or {}).get("cook_retries")
            if retries is not None:
                events.append(
                    WorkflowEvent(
                        id=uuid4().hex[:10],
                        node="retry_check",
                        label="Re-cook Approved",
                        detail=f"Reserved extra stock for re-cook ({retries}/2)",
                        status="warning",
                        timestamp=now,
                    )
                )
            else:
                events.append(
                    WorkflowEvent(
                        id=uuid4().hex[:10],
                        node="retry_check",
                        label="Re-cook Unavailable",
                        detail="Retry limit reached or out of stock — escalating",
                        status="error",
                        timestamp=now,
                    )
                )
        elif node == "human_staff":
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="human_staff",
                    label="Human Staff Escalation",
                    detail=str((payload or {}).get("reply", "Staff member notified")),
                    status="error",
                    timestamp=now,
                )
            )
        elif node == "goodbye":
            events.append(
                WorkflowEvent(
                    id=uuid4().hex[:10],
                    node="goodbye",
                    label="Session Closed",
                    detail=str((payload or {}).get("reply", "Order ended")),
                    status="warning",
                    timestamp=now,
                )
            )
    return events


def _start_graph_session(thread_id: str) -> tuple[str, dict[str, Any]]:
    config = {"configurable": {"thread_id": thread_id}}
    list(agent.app.stream({}, config, stream_mode="updates"))
    snapshot = agent.app.get_state(config)
    prompt = _extract_interrupt_prompt(snapshot) or "Welcome! What would you like?"
    return prompt, dict(snapshot.values or {})


def _step_graph_session(
    thread_id: str, user_message: str
) -> tuple[list[dict[str, Any]], Any]:
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = agent.app.get_state(config)
    if snapshot.next == ("understand",):
        agent.app.update_state(config, {"text": user_message})
        updates = list(agent.app.stream(None, config, stream_mode="updates"))
    else:
        updates = list(
            agent.app.stream(Command(resume=user_message), config, stream_mode="updates")
        )
    new_snapshot = agent.app.get_state(config)
    return updates, new_snapshot


# ---------- FastAPI app ----------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    agent.init_db()
    yield


app = FastAPI(
    title="DineMate API",
    description="FastAPI backend wrapping the DineMate LangGraph restaurant ordering agent.",
    version="0.1.0",
    lifespan=lifespan,
)

_cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000,https://dine-mate-xi.vercel.app",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    agent.init_db()
    return HealthResponse(
        status="ok",
        model=agent.get_model_name(),
        active_sessions=len(_sessions),
        groq_configured=bool(os.getenv("GROQ_API_KEY")),
    )


@app.get("/api/menu", response_model=MenuResponse)
async def get_menu_endpoint() -> MenuResponse:
    agent.init_db()
    return _build_menu_response()


@app.post("/api/menu/reset", response_model=MenuResponse)
async def reset_menu_endpoint() -> MenuResponse:
    agent.reset_menu()
    return _build_menu_response()


@app.get("/api/sessions", response_model=list[SessionResponse])
async def list_sessions() -> list[SessionResponse]:
    ordered = sorted(
        _sessions.values(), key=lambda s: s.updated_at, reverse=True
    )
    return [s.to_response() for s in ordered]


@app.post("/api/sessions", response_model=SessionResponse, status_code=201)
async def create_session(payload: CreateSessionRequest | None = None) -> SessionResponse:
    global _table_counter
    agent.init_db()
    _prune_sessions_if_needed()
    _table_counter += 1
    session_id = uuid4().hex[:12]
    custom_label = payload.table_label.strip() if payload and payload.table_label else ""
    table_label = custom_label or f"Table {_table_counter}"

    prompt, values = await run_in_threadpool(_start_graph_session, session_id)
    now = _utc_now()
    record = _SessionRecord(
        session_id=session_id,
        table_label=table_label,
        status="awaiting_input",
        prompt=prompt,
        items=dict(values.get("items") or {}),
        order_attempts=int(values.get("order_attempts") or 0),
        cook_retries=int(values.get("cook_retries") or 0),
        messages=[
            ChatMessage(
                id=uuid4().hex[:10],
                role="assistant",
                content=prompt,
                timestamp=now,
                kind="greeting",
            )
        ],
        events=[
            WorkflowEvent(
                id=uuid4().hex[:10],
                node="customer",
                label="Session Started",
                detail=f"{table_label} connected and ready for orders",
                status="info",
                timestamp=now,
            )
        ],
        created_at=now,
        updated_at=now,
    )
    _sessions[session_id] = record
    return record.to_response()


@app.get("/api/sessions/{session_id}", response_model=SessionResponse)
async def get_session(session_id: str) -> SessionResponse:
    record = _sessions.get(session_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return record.to_response()


@app.delete("/api/sessions/{session_id}", status_code=204)
async def delete_session(session_id: str) -> None:
    if session_id not in _sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    _sessions.pop(session_id, None)
    _delete_checkpointer_thread(session_id)


@app.post("/api/sessions/{session_id}/messages", response_model=SendMessageResponse)
async def send_message(
    session_id: str, payload: SendMessageRequest
) -> SendMessageResponse:
    record = _sessions.get(session_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Session not found")

    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Message cannot be empty")

    async with record.lock:
        if record.status == "completed":
            raise HTTPException(
                status_code=409,
                detail="This order session is already completed. Start a new order to continue.",
            )

        try:
            updates, snapshot = await run_in_threadpool(
                _step_graph_session, session_id, text
            )
        except Exception as exc:
            logger.exception("Agent failed while processing message for session %s", session_id)
            raise HTTPException(
                status_code=502,
                detail=f"Agent failed to process message: {exc}",
            ) from exc

        now = _utc_now()
        state_values = dict(snapshot.values or {})
        next_nodes = tuple(getattr(snapshot, "next", ()) or ())
        prompt = _extract_interrupt_prompt(snapshot)

        record.messages.append(
            ChatMessage(
                id=uuid4().hex[:10],
                role="user",
                content=text,
                timestamp=now,
                kind="reply",
            )
        )

        new_events = _nodes_to_events(updates, state_values)
        record.events.extend(new_events)

        record.items = dict(state_values.get("items") or {})
        record.order_attempts = int(state_values.get("order_attempts") or 0)
        record.cook_retries = int(state_values.get("cook_retries") or 0)
        record.updated_at = now

        if next_nodes == ("confirm",):
            record.status = "awaiting_confirmation"
            record.prompt = prompt
            record.outcome = None
            record.messages.append(
                ChatMessage(
                    id=uuid4().hex[:10],
                    role="assistant",
                    content="Please confirm your order:",
                    timestamp=now,
                    kind="confirm",
                    meta={"items": record.items},
                )
            )
        elif next_nodes:
            record.status = "awaiting_input"
            record.prompt = prompt
            record.outcome = None
            record.messages.append(
                ChatMessage(
                    id=uuid4().hex[:10],
                    role="assistant",
                    content=prompt or "How can I help with your order?",
                    timestamp=now,
                    kind="reply",
                )
            )
        else:
            record.status = "completed"
            record.prompt = None
            ran_nodes = {next(iter(c.keys())) for c in updates if c}
            if "human_staff" in ran_nodes:
                record.outcome = "human_staff"
            elif "goodbye" in ran_nodes:
                record.outcome = "cancelled"
            else:
                record.outcome = "served"

            final_reply = str(
                state_values.get("reply") or "Thank you for dining with DineMate!"
            )
            record.messages.append(
                ChatMessage(
                    id=uuid4().hex[:10],
                    role="assistant",
                    content=final_reply,
                    timestamp=now,
                    kind="outcome",
                    meta={
                        "outcome": record.outcome,
                        "items": record.items,
                        "cook_retries": record.cook_retries,
                    },
                )
            )

        return SendMessageResponse(
            session=record.to_response(),
            menu=_build_menu_response(),
        )


# ---------- optional built React frontend static serving ----------
_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _FRONTEND_DIST.is_dir():
    assets_dir = _FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (_FRONTEND_DIST / full_path).resolve()
        if (
            full_path
            and candidate.is_file()
            and candidate.is_relative_to(_FRONTEND_DIST.resolve())
        ):
            return FileResponse(candidate)
        return FileResponse(_FRONTEND_DIST / "index.html")
else:

    @app.get("/", include_in_schema=False)
    async def root_status() -> dict[str, str]:
        return {
            "service": "DineMate API",
            "status": "ok",
            "health": "/api/health",
            "docs": "/docs",
        }


def run() -> None:
    import uvicorn

    uvicorn.run(
        "dinemate.api:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "false").lower() == "true",
    )
