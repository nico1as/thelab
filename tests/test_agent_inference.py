"""Real routing/state/capacity contracts; no simulated provider replies."""

import asyncio
import base64
import json
from pathlib import Path

import pytest

from the_lab.agent_inference import configured, handoff_parts, selection, summary_chunks
from the_lab.assets import history_parts, hydrate
from the_lab.config import Settings
from the_lab.local_model import LocalModel, chat_history
from the_lab.model import Gemini
from the_lab.runtime import Runtime


def runtime(tmp_path):
    result = Runtime(Settings(_env_file=None, data_dir=tmp_path,
                              input_usd_per_million=1, output_usd_per_million=2))
    result.closing = True  # Inspect real state without scheduling paid model calls.
    return result


def test_agent_settings_preserve_explicit_controller_credentials_without_persisting_them(tmp_path):
    path = Path(tmp_path / "not-read-placeholder-adc.json")
    original = Settings(_env_file=None, GOOGLE_APPLICATION_CREDENTIALS=path)
    cloned = configured(original, {"model": "gemini-2.5-pro"})
    assert cloned.credentials_file == path
    assert "credentials" not in json.dumps(selection(cloned))
    assert str(path) not in json.dumps(selection(cloned))


@pytest.mark.asyncio
async def test_model_selection_inheritance_restart_and_defaults_are_independent(tmp_path):
    r = runtime(tmp_path)
    project = r.project("Mixed team", "")
    director = project["director"]
    first = r.agent(project["id"], "Researcher", "Read the source", director)
    r.set_agent_inference(director, {"model": "gemini-2.5-pro", "thinking_level": "high"})
    second = r.agent(project["id"], "Engineer", "Implement", director)
    assert r.agent_settings(first["id"]).model == "gemini-3.7-flash"
    assert r.agent_settings(second["id"]).model == "gemini-2.5-pro"
    assert r.agent_settings(second["id"]).thinking_level == "high"
    r.s.model = "future-default"
    assert r.agent_settings(director).model == "gemini-2.5-pro"
    assert r.agent_settings(r.project("New default", "")["director"]).model == "future-default"
    await r.close()
    restored = runtime(tmp_path)
    try:
        assert restored.agent_settings(first["id"]).model == "gemini-3.7-flash"
        assert restored.agent_settings(second["id"]).model == "gemini-2.5-pro"
        assert "credentials" not in json.dumps(restored.agent_inference(director))
    finally:
        await restored.close()


@pytest.mark.asyncio
async def test_running_selection_waits_for_safe_boundary_and_cancellation_is_non_destructive(tmp_path):
    r = runtime(tmp_path)
    aid = r.project("Safe change", "")["director"]
    release = asyncio.Event()
    task = r.tasks[aid] = asyncio.create_task(release.wait())
    try:
        r.set_agent_inference(aid, {"model": "gemini-2.5-pro"})
        assert r.agent_settings(aid).model == "gemini-3.7-flash"
        assert r.store.get(aid)["inference_pending"]["model"] == "gemini-2.5-pro"
        r.cancel_agent_inference(aid)
        assert not task.done()
        await r.inference_boundary(aid)
        assert r.agent_settings(aid).model == "gemini-3.7-flash"
        r.set_agent_inference(aid, {"model": "gemini-2.5-pro"})
        r.store.patch(aid, pending=[{"key": "existing", "name": "files", "args": {}}])
        await r.inference_boundary(aid)
        assert r.agent_settings(aid).model == "gemini-3.7-flash"
        r.store.patch(aid, pending=[])
        await r.inference_boundary(aid)
        assert r.agent_settings(aid).model == "gemini-2.5-pro"
        assert r.store.get(aid)["inference_pending"] is None
    finally:
        release.set()
        await task
        await r.close()


@pytest.mark.asyncio
async def test_cloud_models_and_one_local_type_coexist_with_separate_clients_and_costs(tmp_path):
    r = runtime(tmp_path)
    project = r.project("Mixed costs", "")
    cloud = project["director"]
    local = r.agent(project["id"], "Local", "Inspect", cloud)["id"]
    peer = r.agent(project["id"], "Peer", "Review", cloud)["id"]
    try:
        r.set_agent_inference(local, {"provider": "local", "local_model": "gemma4-31b"})
        with pytest.raises(ValueError, match="another local model"):
            r.set_agent_inference(peer, {"provider": "local", "local_model": "qwen3-coder"})
        r.set_agent_inference(peer, {"provider": "local", "local_model": "gemma4-31b"})
        assert isinstance(r.model_for(cloud), Gemini)
        assert isinstance(r.model_for(local), LocalModel)
        assert r.model_for(local) is r.model_for(peer)
        r.account(project["id"], {"input": 1000000, "output": 1000000}, aid=cloud)
        r.account(project["id"], {"input": 1000000, "output": 1000000}, aid=local)
        r.set_agent_inference(cloud, {"model": "gemini-2.5-pro", "input_usd_per_million": 3,
                                    "output_usd_per_million": 6})
        r.account(project["id"], {"input": 1000000, "output": 1000000}, aid=cloud)
        state = r.store.get(project["id"])
        assert r.cost(state) == 12
        assert state["usage_by_provider"]["local"]["input"] == 1000000
        assert state["usage_by_model"]["local:gemma4-31b"]["estimated_cost_usd"] == 0
        assert state["usage_by_model"]["gemini:gemini-3.7-flash"]["estimated_cost_usd"] == 3
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_local_requests_are_exclusive_across_projects_without_blocking_cloud(tmp_path):
    r = runtime(tmp_path)
    first = r.project("Local A", "")["director"]
    second = r.project("Local B", "")["director"]
    cloud = r.project("Cloud", "")["director"]
    r.set_agent_inference(first, {"provider": "local", "local_model": "qwen3-coder"})
    r.set_agent_inference(second, {"provider": "local", "local_model": "gemma4-31b"})
    entered, release = asyncio.Event(), asyncio.Event()

    async def pending():
        async with r.model_activity(second, "generation", "Local request"):
            entered.set()
            await release.wait()

    try:
        async with r.model_activity(first, "context", "Local context"):
            task = asyncio.create_task(pending())
            await asyncio.sleep(0)
            assert not entered.is_set()
            assert r.store.get(second)["model_request"]["phase"] == "queued"
            async with r.model_activity(cloud, "generation", "Cloud request"):
                assert r.local_busy["agent_id"] == first
        await asyncio.wait_for(entered.wait(), 1)
        assert r.local_busy["agent_id"] == second
        release.set()
        await task
        assert r.local_busy is None and not r.local_inference_lock.locked()
    finally:
        release.set()
        await r.close()


def test_large_unicode_transcript_is_bounded_before_small_model_handoff():
    history = [{"role": "model", "parts": [{"thought": True, "text": "PRIVATE"},
        {"function_call": {"name": "files", "args": {"path": "evidence.txt"}},
         "thought_signature": "SIGNATURE"}]},
        {"role": "user", "parts": [{"function_response": {"name": "files", "response": {
            "text": "START " + "é\"\\\n" * 20000 + " END verified score 42"}}}]}]
    chunks = list(summary_chunks(history, 4096))
    assert len(chunks) > 10
    combined = "".join(chunk[0]["parts"][0]["text"] for chunk in chunks)
    assert "START" in combined and "END verified score 42" in combined
    assert "PRIVATE" not in combined and "SIGNATURE" not in combined
    # Quoting a bounded ASCII transcript can at most double its encoded size.
    assert all(len(json.dumps(chunk).encode()) < 4096 * 2 + 200 for chunk in chunks)
    assert history[0]["parts"][1]["thought_signature"] == "SIGNATURE"


@pytest.mark.asyncio
async def test_old_open_question_survives_more_than_500_newer_answered_questions(tmp_path):
    r = runtime(tmp_path)
    project = r.project("Open question", "")
    aid = project["director"]
    try:
        old = r.store.put("question", project["id"], {"agent_id": aid, "status": "open",
                          "question": "Need your decision", "blocking": True})
        for _ in range(510):
            r.store.put("question", project["id"], {"agent_id": aid, "status": "answered",
                        "question": "Older answered item", "blocking": True})
        assert json.loads(r.context(r.store.get(aid)))["open_questions"][0]["id"] == old["id"]
        await r.agent_action(aid, "resume")
        assert r.store.get(aid)["status"] == "waiting_human"
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_handoff_keeps_new_human_media_verbatim_and_local_projection_is_explicit(tmp_path):
    r = runtime(tmp_path)
    project = r.project("Media handoff", "")
    aid = project["director"]
    # Real immutable asset, SDK hydration and archive writes; no provider responses generated.
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6vS8AAAAASUVORK5CYII=")
    upload = tmp_path / "pixel.png"
    upload.write_bytes(png)
    asset = r.assets.commit(project["id"], upload, "pixel.png")
    refs = history_parts(r, [{"project_id": project["id"], "attachments": [asset["id"]]}],
                         r.agent_settings(aid))
    transcript = [
        {"role": "user", "parts": [{"text": "Original task"}]},
        {"role": "model", "parts": [{"function_call": {"name": "files", "args": {"operation": "list"}},
                                      "thought_signature": "previous-provider-signature"}]},
        {"role": "user", "parts": [{"function_response": {"name": "files", "response": {"paths": []}}}]},
        {"role": "user", "parts": [{"text": "New human correction: inspect this image first"}]},
        *refs,
    ]
    try:
        prefix, unseen = handoff_parts(transcript)
        assert prefix == transcript[:3] and unseen == transcript[3:]
        assert unseen[-1]["parts"][0]["_asset"]["id"] == asset["id"]
        r.store.patch(aid, history=transcript)
        r.set_agent_inference(aid, {"model": "gemini-2.5-pro", "context_window_tokens": 32768})
        r.save_compaction(r.store.get(aid), "Storage-only handoff fixture; old list result was empty.", unseen)
        stored = r.store.get(aid)["history"]
        assert stored[1:] == unseen
        hydrated = hydrate(stored, r.agent_settings(aid))
        assert hydrated[-1].parts[-1].inline_data.data == png
        archive = json.loads((r.root / "history" / aid / "0000.json").read_text())
        assert archive == transcript
        assert "inline_data" not in json.dumps(archive)
        r.set_agent_inference(aid, {"provider": "local", "local_context_tokens": 8192})
        projected = chat_history(stored)
        assert "accepts text only" in projected[-1]["content"]
        assert asset["id"] in projected[-1]["content"]
        assert "inline_data" not in json.dumps(projected)
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_cached_actual_local_window_caps_requested_context_without_inflation(tmp_path):
    model = LocalModel(Settings(_env_file=None, data_dir=tmp_path, provider="local",
                                local_context_tokens=131072))
    try:
        model._window = 32768  # Cached /props capacity; no tokenizer/provider reply fabricated.
        assert await model.effective_window() == 32768
        model.s.local_context_tokens = 8192
        assert await model.effective_window() == 8192
        assert model._client is None
    finally:
        await model.close()
