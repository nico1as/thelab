"""Protocol contracts, not simulated model or server execution."""

import copy
import json

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.local_model import LocalModel, chat_history, decode_reply, local_tools, local_url
from the_lab.runtime import Runtime


def test_local_tool_schema_and_signed_history_roundtrip():
    tools = {t["function"]["name"]: t["function"] for t in local_tools()}
    assert "search_web" not in tools
    assert tools["command"]["parameters"]["type"] == "object"
    assert "command" in tools["command"]["parameters"]["required"]
    history = [
        {
            "role": "model",
            "parts": [
                {"thought": True, "text": "private"},
                {
                    "function_call": {"name": "files", "args": {"operation": "list"}},
                    "thought_signature": "opaque",
                },
            ],
        },
        {
            "role": "user",
            "parts": [{"function_response": {"name": "files", "response": {"paths": ["x.py"]}}}],
        },
    ]
    before = copy.deepcopy(history)
    converted = chat_history(history)
    assert history == before
    assert converted[0]["tool_calls"][0]["id"] == converted[1]["tool_call_id"]
    assert "opaque" not in json.dumps(converted) and "private" not in json.dumps(converted)
    with pytest.raises(ValueError, match="Pending"):
        chat_history(history[:1])
    with pytest.raises(ValueError, match="orphan"):
        chat_history(history[1:])


def reply(calls, finish="tool_calls"):
    return {"choices": [{"finish_reason": finish, "message": {"tool_calls": calls}}]}


def call(args=None):
    return {
        "id": "a",
        "function": {"name": "command", "arguments": json.dumps(args or {"command": "pwd"})},
    }


def test_local_reply_accepts_tools_and_rejects_entire_partial_or_invalid_turn():
    response, status = decode_reply(reply([call()]), 1, 4096)
    assert status["accepted"] and response["parts"][0]["function_call"]["args"]["command"] == "pwd"
    for payload in [
        reply([call()], "length"),
        reply([call(), call({"timeout": 4})]),
        reply([call({"command": 15})]),
        reply([{"id": "bad"}]),
        {},
        None,
        {"choices": "wrong"},
        {"choices": [{"message": ["wrong"]}]},
        {"choices": [{"message": {"content": "text", "tool_calls": "wrong"}, "finish_reason": "stop"}]},
    ]:
        _, diagnostic = decode_reply(payload, 1, 4096)
        assert not diagnostic["accepted"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/v1",
        "http://user:secret@localhost/v1",
        "file:///tmp/model",
        "http://localhost/v1?token=abc",
    ],
)
def test_local_endpoint_rejects_public_or_credential_urls(url):
    with pytest.raises(ValueError):
        local_url(url)


def test_local_usage_not_billed_at_cloud_rates_and_old_cloud_spend_retained(tmp_path):
    r = Runtime(
        Settings(
            _env_file=None,
            data_dir=tmp_path,
            provider="local",
            input_usd_per_million=1,
            output_usd_per_million=2,
        )
    )
    try:
        p = r.project("Local", "")
        r.account(p["id"], {"input": 1000, "output": 2000})
        assert r.cost(r.store.get(p["id"])) == 0
        r.s.provider = "gemini"
        r.account(p["id"], {"input": 1000, "output": 2000})
        r.s.provider = "local"
        assert r.cost(r.store.get(p["id"])) == pytest.approx(0.005)
        assert r.store.get(p["id"])["usage"] == {"input": 2000, "output": 4000}
    finally:
        r.store.close()


def test_inference_api_saves_without_starting_projects_or_loading_google_credentials(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as c:
        p = c.post("/api/projects", json={"name": "Provider settings"}).json()
        c.post(f"/api/projects/{p['id']}/pause").raise_for_status()
        config = c.get("/api/inference").json()
        config.update(provider="local", local_model="qwen3-coder")
        result = c.put("/api/inference", json=config)
        assert result.status_code == 200, result.text
        assert isinstance(app.state.runtime.model, LocalModel)
        assert app.state.runtime.model._client is None
        assert c.get("/api/health").json()["model"] == "qwen3-coder"
        assert c.get(f"/api/projects/{p['id']}").json()["project"]["paused"]
        saved = json.loads((tmp_path / "inference.json").read_text())
        assert saved["provider"] == "local" and "credentials_file" not in saved
        config["local_base_url"] = "https://example.com/v1"
        assert c.put("/api/inference", json=config).status_code == 400
        assert c.get("/api/inference").json()["local_base_url"] == saved["local_base_url"]


def test_changed_prices_do_not_reprice_previous_usage(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path, input_usd_per_million=1,
                         output_usd_per_million=2))
    try:
        p = r.project('Prices', '')
        r.account(p['id'], {'input': 1000000, 'output': 1000000})
        r.s.input_usd_per_million = .5
        r.s.output_usd_per_million = 1
        assert r.cost(r.store.get(p['id'])) == 3
        r.account(p['id'], {'input': 1000000, 'output': 1000000})
        assert r.cost(r.store.get(p['id'])) == 4.5
    finally:
        r.store.close()
