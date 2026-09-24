"""Durable recovery contracts; no model, tool execution or success is simulated."""

import asyncio
import time

import pytest
from google.genai import types

from the_lab.config import Settings
from the_lab.model import ModelResponseError, recovery_contents, response_status
from the_lab.runtime import Runtime


def unusable(reason="STOP"):
    reply = types.GenerateContentResponse.model_validate(
        {
            "candidates": [{"finish_reason": reason, "content": {"parts": [{"text": ""}]}}],
        }
    )
    return ModelResponseError("Unusable provider response", response_status(reply, 3, 16384))


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    p = r.project("Recovery", "")
    a = r.agent(p["id"], "Maya", "Inspect files", p["director"])
    r.store.patch(a["id"], history=[{"role": "user", "parts": [{"text": "STOP"}]}])
    yield r, p, a
    r.store.close()


def test_invalid_reply_defers_only_affected_agent_without_losing_history(team):
    r, p, a = team
    before = r.store.get(a["id"])["history"]
    r.defer_model_response(a["id"], unusable())
    state = r.store.get(a["id"])
    assert state["status"] == "recovering"
    assert state["error"] is None
    assert state["history"] == before and not state["pending"]
    assert time.time() < state["retry_at"] <= time.time() + 30
    assert r.store.get(p["director"])["status"] == "idle"
    assert not r.store.get(p["id"])["paused"]
    assert not r.store.inbox(p["director"])
    assert not any(m["kind"] in {"error", "result"} for m in r.store.list("message", p["id"]))


@pytest.mark.asyncio
async def test_recovery_schedule_survives_restart_without_busy_retry(team):
    r, p, a = team
    r.defer_model_response(a["id"], unusable("MALFORMED_FUNCTION_CALL"))
    restored = Runtime(r.s)
    try:
        await restored.start()
        restored.message(p["id"], "human", "Précision à traiter à la reprise", targets=[a["id"]])
        restored.retry_model_responses(p["id"])
        assert not restored.tasks
        assert restored.store.inbox(a["id"])
        # Verify the real scheduler wakes the agent when due, then cancel before
        # its first execution step: this test must never call a paid provider.
        restored.store.patch(a["id"], retry_at=time.time() - 1)
        restored.retry_model_responses(p["id"])
        task = restored.tasks[a["id"]]
        task.cancel()
        restored.store.patch(a["id"], status="paused")
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
        restored.retry_model_responses(p["id"])
        assert restored.tasks[a["id"]] is task
    finally:
        await restored.close()


def test_repeated_invalid_replies_back_off_without_spamming_chat(team):
    r, p, a = team
    delays = []
    for _ in range(8):
        r.defer_model_response(a["id"], unusable())
        delays.append(round(r.store.get(a["id"])["retry_at"] - time.time()))
    assert delays == [30, 60, 120, 240, 300, 300, 300, 300]
    assert len(r.store.list("message", p["id"])) == 1


@pytest.mark.asyncio
async def test_explicit_pause_cancels_scheduled_recovery(team):
    r, p, a = team
    r.defer_model_response(a["id"], unusable())
    await r.agent_action(a["id"], "pause")
    r.store.patch(a["id"], retry_at=time.time() - 1)
    r.retry_model_responses(p["id"])
    assert not r.tasks
    assert r.store.get(a["id"])["status"] == "paused"


def test_provider_refusal_is_not_retried_automatically(team):
    r, p, a = team
    r.defer_model_response(a["id"], unusable("SAFETY"))
    state = r.store.get(a["id"])
    assert state["status"] == "paused"
    assert state["retry_at"] is None
    assert r.store.get(p["director"])["status"] == "idle"


def test_repair_notice_preserves_stop_and_does_not_fabricate_model_history():
    history = [{"role": "user", "parts": [{"text": "STOP"}]}]
    repaired = recovery_contents(history)
    assert len(history) == 1
    assert repaired[0] == history[0]
    assert repaired[1]["role"] == "user"
    assert "requests to stop" in repaired[1]["parts"][0]["text"]
