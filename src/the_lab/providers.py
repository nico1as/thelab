"""One construction point for all real inference adapters."""

from .credentials import with_credentials
from .local_model import LocalModel
from .model import Gemini
from .remote_model import RemoteModel


def make_provider(settings):
    settings = with_credentials(settings)
    if settings.provider == 'local':
        return LocalModel(settings)
    if settings.provider in {'gemini', 'gemini_api'}:
        return Gemini(settings)
    return RemoteModel(settings)
