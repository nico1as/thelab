"""Wire contract and real settings routes; no cloud responses are simulated."""

import json

import httpx
import pytest

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.credentials import save_adc
from the_lab.inference_settings import load_configuration
from the_lab.model import Gemini
from the_lab.providers import make_provider
from the_lab.vertex_claude import VertexClaude


def selection(tmp_path, **overrides):
    return Settings(_env_file=None, data_dir=tmp_path, **{
        'provider': 'anthropic_vertex', 'google_project': 'target-project',
        'google_location': 'eu', 'model': 'claude-opus-4-6',
        'context_window_tokens': 1_000_000, **overrides})


@pytest.mark.parametrize(('region', 'host'), [
    ('eu', 'aiplatform.eu.rep.googleapis.com'), ('us', 'aiplatform.us.rep.googleapis.com'),
    ('global', 'aiplatform.googleapis.com'), ('europe-west1', 'europe-west1-aiplatform.googleapis.com')])
def test_vertex_routes_and_native_tool_schema(tmp_path, region, host):
    provider = make_provider(selection(tmp_path, google_location=region, thinking_level='high'))
    assert isinstance(provider, VertexClaude)
    body = provider.request_body([{'role': 'user', 'content': 'Read marker.txt'}], tools=True)
    url, wire = provider.wire_request('/messages', body)
    assert url == f'https://{host}/v1/projects/target-project/locations/{region}/publishers/anthropic/models/claude-opus-4-6:rawPredict'
    assert wire['anthropic_version'] == 'vertex-2023-10-16'
    assert 'model' not in wire and body['model'] == 'claude-opus-4-6'
    assert wire['thinking'] == {'type': 'adaptive'}
    assert wire['output_config'] == {'effort': 'high'}
    assert all('input_schema' in t for t in wire['tools'])
    url, wire = provider.wire_request('/messages/count_tokens', {'model': body['model'], 'messages': body['messages']})
    assert url.endswith('/models/count-tokens:rawPredict')
    assert wire['model'] == body['model'] and 'anthropic_version' not in wire


@pytest.mark.parametrize('overrides', [
    {'google_project': ''}, {'google_project': '../other'}, {'google_location': 'eu/../../elsewhere'},
    {'model': 'claude-opus-4-6?query=value'},
    {'model': 'claude-sonnet-5-5', 'google_location': 'europe-west4'}])
def test_invalid_routing_rejected_without_network(tmp_path, overrides):
    with pytest.raises(ValueError):
        make_provider(selection(tmp_path, **overrides))


@pytest.mark.asyncio
async def test_vertex_connection_reuses_adc_keeps_existing_agents_and_persists_1m(tmp_path):
    settings = selection(tmp_path, provider='gemini', model='gemini-3.7-flash')
    save_adc(settings, {'type': 'authorized_user', 'client_id': 'fixture-not-used',
        'client_secret': 'private-fixture', 'refresh_token': 'private-refresh'})
    app = create_app(settings)
    runtime = app.state.runtime
    runtime.closing = True
    project = runtime.project('Existing Gemini team', '')
    before = runtime.agent_inference(project['director'])
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://testserver') as client:
            for model in ['claude-sonnet-5-5', 'claude-opus-4-6']:
                result = await client.post('/api/connections', json={
                    'provider': 'anthropic_vertex', 'model': model,
                    'google_project': 'target-project', 'google_location': 'eu'})
                assert result.status_code == 200, result.text
                assert not result.json()['setup_required']
                restored = load_configuration(Settings(_env_file=None, data_dir=tmp_path))
                assert restored.provider == 'anthropic_vertex' and restored.model == model
                assert restored.context_window_tokens == 1_000_000
                assert restored.input_usd_per_million > 0 and restored.output_usd_per_million > 0
                assert restored.credentials_file == tmp_path / 'credentials/google-adc.json'
                assert runtime.agent_inference(project['director']) == before
                public = (await client.get('/api/connections')).text
                assert 'private-' not in public and 'private-' not in (tmp_path / 'inference.json').read_text()
                assert not (tmp_path / 'credentials/api-keys.json').exists()
            # Select Claude only for a new teammate. Children inherit it while
            # the director keeps Gemini; no provider generation is scheduled.
            peer = runtime.agent(project['id'], 'Reviewer', 'Review', project['director'])
            selected = await client.post(f'/api/agents/{peer["id"]}/inference/select', json={
                'preset': 'vertex-claude-sonnet-5-5', 'thinking': 'high'})
            assert selected.status_code == 202, selected.text
            child = runtime.agent(project['id'], 'Researcher', 'Inspect', peer['id'])
            assert isinstance(runtime.model_for(project['director']), Gemini)
            assert isinstance(runtime.model_for(peer['id']), VertexClaude)
            assert runtime.agent_settings(child['id']).provider == 'anthropic_vertex'
            assert runtime.agent_settings(child['id']).context_window_tokens == 1_000_000
            assert runtime.agent_settings(child['id']).thinking_level == 'high'
            previous = json.loads((tmp_path / 'inference.json').read_text())
            invalid = await client.post('/api/connections', json={
                'provider': 'anthropic_vertex', 'model': 'claude-sonnet-5-5',
                'google_project': 'target-project', 'google_location': 'europe-west4'})
            assert invalid.status_code == 400
            assert json.loads((tmp_path / 'inference.json').read_text()) == previous
    finally:
        await runtime.close()
