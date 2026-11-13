"""Durable recovery contracts; no model, tool execution or success is simulated."""

import asyncio
import time

import pytest
from google.genai import types

from the_lab.agent_inference import summary_output_tokens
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
        assert a["id"] not in restored.tasks  # Finished/cancelled tasks are released, not retained.
    finally:
        await restored.close()


def test_repeated_invalid_replies_pause_at_one_incident_budget(team):
    r, p, a = team
    history = r.store.get(a['id'])['history']
    r.defer_model_response(a['id'], unusable())  # Three invalid model calls.
    assert r.store.get(a['id'])['provider_attempts'] == 3
    restored = Runtime(r.s)
    try:
        restored.defer_model_response(a['id'], unusable())
        state = restored.store.get(a['id'])
        assert state['provider_attempts'] == 6
        assert state['status'] == 'paused' and state['retry_at'] is None
        assert state['history'] == history and not state['pending']
        assert restored.store.get(p['director'])['status'] == 'idle'
        assert len(restored.store.list('message', p['id'])) == 2
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_transport_and_invalid_replies_share_budget_and_manual_resume_resets_it(team):
    r, p, a = team
    r.closing = True  # Exercise state and inbox without starting paid inference.
    r.defer_model_response(a['id'], unusable())
    transport = ModelResponseError('Temporary network failure', {
        'retryable': True, 'failure_kind': 'transport', 'finish_reason': 'TimeoutError', 'attempt': 1})
    for expected in (4, 5, 6):
        r.defer_model_response(a['id'], transport)
        assert r.store.get(a['id'])['provider_attempts'] == expected
    assert r.store.get(a['id'])['status'] == 'paused'
    await r.agent_action(a['id'], 'resume')
    state = r.store.get(a['id'])
    assert state['provider_attempts'] == 0 and state['provider_failures'] == 0
    assert state['retry_at'] is None and state['provider_incident'] is None
    assert r.store.inbox(a['id'])


@pytest.mark.asyncio
async def test_parent_lifecycle_cannot_bypass_exhausted_recovery_but_human_can_resume(team):
    r, p, a = team
    r.closing = True
    r.defer_model_response(a['id'], unusable())
    r.defer_model_response(a['id'], unusable())
    await r.manage_agent(a['id'], 'sleep', actor=p['director'])
    await r.manage_agent(a['id'], 'wake', actor=p['director'])
    await r.run(a['id'])  # Must return before any context counting or provider call.
    assert r.store.get(a['id'])['status'] == 'paused'
    assert r.store.get(a['id'])['provider_attempts'] == 6
    await r.manage_agent(a['id'], 'sleep', actor=p['director'])
    await r.agent_action(a['id'], 'resume')
    assert r.store.get(a['id'])['status'] == 'idle'
    assert r.store.get(a['id'])['provider_attempts'] == 0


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


@pytest.mark.asyncio
async def test_truncated_summary_increases_persisted_limit_without_replacing_history(team):
    r, p, a = team
    history = [{"role": "user", "parts": [{"text": "Keep the original mission and evidence."}]}]
    r.store.patch(a["id"], history=history)
    incident = unusable("MAX_TOKENS")
    incident.diagnostic.update(stage="summary", max_output_tokens=3500)
    r.defer_model_response(a["id"], incident)
    assert r.store.get(a["id"])["summary_output_limit"] == 7000
    assert summary_output_tokens(r.agent_settings(a), r.store.get(a['id'])) == 7000
    assert 'next summary allows 7,000' in r.store.get(a['id'])['activity']
    assert r.store.get(a["id"])["history"] == history
    restored = Runtime(r.s)
    try:
        assert restored.store.get(a["id"])["summary_output_limit"] == 7000
        assert summary_output_tokens(restored.agent_settings(a), restored.store.get(a['id'])) == 7000
        assert restored.store.get(a["id"])["history"] == history
    finally:
        await restored.close()
    # Ceiling growth is bounded even across repeated recovery rounds.
    incident.diagnostic["max_output_tokens"] = 65536
    r.defer_model_response(a["id"], incident)
    assert r.store.get(a["id"])["summary_output_limit"] == r.agent_settings(a).model_output_tokens
    assert r.store.get(a['id'])['status'] == 'paused'
    assert r.store.get(a['id'])['retry_at'] is None
    assert 'increase the model response limit' in r.store.get(a['id'])['activity']
    # A complete, human-authored checkpoint exercises the persistence reset.
    r.save_compaction(r.store.get(a["id"]), "Mission and evidence retained.", [])
    assert r.store.get(a["id"])["summary_output_limit"] is None


@pytest.mark.parametrize('provider', ['gemini', 'anthropic_vertex', 'local'])
def test_summary_recovery_stops_at_actual_response_cap(team, provider):
    r, p, a = team
    history = r.store.get(a['id'])['history']
    r.set_agent_inference(a['id'], {'provider': provider, 'google_project': 'test-project',
        'model': 'claude-sonnet-5-5' if provider == 'anthropic_vertex' else 'gemini-3.7-flash',
        'model_output_tokens': 4096, 'local_output_tokens': 4096})
    incident = unusable('MAX_TOKENS')
    incident.diagnostic.update(stage='summary', max_output_tokens=2500, attempt=1)
    r.defer_model_response(a['id'], incident)
    assert summary_output_tokens(r.agent_settings(a['id']), r.store.get(a['id'])) == 4096
    assert r.store.get(a['id'])['status'] == 'recovering'
    incident.diagnostic['max_output_tokens'] = 4096
    r.defer_model_response(a['id'], incident)
    assert r.store.get(a['id'])['status'] == 'paused'
    assert r.store.get(a['id'])['retry_at'] is None
    assert r.store.get(a['id'])['history'] == history


def test_repair_notice_preserves_stop_and_does_not_fabricate_model_history():
    history = [{"role": "user", "parts": [{"text": "STOP"}]}]
    repaired = recovery_contents(history)
    assert len(history) == 1
    assert repaired[0] == history[0]
    assert repaired[1]["role"] == "user"
    assert "requests to stop" in repaired[1]["parts"][0]["text"]
