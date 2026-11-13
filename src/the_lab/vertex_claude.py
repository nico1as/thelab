"""Claude Messages over Vertex AI, using controller-owned Google ADC.

Reuse Claude's native tool/reasoning replay and THELAB's bounded generation loop.
Only transport/authentication differ; no Claude Code process or API key is used.
"""

import asyncio
import re

import google.auth
import httpx
from google.auth.transport.requests import Request

from .remote_model import RemoteModel


def vertex_base_url(settings):
    project, region = settings.google_project, settings.google_location
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]*', project):
        raise ValueError('Claude on Vertex AI needs a valid target Google Cloud project')
    if not re.fullmatch(r'[a-z][a-z0-9-]*', region):
        raise ValueError('Choose a Vertex region, eu, us or global')
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.@-]*', settings.model):
        raise ValueError('Enter a Claude Vertex model ID, not a URL or resource path')
    if settings.model == 'claude-sonnet-5-5' and region not in {'eu', 'us', 'global'}:
        raise ValueError('Claude Sonnet 5.5 requires eu, us or global; single-region endpoints are not supported')
    if region == 'global':
        host = 'aiplatform.googleapis.com'
    elif region in {'eu', 'us'}:
        host = f'aiplatform.{region}.rep.googleapis.com'
    else:
        host = f'{region}-aiplatform.googleapis.com'
    return f'https://{host}/v1/projects/{project}/locations/{region}/publishers/anthropic/models'


class VertexClaude(RemoteModel):
    def __init__(self, settings):
        self.s = settings
        self.label = 'Claude · Vertex AI'
        self.base_url = vertex_base_url(settings)
        self._client = None
        self._credentials = None
        self._auth_lock = asyncio.Lock()

    @property
    def client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=180)
        return self._client

    def _headers(self, url):
        # Loading/refreshing ADC can make blocking network calls. This method
        # runs off the event loop under a lock shared by this provider instance.
        if self._credentials is None:
            scopes = ['https://www.googleapis.com/auth/cloud-platform']
            if self.s.credentials_file:
                self._credentials, _ = google.auth.load_credentials_from_file(
                    str(self.s.credentials_file), scopes=scopes)
            else:
                self._credentials, _ = google.auth.default(scopes=scopes)
        headers = {}
        transport = Request()
        try:
            self._credentials.before_request(transport, 'POST', url, headers)
        finally:
            transport.session.close()
        return headers

    def wire_request(self, path, body):
        payload = dict(body)
        if path == '/messages':
            model = payload.pop('model')
            payload['anthropic_version'] = 'vertex-2023-10-16'
        elif path == '/messages/count_tokens':
            model = 'count-tokens'  # Unlike generation, counting keeps model in the body.
        else:
            raise ValueError('Unsupported Claude Vertex operation')
        return f'{self.base_url}/{model}:rawPredict', payload

    async def post(self, path, body):
        url, payload = self.wire_request(path, body)
        async with self._auth_lock:
            headers = await asyncio.to_thread(self._headers, url)
        return await self.client.post(url, json=payload, headers=headers)
