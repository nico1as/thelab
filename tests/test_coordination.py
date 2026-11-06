"""Real routing and persistence tests; no simulated model generations."""

import pytest
from google.auth.exceptions import RefreshError, TransportError

from the_lab.config import Settings
from the_lab.model import thinking_config, transient_provider_error
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True  # Exercise delivery without spending on model requests.
    p = r.project("Coordination", "")
    child = r.agent(p["id"], "Researcher", "Investigate", p["director"])
    yield r, p, child
    r.store.close()


@pytest.mark.asyncio
async def test_explicit_request_notifies_parent_but_information_and_human_posts_do_not(team):
    r, p, child = team
    sent = await r.tool(child["id"], "chat", {"text": "Measurement regressed; please review.", "delivery": "request"}, uid())
    assert sent["delivered_to"] == [p["director"]]
    assert r.store.inbox(p["director"])[0]["text"].startswith("Measurement regressed")
    for args in ({"notify": []}, {"audience": "human"}, {"audience": "intention"}):
        result = await r.tool(child["id"], "chat", {"text": "Here is the current status.", **args}, uid())
        assert not result["delivered_to"]
    assert len(r.store.inbox(p["director"])) == 1


@pytest.mark.asyncio
async def test_explicit_peer_recipient_does_not_implicitly_wake_parent(team):
    r, p, child = team
    peer = r.agent(p["id"], "Peer", "Check", p["director"])
    result = await r.tool(child["id"], "chat", {"text": "@Peer Can you inspect the failure?"}, uid())
    assert result["delivered_to"] == [peer["id"]]
    assert not r.store.inbox(p["director"])



def test_google_auth_transport_retries_but_invalid_credentials_do_not():
    assert transient_provider_error(TransportError("DNS lookup failed"))
    assert not transient_provider_error(RefreshError("invalid_grant"))


@pytest.mark.parametrize("level,budget", [("low", 1024), ("medium", 4096), ("high", 8192)])
def test_thinking_control_matches_model_protocol(level, budget):
    settings = Settings(_env_file=None, model="gemini-2.5-pro", thinking_level=level)
    result = thinking_config(settings)
    assert result.thinking_budget == budget and result.thinking_level is None
    settings.model = "gemini-3.7-flash"
    result = thinking_config(settings)
    assert result.thinking_level.value.lower() == level and result.thinking_budget is None
    assert result.include_thoughts is False
