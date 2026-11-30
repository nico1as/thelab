"""Human-managed connection setup; API responses contain no credentials."""

import asyncio
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from . import agent_inference
from .credentials import KEY_FIELDS, configured, save_adc, save_key, with_credentials
from .inference_catalog import PRESETS
from .inference_settings import InferenceSettings

LABELS = {'gemini_api': 'Gemini · API key', 'openai': 'OpenAI', 'anthropic': 'Claude · Anthropic',
          'anthropic_vertex': 'Claude · Vertex AI', 'gemini': 'Gemini · Vertex AI', 'local': 'Local model'}


class ConnectionDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['gemini', 'gemini_api', 'openai', 'anthropic', 'anthropic_vertex', 'local']
    model: str = Field(min_length=1, max_length=120)
    api_key: SecretStr | None = None
    google_project: str = Field(default='', max_length=120)
    google_location: str = Field(default='eu', min_length=1, max_length=60)
    adc: dict | None = None
    local_base_url: str | None = None
    local_vision: bool = False


def status(settings):
    settings = with_credentials(settings)
    return {'setup_required': not configured(settings), 'active_provider': settings.provider,
            'providers': [{'id': name, 'label': label,
                           'configured': configured(settings.reconfigured({'provider': name}))}
                          for name, label in LABELS.items()]}


def install_connections(app, runtime, apply_inference):
    lock = asyncio.Lock()

    @app.get('/api/connections')
    async def connections():
        return {**status(runtime.s), 'settings': InferenceSettings.model_validate(runtime.s.model_dump()).model_dump(),
                'presets': runtime.local_server.catalog()}

    @app.post('/api/connections')
    async def save_connection(request: Request):
        async with lock:
            if not runtime.inference_gate.is_set() or any(not t.done() for t in runtime.tasks.values()):
                raise HTTPException(409, 'Pause working agents before changing connections; their histories are preserved.')
            data = bytearray()
            async for chunk in request.stream():
                data.extend(chunk)
                if len(data) > 1024 * 1024:
                    raise HTTPException(413, 'Connection settings exceed 1 MB')
            try:
                draft = ConnectionDraft.model_validate_json(bytes(data))
            except ValidationError:
                # Never reflect the supplied key/ADC in a validation error.
                raise HTTPException(400, 'Invalid connection settings; check provider, model and credential format.') from None
            values = InferenceSettings.model_validate(runtime.s.model_dump()).model_dump()
            changed = draft.provider != runtime.s.provider or draft.model != runtime.s.active_model
            values.update(provider=draft.provider)
            if draft.provider in {'gemini', 'anthropic_vertex'}:
                values.update(google_project=draft.google_project.strip(), google_location=draft.google_location)
                if not values['google_project']:
                    raise HTTPException(400, 'Vertex AI needs a target Google Cloud project')
            values['local_model' if draft.provider == 'local' else 'model'] = draft.model
            if changed:
                values.update(thinking_level='auto', input_usd_per_million=0, output_usd_per_million=0,
                              context_window_tokens=131072, model_output_tokens=16384)
                preset = next((p for p in PRESETS if p['settings']['provider'] == draft.provider
                    and p['settings'].get('model', p['settings'].get('local_model')) == draft.model), None)
                if preset:
                    values.update(preset['settings'])
                    if draft.provider in {'gemini', 'anthropic_vertex'}:
                        values['google_location'] = draft.google_location
            if draft.provider == 'local' and draft.local_base_url:
                values['local_base_url'] = draft.local_base_url
            if draft.provider == 'local':
                values['local_vision'] = draft.local_vision
            candidate = InferenceSettings.model_validate(values)
            agent_inference.configured(runtime.s, {k: v for k, v in candidate.model_dump().items()
                                                   if k in agent_inference.FIELDS})
            if draft.adc is not None:
                if draft.provider not in {'gemini', 'anthropic_vertex'}:
                    raise HTTPException(400, 'ADC files are only used by Vertex AI')
                save_adc(runtime.s, draft.adc)
            if draft.api_key and draft.api_key.get_secret_value():
                save_key(runtime.s, draft.provider, draft.api_key.get_secret_value().strip())
            if draft.provider in KEY_FIELDS and not configured(with_credentials(runtime.s).reconfigured({'provider': draft.provider})):
                raise HTTPException(400, 'Enter an API key for this provider')
            runtime.inference_gate.clear()
            try:
                result = await apply_inference(candidate)
                # Rotate cached clients only while idle; new clients read controller credentials.
                cached, runtime.providers = runtime.providers, {}
                await asyncio.gather(*(p.close() for p in cached.values()))
            finally:
                runtime.inference_gate.set()
            return {**status(runtime.s), 'saved': True, 'notice': result['notice']}
