"""Actual configuration/storage/API checks; no provider generation is simulated."""

import asyncio
import json
import stat

import httpx
import pytest

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.credentials import api_key, configured, save_key, with_credentials
from the_lab.inference_settings import load_configuration
from the_lab.local_model import LocalModel
from the_lab.model import Gemini
from the_lab.providers import make_provider
from the_lab.remote_model import RemoteModel


def settings(tmp_path, **values):
    return Settings(_env_file=None, data_dir=tmp_path, google_project='',
                    GOOGLE_APPLICATION_CREDENTIALS=None, **values)


def test_private_credentials_round_trip_without_public_serialization(tmp_path):
    original = settings(tmp_path, provider='openai', OPENAI_API_KEY='private-environment-key')
    assert api_key(original.reconfigured({'model': 'another-model'})) == 'private-environment-key'
    save_key(original, 'openai', 'private-saved-key')
    loaded = load_configuration(original)
    assert api_key(loaded) == 'private-saved-key'
    assert 'private-' not in loaded.model_dump_json()
    assert 'private-' not in repr(loaded)
    file = tmp_path / 'credentials/api-keys.json'
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700
    assert not configured(loaded.reconfigured({'provider': 'gemini'}))


def test_old_public_json_does_not_erase_vertex_environment_project(tmp_path):
    original = Settings(_env_file=None, data_dir=tmp_path, google_project='existing-project',
                        GOOGLE_APPLICATION_CREDENTIALS=tmp_path / 'existing-adc.json')
    (tmp_path / 'inference.json').write_text(json.dumps({'provider': 'gemini', 'model': 'gemini-2.5-pro'}))
    loaded = load_configuration(original)
    assert loaded.google_project == 'existing-project'
    assert loaded.model == 'gemini-2.5-pro'
    assert loaded.credentials_file == original.credentials_file


@pytest.mark.asyncio
async def test_actual_connection_routes_persist_keys_preserve_agents_and_hide_secrets(tmp_path):
    app = create_app(settings(tmp_path))
    runtime = app.state.runtime
    runtime.closing = True
    project = runtime.project('Existing project', '')
    original = runtime.agent_inference(project['director'])
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://testserver') as client:
            assert (await client.get('/api/health')).json()['setup_required']
            invalid = await client.post('/api/connections', json={
                'provider': 'not-a-provider', 'model': 'bad', 'api_key': 'private-marker'})
            assert invalid.status_code == 400 and 'private-marker' not in invalid.text
            missing = await client.post('/api/connections', json={'provider': 'openai', 'model': 'gpt-5.4-mini'})
            assert missing.status_code == 400
            saved = await client.post('/api/connections', json={
                'provider': 'openai', 'model': 'gpt-5.4-mini', 'api_key': 'private-marker'})
            assert saved.status_code == 200, saved.text
            assert not saved.json()['setup_required']
            assert runtime.agent_inference(project['director']) == original
            for route in ['/api/connections', '/api/inference', '/api/health',
                          f'/api/agents/{project["director"]}/inference']:
                assert 'private-marker' not in (await client.get(route)).text
            assert 'private-marker' not in (tmp_path / 'inference.json').read_text()
            restored = load_configuration(settings(tmp_path))
            assert restored.provider == 'openai' and api_key(restored) == 'private-marker'
            assert restored.input_usd_per_million == .75
            assert restored.output_usd_per_million == 4.5
            # Empty key means keep; changing a model resets unknown custom prices.
            kept = await client.post('/api/connections', json={
                'provider': 'openai', 'model': 'custom-model', 'api_key': ''})
            assert kept.status_code == 200
            assert api_key(load_configuration(settings(tmp_path))) == 'private-marker'
            assert runtime.s.input_usd_per_million == 0
            task = runtime.tasks['busy'] = asyncio.create_task(asyncio.Event().wait())
            blocked = await client.post('/api/connections', json={
                'provider': 'openai', 'model': 'gpt-5.4-mini', 'api_key': 'replacement'})
            assert blocked.status_code == 409
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert api_key(with_credentials(runtime.s)) == 'private-marker'
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_vertex_upload_is_private_and_project_survives_other_provider_default(tmp_path):
    app = create_app(settings(tmp_path))
    runtime = app.state.runtime
    runtime.closing = True
    adc = {'type': 'authorized_user', 'client_id': 'test-client', 'client_secret': 'secret-client',
           'refresh_token': 'private-refresh', 'quota_project_id': 'billing-project'}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://testserver') as client:
            response = await client.post('/api/connections', json={'provider': 'gemini',
                'model': 'gemini-3.7-flash', 'google_project': 'target-project',
                'google_location': 'europe-west4', 'adc': adc})
            assert response.status_code == 200, response.text
            assert not response.json()['setup_required']
            response = await client.post('/api/connections', json={'provider': 'anthropic',
                'model': 'claude-sonnet-5-5', 'api_key': 'private-test-key'})
            assert response.status_code == 200
            assert runtime.s.google_project == 'target-project'
            assert runtime.s.google_location == 'europe-west4'
            public = (await client.get('/api/connections')).text
            assert all(value not in public for value in ['private-refresh', 'secret-client', 'private-test-key'])
            file = tmp_path / 'credentials/google-adc.json'
            assert stat.S_IMODE(file.stat().st_mode) == 0o600
            assert json.loads(file.read_text()) == adc
    finally:
        await runtime.close()


@pytest.mark.parametrize(('provider', 'kind'), [('gemini', Gemini), ('gemini_api', Gemini),
    ('openai', RemoteModel), ('anthropic', RemoteModel), ('local', LocalModel)])
def test_provider_selection_is_explicit_without_fallback(tmp_path, provider, kind):
    assert isinstance(make_provider(settings(tmp_path, provider=provider)), kind)
