"""Controller-only credentials. Public inference settings never contain secrets."""

import json
import os
import tempfile
from pathlib import Path

from .config import Settings

KEY_FIELDS = {'gemini_api': 'GEMINI_API_KEY', 'openai': 'OPENAI_API_KEY',
              'anthropic': 'ANTHROPIC_API_KEY'}


def private_write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.save-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def saved_keys(settings):
    path = settings.data_dir / 'credentials' / 'api-keys.json'
    return json.loads(path.read_text()) if path.exists() else {}


def with_credentials(settings):
    values = settings.model_dump()
    saved = saved_keys(settings)
    for provider, alias in KEY_FIELDS.items():
        current = getattr(settings, provider + '_key' if provider == 'gemini_api' else provider + '_api_key')
        values[alias] = saved.get(provider) or current
    adc = settings.data_dir / 'credentials' / 'google-adc.json'
    values['GOOGLE_APPLICATION_CREDENTIALS'] = adc if adc.exists() else settings.credentials_file
    return Settings(_env_file=None, **values)


def api_key(settings):
    field = 'gemini_api_key' if settings.provider == 'gemini_api' else settings.provider + '_api_key'
    value = getattr(settings, field, None)
    if not value or not value.get_secret_value().strip():
        raise ValueError('Connect this provider in Models & connections before starting an agent.')
    return value.get_secret_value()


def configured(settings):
    if settings.provider == 'local':
        return bool(settings.local_base_url and settings.local_model)
    if settings.provider in KEY_FIELDS:
        try:
            return bool(api_key(settings))
        except ValueError:
            return False
    if not settings.google_project:
        return False
    if settings.credentials_file:
        return settings.credentials_file.is_file()
    # Do not contact a metadata server during a health/UI request.
    return (Path.home() / '.config/gcloud/application_default_credentials.json').is_file()


def save_key(settings, provider, value):
    if provider not in KEY_FIELDS:
        raise ValueError('This connection does not use an API key')
    if not value or len(value) > 8192 or any(c.isspace() for c in value):
        raise ValueError('Enter an API key without spaces or line breaks')
    keys = saved_keys(settings)
    keys[provider] = value
    private_write(settings.data_dir / 'credentials' / 'api-keys.json', keys)


def save_adc(settings, value):
    if not isinstance(value, dict):
        raise ValueError('Choose an ADC JSON file')
    required = {'authorized_user': ('client_id', 'client_secret', 'refresh_token'),
                'service_account': ('client_email', 'private_key', 'token_uri')}
    fields = required.get(value.get('type'))
    if not fields or any(not isinstance(value.get(k), str) or not value[k] for k in fields):
        raise ValueError('Upload an authorized-user ADC or service-account JSON file. '
                         'Other credential types can be configured with GOOGLE_APPLICATION_CREDENTIALS.')
    private_write(settings.data_dir / 'credentials' / 'google-adc.json', value)
