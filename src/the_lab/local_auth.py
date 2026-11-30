"""Endpoint-scoped local engine tokens, never persisted in agent selections."""

import json
from pathlib import Path


def headers(data_dir, base_url):
    path = Path(data_dir) / 'credentials' / 'local-api-keys.json'
    tokens = json.loads(path.read_text()) if path.is_file() else {}
    token = tokens.get(base_url.rstrip('/'))
    return {'Authorization': 'Bearer ' + token} if token else {}


def save(data_dir, base_url, token):
    from .credentials import private_write
    path = Path(data_dir) / 'credentials' / 'local-api-keys.json'
    tokens = json.loads(path.read_text()) if path.is_file() else {}
    if len(token) > 8192 or any(c.isspace() for c in token):
        raise ValueError('Invalid local engine token')
    if token:
        tokens[base_url.rstrip('/')] = token
    else:
        tokens.pop(base_url.rstrip('/'), None)
    private_write(path, tokens)
