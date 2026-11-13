"""One construction point for all real inference adapters."""

from .credentials import with_credentials
from .local_model import LocalModel
from .model import Gemini
from .remote_model import RemoteModel
from .vertex_claude import VertexClaude


def make_provider(settings):
    settings = with_credentials(settings)
    if settings.provider == 'local':
        return LocalModel(settings)
    if settings.provider in {'gemini', 'gemini_api'}:
        return Gemini(settings)
    if settings.provider == 'anthropic_vertex':
        return VertexClaude(settings)
    return RemoteModel(settings)
