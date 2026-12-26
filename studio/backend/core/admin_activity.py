# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Opt-in activity recording for the installation owner (#26691). Off unless the owner enables it.

Two rules hold whatever the settings: nothing is recorded retroactively (a request that started
before a level or source was switched on is judged by what users had been told then), and
narrowing content capture erases what is already stored.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from typing import Any, Optional

from storage import admin_activity_db as db

logger = logging.getLogger(__name__)

LEVEL_OFF = "off"
LEVEL_METADATA = "metadata"
LEVEL_CONTENT = "content"
LEVELS = (LEVEL_OFF, LEVEL_METADATA, LEVEL_CONTENT)

# Inclusive bounds for the numeric settings.
LIMITS = {
    "max_content_chars": (200, 12000),
    "metadata_retention_days": (1, 365),
    "content_retention_days": (1, 90),
    "max_records": (100, 100_000),
    "active_window_minutes": (1, 1440),
}

_DAY = 86400.0
_SESSION_TOUCH_SECONDS = 30.0
_PRUNE_INTERVAL_SECONDS = 3600.0
_QUEUE_MAX = 1000


@dataclass(frozen = True)
class ActivityPolicy:
    level: str = LEVEL_OFF
    record_api_requests: bool = True
    record_ui_requests: bool = False
    record_model_events: bool = True
    record_sessions: bool = True
    # Error text can quote the request, so it is its own choice.
    record_error_messages: bool = False
    show_resource_usage: bool = True
    capture_prompts: bool = True
    capture_responses: bool = True
    content_only_on_errors: bool = False
    max_content_chars: int = 4000
    metadata_retention_days: int = 30
    content_retention_days: int = 7
    max_records: int = 10_000
    active_window_minutes: int = 15
    # Server-managed: when each kind of recording last began.
    api_since: float = 0.0
    ui_since: float = 0.0
    content_since: float = 0.0
    models_since: float = 0.0
    errors_since: float = 0.0

    @property
    def enabled(self) -> bool:
        return self.level != LEVEL_OFF


SETTABLE_FIELDS = frozenset(ActivityPolicy.__dataclass_fields__) - {
    "api_since", "ui_since", "content_since", "models_since", "errors_since",
}


@dataclass(frozen = True)
class ActivityEvent:
    """One finished monitor row, copied out so the monitor's buffer stays independent."""

    id: str
    kind: str
    account_id: str
    started_at: float
    finished_at: float
    endpoint: str
    method: str
    model: str
    status: str
    via_api_key: bool
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    duration_ms: Optional[int] = None
    error: Optional[str] = None
    event: Optional[str] = None
    reason: Optional[str] = None
    prompt: str = ""
    reply: str = ""
    prompt_complete: bool = True


# Serializes policy changes against writes, so a purge cannot be undone by a queued record.
_lock = threading.RLock()
_cache: Optional[tuple[str, ActivityPolicy]] = None
_touched: dict[tuple[str, bool], float] = {}
_queue: queue.Queue = queue.Queue(maxsize = _QUEUE_MAX)
_worker: Optional[threading.Thread] = None


def get_policy() -> ActivityPolicy:
    global _cache
    path = str(db.db_path())
    cached = _cache
    if cached is not None and cached[0] == path:
        return cached[1]
    with _lock:
        try:
            stored = db.read_policy() or {}
            policy = ActivityPolicy(
                **{k: v for k, v in stored.items() if k in ActivityPolicy.__dataclass_fields__}
            )
        except Exception:  # noqa: BLE001 - unreadable settings must mean "record nothing"
            logger.warning("activity policy unreadable; recording is off", exc_info = True)
            return ActivityPolicy()
        _cache = (path, policy)
        return policy


def _validate(policy: ActivityPolicy) -> None:
    if policy.level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    for name, (low, high) in LIMITS.items():
        if not low <= getattr(policy, name) <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
    if policy.content_retention_days > policy.metadata_retention_days:
        raise ValueError("content_retention_days cannot exceed metadata_retention_days")


def set_policy(changes: dict[str, Any]) -> ActivityPolicy:
    global _cache
    unknown = set(changes) - SETTABLE_FIELDS
    if unknown:
        raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
    with _lock:
        old = get_policy()
        new = replace(old, **changes)
        _validate(new)
        now = time.time()
        stamps = {}
        for name, active in (
            ("api_since", lambda p: p.enabled and p.record_api_requests),
            ("ui_since", lambda p: p.enabled and p.record_ui_requests),
            ("content_since", lambda p: p.level == LEVEL_CONTENT),
            ("models_since", lambda p: p.enabled and p.record_model_events),
            ("errors_since", lambda p: p.enabled and p.record_error_messages),
        ):
            if active(new) and not active(old):
                stamps[name] = now
        # Widening what gets captured restarts the clock too: users see the new disclosure first.
        if new.level == LEVEL_CONTENT and (
            (new.capture_prompts and not old.capture_prompts)
            or (new.capture_responses and not old.capture_responses)
            or (old.content_only_on_errors and not new.content_only_on_errors)
            or new.max_content_chars > old.max_content_chars
        ):
            stamps["content_since"] = now
        new = replace(new, **stamps)
        db.write_policy(asdict(new))
        _cache = (str(db.db_path()), new)
        content = new.level == LEVEL_CONTENT
        db.drop_content(
            prompts = not (content and new.capture_prompts),
            replies = not (content and new.capture_responses),
        )
        if content:
            db.narrow_content(
                errors_only = new.content_only_on_errors, max_chars = new.max_content_chars
            )
        _touched.clear()
        prune(new)
        return new


def prune(policy: Optional[ActivityPolicy] = None) -> None:
    """Apply retention. Also run before reads, so expired rows are never served."""
    if not db.db_path().is_file():
        return
    with _lock:
        policy = policy or get_policy()
        now = time.time()
        db.prune(
            metadata_before = now - policy.metadata_retention_days * _DAY,
            content_before = now - policy.content_retention_days * _DAY,
            max_records = policy.max_records,
        )


def purge_all() -> None:
    with _lock:
        db.delete_all()
        _touched.clear()


def _record_for(event: ActivityEvent, policy: ActivityPolicy) -> Optional[dict]:
    if not policy.enabled:
        return None
    if event.kind == "request":
        allowed, since = (
            (policy.record_api_requests, policy.api_since)
            if event.via_api_key
            else (policy.record_ui_requests, policy.ui_since)
        )
    else:
        allowed, since = policy.record_model_events, policy.models_since
    if not allowed or event.started_at < since:
        return None

    record = asdict(event)
    record.pop("prompt_complete")
    record["via_api_key"] = int(event.via_api_key)
    if not policy.record_error_messages or event.started_at < policy.errors_since:
        record["error"] = None

    keep = (
        event.kind == "request"
        and policy.level == LEVEL_CONTENT
        and event.started_at >= policy.content_since
        and (not policy.content_only_on_errors or event.status == "error")
    )
    limit = policy.max_content_chars
    record["prompt"] = event.prompt[:limit] if keep and policy.capture_prompts else None
    record["reply"] = event.reply[:limit] if keep and policy.capture_responses else None
    record["prompt_truncated"] = int(
        record["prompt"] is not None
        and (len(event.prompt) > limit or not event.prompt_complete)
    )
    record["reply_truncated"] = int(record["reply"] is not None and len(event.reply) > limit)
    return record


def _write(job: tuple) -> None:
    with _lock:
        policy = get_policy()
        if job[0] == "event":
            record = _record_for(job[1], policy)
            if record is not None:
                db.insert_activity(record)
        elif policy.enabled and policy.record_sessions:
            db.touch_session(job[1], job[2], job[3], policy.active_window_minutes * 60)


def _run() -> None:
    next_prune = 0.0
    while True:
        try:
            job = _queue.get(timeout = _PRUNE_INTERVAL_SECONDS)
        except queue.Empty:
            job = None
        try:
            if job is not None:
                _write(job)
            if time.monotonic() >= next_prune:
                next_prune = time.monotonic() + _PRUNE_INTERVAL_SECONDS
                prune()
        except Exception:  # noqa: BLE001 - activity recording cannot break the server
            logger.warning("activity recording failed", exc_info = True)
        finally:
            if job is not None:
                _queue.task_done()


def start() -> None:
    """Start the writer. Also applies retention on an idle server, so call it at startup."""
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target = _run, name = "admin-activity-writer", daemon = True)
            _worker.start()


def _submit(job: tuple) -> None:
    start()
    try:
        _queue.put_nowait(job)
    except queue.Full:
        logger.warning("activity queue full; dropping a record")


def observe(event: ActivityEvent) -> None:
    """API monitor observer. Does no database work on the caller beyond the first policy read."""
    if get_policy().enabled:
        _submit(("event", event))


# The inference request in flight. A dict, so writes from dependencies and worker threads,
# which run in copies of the context, are seen by the middleware that created it.
_current: ContextVar[Optional[dict]] = ContextVar("admin_activity_request", default = None)


def mark_recorded() -> None:
    """The API monitor opened a row for this request, so it will be reported from there."""
    state = _current.get()
    if state is not None:
        state["recorded"] = True


def note_seen(account_id: str, via_api_key: bool) -> None:
    """Called for every authenticated request, so it is throttled and never raises."""
    state = _current.get()
    if state is not None:
        state["account_id"], state["via_api_key"] = account_id, bool(via_api_key)
    try:
        policy = get_policy()
        if not (policy.enabled and policy.record_sessions):
            return
        now, key = time.time(), (account_id, bool(via_api_key))
        if now - _touched.get(key, 0.0) < _SESSION_TOUCH_SECONDS:
            return
        _touched[key] = now
        _submit(("seen", account_id, bool(via_api_key), now))
    except Exception:  # noqa: BLE001 - never fail authentication over bookkeeping
        logger.warning("activity session note failed", exc_info = True)


def flush() -> None:
    """Wait for queued records (shutdown and tests)."""
    if _worker is not None and _worker.is_alive():
        _queue.join()


_INFERENCE_PATH = re.compile(
    r"/(?:v1|api/inference)/(?:chat/completions|completions|embeddings|responses|messages"
    r"|audio/speech|audio/transcriptions|images/generations|images/edits)/?$"
)
# Enough to find the model name and error text; larger bodies are recorded without them.
_PEEK_BYTES = 256 * 1024


def _json_object(raw: bytes) -> dict:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _error_text(body: dict) -> Optional[str]:
    error = body.get("error")
    message = error.get("message") if isinstance(error, dict) else body.get("detail", error)
    return message[:1000] if isinstance(message, str) else None


class RejectedRequestMiddleware:
    """Records inference requests refused before the API monitor saw them, such as with no model
    loaded. Metadata only: a rejected request's prompt is never kept."""

    def __init__(self, app, enabled = lambda: True):
        self.app = app
        self.enabled = enabled

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or not _INFERENCE_PATH.search(scope["path"])
            or not (self.enabled() and get_policy().enabled)
        ):
            return await self.app(scope, receive, send)

        started = time.time()
        state: dict = {}
        request_body, response_body = bytearray(), bytearray()
        status = 0

        async def peek_receive():
            message = await receive()
            if message["type"] == "http.request" and len(request_body) <= _PEEK_BYTES:
                request_body.extend(message.get("body", b""))
            return message

        async def peek_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif status >= 400 and len(response_body) <= _PEEK_BYTES:
                response_body.extend(message.get("body", b""))
            await send(message)

        token = _current.set(state)
        try:
            await self.app(scope, peek_receive, peek_send)
        except Exception:
            status = status if status >= 400 else 500
            raise
        finally:
            _current.reset(token)
            # No account means authentication refused it, and there is nobody to attribute it to.
            if status >= 400 and state.get("account_id") and not state.get("recorded"):
                model = _json_object(bytes(request_body)).get("model")
                finished = time.time()
                observe(
                    ActivityEvent(
                        id = f"rejected_{uuid.uuid4().hex}",
                        kind = "request",
                        account_id = state["account_id"],
                        started_at = started,
                        finished_at = finished,
                        endpoint = scope["path"],
                        method = "POST",
                        model = model[:300] if isinstance(model, str) and model else "default",
                        status = "error",
                        via_api_key = state["via_api_key"],
                        duration_ms = int((finished - started) * 1000),
                        error = _error_text(_json_object(bytes(response_body))),
                    )
                )
