# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import secrets
import time

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from auth import authentication, policy, storage
from core import admin_activity
from core.inference.api_monitor import ApiMonitor
from routes.admin_activity import router
from storage import admin_activity_db as db
from utils.account_context import OWNER, bind_account, reset_account


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("UNSLOTH_STUDIO_HOME", str(tmp_path / "studio"))
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "studio" / "auth" / "auth.db")
    monkeypatch.setattr(
        storage, "_BOOTSTRAP_PW_PATH", storage.DB_PATH.parent / ".bootstrap_password"
    )
    monkeypatch.setattr(storage, "_bootstrap_password", None)
    monkeypatch.setattr(storage, "_api_key_pbkdf2_salt_cache", None)
    storage._reset_api_key_hash_cache()
    token = bind_account(OWNER)
    policy.invalidate_account_cache()
    admin_activity._cache = None
    admin_activity._touched.clear()
    storage.create_initial_user("unsloth", "owner-password", secrets.token_urlsafe(64))
    member = storage.issue_account_setup_code(username = "member")["account"]
    # Finish setup, or every member request is refused for a pending password change instead.
    conn = storage.get_connection()
    with conn:
        conn.execute("UPDATE auth_user SET must_change_password = 0 WHERE username = 'member'")
    conn.close()
    app = FastAPI()
    app.include_router(router, prefix = "/api/activity")
    with TestClient(app) as client:
        yield client, member
    admin_activity.flush()
    reset_account(token)
    policy.invalidate_account_cache()
    storage._reset_api_key_hash_cache()


def _bearer(username):
    token = authentication.create_access_token(username)
    return {"Authorization": f"Bearer {token}"}


def _run(monitor, account_id, *, via_api_key = True, prompt = "secret prompt", error = None):
    entry_id = monitor.start(
        endpoint = "/v1/chat/completions",
        method = "POST",
        model = "m",
        prompt = prompt,
        subject = "member",
        via_api_key = via_api_key,
    )
    monitor._find_locked(entry_id).account_id = account_id
    monitor.set_reply(entry_id, "secret reply")
    if error:
        monitor.fail(entry_id, error)
    else:
        monitor.finish(entry_id)
    admin_activity.flush()
    return entry_id


def test_off_by_default_records_nothing(env):
    _, member = env
    _run(ApiMonitor(), member["account_id"])
    assert not db.db_path().exists()


def test_metadata_level_stores_no_content_or_error_text(env):
    _, member = env
    admin_activity.set_policy({"level": "metadata"})
    row = db.get_activity(_run(ApiMonitor(), member["account_id"], error = "bad: secret prompt"))
    assert row["status"] == "error"
    assert (row["prompt"], row["reply"], row["error"]) == (None, None, None)


def test_content_is_capped_and_erased_when_narrowed(env):
    _, member = env
    admin_activity.set_policy({"level": "content", "max_content_chars": 200})
    entry_id = _run(ApiMonitor(), member["account_id"], prompt = "x" * 500)
    row = db.get_activity(entry_id)
    assert (len(row["prompt"]), row["prompt_truncated"]) == (200, 1)

    admin_activity.set_policy({"capture_prompts": False})
    row = db.get_activity(entry_id)
    assert (row["prompt"], row["reply"]) == (None, "secret reply")

    admin_activity.set_policy({"level": "metadata"})
    assert db.get_activity(entry_id)["reply"] is None


def test_tightening_capture_applies_to_stored_content(env):
    _, member = env
    admin_activity.set_policy({"level": "content"})
    monitor = ApiMonitor()
    ok = _run(monitor, member["account_id"], prompt = "x" * 500)
    failed = _run(monitor, member["account_id"], prompt = "x" * 500, error = "boom")
    admin_activity.set_policy({"content_only_on_errors": True, "max_content_chars": 200})
    assert db.get_activity(ok)["prompt"] is None
    row = db.get_activity(failed)
    assert (len(row["prompt"]), row["prompt_truncated"]) == (200, 1)


def test_model_events_do_not_depend_on_request_sources(env):
    _, member = env
    admin_activity.set_policy({"level": "metadata", "record_api_requests": False})
    ApiMonitor().record_lifecycle(event = "load", model = "m", account_id = member["account_id"])
    admin_activity.flush()
    assert len(db.list_activity(kind = "lifecycle")) == 1


def test_nothing_is_recorded_retroactively(env):
    _, member = env
    monitor = ApiMonitor()
    admin_activity.set_policy({"level": "metadata"})
    entry_id = monitor.start(
        endpoint = "/v1/x", method = "POST", model = "m", prompt = "earlier", via_api_key = True
    )
    admin_activity.set_policy({"level": "content"})
    monitor.finish(entry_id)
    admin_activity.flush()
    assert db.get_activity(entry_id)["prompt"] is None


def test_studio_chats_are_opt_in(env):
    _, member = env
    admin_activity.set_policy({"level": "metadata"})
    assert db.get_activity(_run(ApiMonitor(), member["account_id"], via_api_key = False)) is None
    admin_activity.set_policy({"record_ui_requests": True})
    assert db.get_activity(_run(ApiMonitor(), member["account_id"], via_api_key = False))


def test_model_loads_are_attributed(env):
    client, member = env
    admin_activity.set_policy({"level": "metadata"})
    monitor = ApiMonitor()
    monitor.record_lifecycle(event = "load", model = "m", account_id = member["account_id"])
    running = monitor.record_lifecycle(
        event = "load", model = "slow", running = True, account_id = member["account_id"]
    )
    monitor.finish(running)
    admin_activity.flush()
    events = client.get("/api/activity/models", headers = _bearer("unsloth")).json()["events"]
    assert sorted(e["model"] for e in events) == ["m", "slow"]
    assert {e["username"] for e in events} == {"member"}


def test_retention_drops_content_before_metadata(env):
    _, member = env
    current = admin_activity.set_policy({"level": "content"})
    entry_id = _run(ApiMonitor(), member["account_id"])
    row = db.get_activity(entry_id)
    day = 86400

    db.insert_activity({**row, "finished_at": row["finished_at"] - 8 * day})
    admin_activity.prune(current)
    aged = db.get_activity(entry_id)
    assert (aged["prompt"], aged["model"]) == (None, "m")

    db.insert_activity({**row, "finished_at": row["finished_at"] - 31 * day})
    admin_activity.prune(current)
    assert db.get_activity(entry_id) is None


def test_record_cap(env):
    _, member = env
    admin_activity.set_policy({"level": "metadata", "max_records": 100})
    monitor = ApiMonitor()
    for _ in range(103):
        _run(monitor, member["account_id"])
    admin_activity.prune()
    assert len(db.list_activity(kind = "request", limit = 500)) == 100


@pytest.mark.parametrize(
    "changes",
    [
        {"level": "everything"},
        {"max_records": 1},
        {"content_retention_days": 40},
        {"content_since": 0.0},
    ],
)
def test_invalid_settings_are_refused(env, changes):
    with pytest.raises(ValueError):
        admin_activity.set_policy(changes)


def test_members_see_the_disclosure_but_not_the_view(env):
    client, _ = env
    owner = _bearer("unsloth")
    response = client.put("/api/activity/policy", json = {"level": "content"}, headers = owner)
    assert response.status_code == 200, response.text

    member = _bearer("member")
    for path in ("policy", "users", "sessions", "requests", "requests/x", "models", "resources"):
        response = client.get(f"/api/activity/{path}", headers = member)
        assert response.status_code == 403, path
    assert client.delete("/api/activity/records", headers = member).status_code == 403

    disclosure = client.get("/api/activity/disclosure", headers = member).json()
    assert (disclosure["level"], disclosure["prompts"], disclosure["responses"]) == (
        "content",
        True,
        True,
    )


def test_api_key_cannot_open_the_view(env):
    client, _ = env
    key, _record = storage.create_api_key("unsloth", "k")
    headers = {"Authorization": f"Bearer {key}"}
    assert client.get("/api/activity/requests", headers = headers).status_code == 403


def test_listing_omits_content_and_users_show_sessions(env):
    client, member = env
    owner = _bearer("unsloth")
    admin_activity.set_policy({"level": "content"})
    entry_id = _run(ApiMonitor(), member["account_id"])
    admin_activity.note_seen(member["account_id"], False)
    admin_activity.flush()

    listed = client.get("/api/activity/requests", headers = owner).json()["requests"][0]
    assert listed["has_content"] and "prompt" not in listed
    detail = client.get(f"/api/activity/requests/{entry_id}", headers = owner).json()
    assert detail["prompt"] == "secret prompt"
    users = client.get("/api/activity/users", headers = owner).json()["users"]
    seen = next(u for u in users if u["username"] == "member")
    assert (seen["active"], seen["requests"]) == (True, 1)

    client.delete("/api/activity/records", headers = owner)
    assert client.get("/api/activity/requests", headers = owner).json()["requests"] == []


def test_history_filters_and_model_usage(env):
    now = time.time()
    for index, (account, model, status, via_api_key, age_days) in enumerate(
        [
            ("a", "m1", "completed", 1, 0),
            ("a", "m2", "error", 0, 0),
            ("b", "m1", "completed", 1, 10),
        ]
    ):
        at = now - age_days * 86400
        db.insert_activity(
            {
                "id": str(index), "kind": "request", "account_id": account, "started_at": at,
                "finished_at": at, "endpoint": "/v1/chat/completions", "method": "POST",
                "model": model, "status": status, "via_api_key": via_api_key, "total_tokens": 5,
                "prompt_truncated": 0, "reply_truncated": 0,
            }
        )

    ids = lambda **filters: [r["id"] for r in db.list_activity(kind = "request", **filters)]
    assert ids(model = "m1", via_api_key = True, since = now - 86400) == ["0"]
    assert ids(account_id = "a", status = "error") == ["1"]
    assert ids(via_api_key = False) == ["1"]

    by_model = {r["model"]: r for r in db.usage_by_model()}
    assert (by_model["m1"]["requests"], by_model["m1"]["users"]) == (2, 2)
    assert db.usage_by_model(since = now - 86400, model = "m1")[0]["users"] == 1
    assert db.usage_by_account(model = "m2")["a"]["errors"] == 1


def test_rejected_requests_are_recorded_once(env):
    admin_activity.set_policy({"level": "metadata", "record_error_messages": True})
    app = FastAPI()

    def sign_in():
        admin_activity.note_seen("acct", True)

    @app.post("/v1/chat/completions", dependencies = [Depends(sign_in)])
    def refused(payload: dict):
        if payload.get("monitored"):
            admin_activity.mark_recorded()
        raise HTTPException(status_code = 400, detail = "No model loaded.")

    @app.post("/v1/completions")
    def anonymous():
        raise HTTPException(status_code = 401, detail = "Sign in")

    app.add_middleware(admin_activity.RejectedRequestMiddleware)
    client = TestClient(app)
    client.post("/v1/chat/completions", json = {"model": "m1", "messages": "secret"})
    client.post("/v1/chat/completions", json = {"model": "m2", "monitored": True})
    client.post("/v1/completions", json = {"model": "m3"})
    admin_activity.flush()

    [row] = db.list_activity(kind = "request")
    assert (row["model"], row["status"], row["account_id"]) == ("m1", "error", "acct")
    assert row["error"] == "No model loaded."
    assert db.get_activity(row["id"])["prompt"] is None
