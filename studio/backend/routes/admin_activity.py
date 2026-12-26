# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Owner activity view (#26691), plus the disclosure every signed-in user can read."""

import asyncio
import time
from dataclasses import asdict
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt

from auth import policy, storage
from auth.authentication import authenticated_via_api_key, get_current_subject
from core import admin_activity
from core.inference.api_monitor import api_monitor
from storage import admin_activity_db as db

router = APIRouter(dependencies = [Depends(get_current_subject)])


def _require_ui_session(via_api_key: bool = Depends(authenticated_via_api_key)) -> None:
    # Other users' prompts must not be reachable with an API key or keyless access.
    if via_api_key:
        raise HTTPException(status_code = 403, detail = "The activity view requires a UI session.")


owner_router = APIRouter(
    dependencies = [Depends(policy.require_owner), Depends(_require_ui_session)]
)


class ActivityPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra = "forbid")

    level: Optional[Literal["off", "metadata", "content"]] = None
    record_api_requests: Optional[StrictBool] = None
    record_ui_requests: Optional[StrictBool] = None
    record_model_events: Optional[StrictBool] = None
    record_sessions: Optional[StrictBool] = None
    record_error_messages: Optional[StrictBool] = None
    show_resource_usage: Optional[StrictBool] = None
    capture_prompts: Optional[StrictBool] = None
    capture_responses: Optional[StrictBool] = None
    content_only_on_errors: Optional[StrictBool] = None
    max_content_chars: Optional[StrictInt] = None
    metadata_retention_days: Optional[StrictInt] = None
    content_retention_days: Optional[StrictInt] = None
    max_records: Optional[StrictInt] = None
    active_window_minutes: Optional[StrictInt] = None


def _policy_payload(current: admin_activity.ActivityPolicy) -> dict:
    return {
        "policy": {
            k: v for k, v in asdict(current).items() if k in admin_activity.SETTABLE_FIELDS
        },
        "limits": admin_activity.LIMITS,
        # UNSLOTH_STUDIO_DISABLE_API_MONITOR also stops request and model recording.
        "monitor_enabled": api_monitor.enabled,
    }


@router.get("/disclosure")
def get_disclosure() -> dict:
    """What the owner can see about the caller. Readable by every account."""
    current = admin_activity.get_policy()
    if not current.enabled:
        return {"enabled": False, "level": admin_activity.LEVEL_OFF}
    content = current.level == admin_activity.LEVEL_CONTENT
    return {
        "enabled": True,
        "level": current.level,
        "api_requests": current.record_api_requests,
        "ui_requests": current.record_ui_requests,
        "model_events": current.record_model_events,
        "sessions": current.record_sessions,
        "error_messages": current.record_error_messages,
        "prompts": content and current.capture_prompts,
        "responses": content and current.capture_responses,
        "content_only_on_errors": content and current.content_only_on_errors,
        "metadata_retention_days": current.metadata_retention_days,
        "content_retention_days": current.content_retention_days if content else None,
    }


@owner_router.get("/policy")
def get_policy() -> dict:
    return _policy_payload(admin_activity.get_policy())


@owner_router.put("/policy")
def update_policy(payload: ActivityPolicyUpdate) -> dict:
    try:
        updated = admin_activity.set_policy(payload.model_dump(exclude_none = True))
    except ValueError as exc:
        raise HTTPException(status_code = 400, detail = str(exc))
    return _policy_payload(updated)


def _usernames() -> dict[str, str]:
    return {a["account_id"]: a["username"] for a in storage.list_accounts()}


def _named(rows: list[dict]) -> list[dict]:
    names = _usernames()
    # None marks an account deleted since the row was recorded.
    return [{**row, "username": names.get(row["account_id"])} for row in rows]


Status = Literal["completed", "error", "cancelled"]
Source = Literal["api", "studio"]
Days = Query(None, ge = 1, le = 365)


def _since(days: Optional[int]) -> Optional[float]:
    return None if days is None else time.time() - days * 86400


def _via_api_key(source: Optional[Source]) -> Optional[bool]:
    return None if source is None else source == "api"


@owner_router.get("/users")
def list_users(
    days: int = Query(1, ge = 1, le = 365),
    model: Optional[str] = None,
    status: Optional[Status] = None,
    source: Optional[Source] = None,
) -> dict:
    admin_activity.prune()
    current = admin_activity.get_policy()
    now = time.time()
    usage = db.usage_by_account(
        since = _since(days), model = model, status = status, via_api_key = _via_api_key(source)
    )
    sessions = db.list_sessions(limit = current.max_records)
    last_seen: dict[str, float] = {}
    for session in sessions:
        last_seen.setdefault(session["account_id"], session["last_seen_at"])
    empty = {"requests": 0, "errors": 0, "total_tokens": 0, "busy_ms": 0}
    users = []
    for account_id, username in _usernames().items():
        seen = last_seen.get(account_id)
        users.append(
            {
                **empty,
                **usage.get(account_id, {}),
                "account_id": account_id,
                "username": username,
                "last_seen_at": seen,
                "active": seen is not None and now - seen <= current.active_window_minutes * 60,
            }
        )
    return {"users": users, "days": days}


@owner_router.get("/sessions")
def list_sessions(
    account_id: Optional[str] = None,
    days: Optional[int] = Days,
    limit: int = Query(100, ge = 1, le = 500),
) -> dict:
    admin_activity.prune()
    rows = db.list_sessions(account_id = account_id, since = _since(days), limit = limit)
    return {"sessions": _named(rows)}


@owner_router.get("/usage/models")
def list_model_usage(
    account_id: Optional[str] = None,
    model: Optional[str] = None,
    status: Optional[Status] = None,
    source: Optional[Source] = None,
    days: Optional[int] = Days,
) -> dict:
    admin_activity.prune()
    rows = db.usage_by_model(
        account_id = account_id,
        model = model,
        status = status,
        via_api_key = _via_api_key(source),
        since = _since(days),
    )
    return {"models": rows}


@owner_router.get("/requests")
def list_requests(
    account_id: Optional[str] = None,
    model: Optional[str] = None,
    status: Optional[Status] = None,
    source: Optional[Source] = None,
    days: Optional[int] = Days,
    before: Optional[float] = None,
    limit: int = Query(100, ge = 1, le = 500),
) -> dict:
    admin_activity.prune()
    rows = db.list_activity(
        kind = "request",
        account_id = account_id,
        model = model,
        status = status,
        via_api_key = _via_api_key(source),
        since = _since(days),
        before = before,
        limit = limit,
    )
    return {"requests": _named(rows)}


@owner_router.get("/requests/{record_id}")
def get_request(record_id: str) -> dict:
    admin_activity.prune()
    row = db.get_activity(record_id)
    if row is None:
        raise HTTPException(status_code = 404, detail = "Record not found")
    return _named([row])[0]


@owner_router.get("/models")
def list_model_events(
    account_id: Optional[str] = None,
    model: Optional[str] = None,
    days: Optional[int] = Days,
    before: Optional[float] = None,
    limit: int = Query(100, ge = 1, le = 500),
) -> dict:
    admin_activity.prune()
    rows = db.list_activity(
        kind = "lifecycle",
        account_id = account_id,
        model = model,
        since = _since(days),
        before = before,
        limit = limit,
    )
    return {"events": _named(rows)}


def _loaded_models() -> list[dict]:
    from core.inference import model_slots
    from hub.services.models import account_access
    from routes.inference import _loaded_slot_ident, _slot_model_objects

    def probe():
        entries = _slot_model_objects()
        return entries, _loaded_slot_ident() if entries else None

    names = _usernames()
    # With the owner as the only account nothing tracks loaders, and there is only one candidate.
    only_owner = next(iter(names.values())) if len(names) == 1 else None
    rows = []
    for slot in (None, *model_slots.visible()):
        entries, ident = model_slots.in_slot(slot, probe)
        if slot is None:
            loader, sharers = account_access.resident_accounts("chat")
        else:
            loader, sharers = slot.account, frozenset()
        for entry in entries:
            rows.append(
                {
                    "id": entry["id"],
                    # /unload matches the internal id, which can differ from the advertised one.
                    "unload_id": ident or entry["id"],
                    "loaded_by": names.get(loader) if loader else only_owner,
                    "shared_with": sorted(
                        names[a] for a in sharers if a != loader and a in names
                    ),
                }
            )
    return rows


@owner_router.get("/loaded")
async def list_loaded_models() -> dict:
    """Chat models in memory now, and who loaded each."""
    return {"models": await asyncio.to_thread(_loaded_models)}


@owner_router.get("/resources")
def get_resources() -> dict:
    """Current machine-wide usage. Per-user share is the token and busy time on /users."""
    if not admin_activity.get_policy().show_resource_usage:
        return {"enabled": False}
    import psutil

    from utils.hardware.hardware import get_gpu_utilization

    memory = psutil.virtual_memory()
    try:
        gpu = get_gpu_utilization()
    except Exception:  # noqa: BLE001 - no GPU readout is not an error for the view
        gpu = {"available": False}
    return {
        "enabled": True,
        "cpu_percent": psutil.cpu_percent(interval = None),
        "memory_used_bytes": memory.total - memory.available,
        "memory_total_bytes": memory.total,
        "gpu": gpu,
    }


@owner_router.delete("/records")
def delete_records() -> dict:
    admin_activity.purge_all()
    return {"cleared": True}


router.include_router(owner_router)
