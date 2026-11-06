"""Immutable shared attachments; private captions stay in their conversation."""

import asyncio
import hashlib
import mimetypes
import os
import re
import shutil
import tempfile
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

from . import files
from .store import uid

MAX_BYTES = 100 * 1024 * 1024
NATIVE_MEDIA = {
    'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/heic', 'image/heif',
    'application/pdf', 'audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/mp4', 'audio/ogg',
    'audio/flac', 'audio/aac', 'video/mp4', 'video/mpeg', 'video/webm', 'video/quicktime',
}
SAFE_INLINE = NATIVE_MEDIA | {'text/plain'}


def display_name(value):
    name = str(value).replace('\\', '/').rsplit('/', 1)[-1]
    name = re.sub(r'[\x00-\x1f\x7f]', '', name).strip()[:180]
    if not name or name in {'.', '..'}:
        raise ValueError('Choose a file name')
    return name


def media_type(name, head=b''):
    # Never trust a client-supplied active MIME type on the controller origin.
    if head.startswith(b'%PDF-'):
        return 'application/pdf'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head[:6] in {b'GIF87a', b'GIF89a'}:
        return 'image/gif'
    return mimetypes.guess_type(name)[0] or 'application/octet-stream'


def capability(asset, settings):
    mime = asset['mime_type']
    if mime.startswith('text/') or mime in {'application/json', 'application/xml'}:
        return {'supported': True, 'mode': 'text', 'notice': 'Text can be read from the shared workspace.'}
    if settings.provider != 'gemini':
        return {'supported': False, 'mode': 'file', 'notice': 'This local adapter accepts text only. The file is available; its visual/audio/video content has not been analyzed.'}
    if not settings.model.startswith(('gemini-2.5', 'gemini-3')):
        return {'supported': False, 'mode': 'file', 'notice': 'Native media capabilities for this custom model are not declared. The original file is preserved.'}
    if mime not in NATIVE_MEDIA:
        return {'supported': False, 'mode': 'file', 'notice': 'This format is stored as a shared file; native model analysis is not supported. Convert it explicitly if needed.'}
    # Vertex standard Gemini 3 accepts 256 MB per inline part. Legacy 2.5
    # has smaller limits; avoid sending an oversized request repeatedly.
    limit = 100 * 1024 * 1024 if settings.model.startswith('gemini-3') else (
        50 * 1024 * 1024 if mime == 'application/pdf' else 20 * 1024 * 1024)
    if asset['size'] > limit:
        return {'supported': False, 'mode': 'file', 'notice': f'This file exceeds the {limit // 1024 // 1024} MB inline limit configured for this model. Use a smaller excerpt or choose another capable model.'}
    return {'supported': True, 'mode': 'native', 'notice': 'Sent directly to the selected Gemini model when addressed; provider context and media limits still apply.'}


class Assets:
    def __init__(self, runtime):
        self.runtime = runtime
        self.root = runtime.root / 'assets'
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = asyncio.Lock()
        self.max_bytes = int(os.environ.get('LAB_ATTACHMENT_MAX_BYTES', MAX_BYTES))

    def get(self, pid, ident):
        item = self.runtime.store.get(ident, 'asset')
        if item['project_id'] != pid:
            raise KeyError(ident)
        return self.public(item)

    def public(self, item):
        base = f"/api/projects/{item['project_id']}/assets/{item['id']}/content"
        return {**item, 'url': base, 'preview_url': base, 'download_url': base + '?download=true'}

    def listing(self, pid):
        self.runtime.store.get(pid, 'project')
        return [self.public(x) for x in self.runtime.store.list('asset', pid, 10000)]

    def bytes_used(self, pid):
        with self.runtime.store.lock:
            return self.runtime.store.db.execute(
                "SELECT COALESCE(SUM(json_extract(data,'$.size')),0) FROM records WHERE kind='asset' AND project=?", (pid,)
            ).fetchone()[0]

    def check_capacity(self, pid, extra):
        project = self.runtime.store.get(pid, 'project')
        used = self.runtime.project_disk_usage(pid)
        if used + extra > project['disk_bytes']:
            raise HTTPException(413, 'Project disk budget would be exceeded. Increase it in project settings before retrying.')

    def commit(self, pid, temporary, name, *, author='human', source_path=None, call_id=None, workspace_copy=True):
        """Install a completed upload/snapshot, then expose its metadata atomically."""
        size = temporary.stat().st_size
        if size > self.max_bytes:
            raise HTTPException(413, f'Attachment exceeds {self.max_bytes // 1024 // 1024} MB')
        self.check_capacity(pid, size * (2 if workspace_copy else 1))
        ident, name = uid(), display_name(name)
        destination = self.root / pid / ident
        destination.mkdir(parents=True)
        blob = destination / 'blob'
        digest = hashlib.sha256()
        with temporary.open('rb') as stream:
            head = stream.read(1024)
            digest.update(head)
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        shared = f'attachments/{ident}/{name}' if workspace_copy else source_path
        try:
            os.replace(temporary, blob)
            blob.chmod(0o600)
            if workspace_copy:
                files.write_bytes(self.runtime.workspace(pid), shared, blob.read_bytes())
            item = self.runtime.store.put('asset', pid, {
                'name': name, 'size': size, 'mime_type': media_type(name, head),
                'sha256': digest.hexdigest(), 'author': author, 'path': shared,
                'source_path': source_path, 'source_call': call_id, 'shared': True,
                'immutable': True,
            }, ident)
            self.runtime.store.event(pid, 'asset.created', self.public(item))
            return self.public(item)
        except BaseException:
            shutil.rmtree(destination, ignore_errors=True)
            raise

    async def upload(self, pid, request, name):
        self.runtime.store.get(pid, 'project')
        name = display_name(name)
        declared = request.headers.get('content-length')
        if declared and int(declared) > self.max_bytes:
            raise HTTPException(413, 'Attachment exceeds the upload limit')
        # One staged transfer at a time bounds temporary disk consumption as well
        # as races between concurrent capacity checks. Cancellation removes it.
        async with self.lock:
            fd, value = tempfile.mkstemp(prefix='upload-', dir=self.root)
            temporary = Path(value)
            size = 0
            try:
                with os.fdopen(fd, 'wb') as output:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise HTTPException(413, 'Attachment exceeds the upload limit')
                        await asyncio.to_thread(output.write, chunk)
                return await asyncio.to_thread(self.commit, pid, temporary, name)
            finally:
                temporary.unlink(missing_ok=True)

    async def publish(self, pid, aid, path, call_id=None):
        async with self.lock:
            fd, value = tempfile.mkstemp(prefix='publish-', dir=self.root)
            temporary = Path(value)
            try:
                with os.fdopen(fd, 'wb') as output, files.open_regular(self.runtime.workspace(pid), path) as source:
                    size = 0
                    while chunk := await asyncio.to_thread(source.read, 1024 * 1024):
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise ValueError('Artifact exceeds attachment size limit')
                        await asyncio.to_thread(output.write, chunk)
                return await asyncio.to_thread(self.commit, pid, temporary, Path(path).name,
                                               author=aid, source_path=path, call_id=call_id, workspace_copy=False)
            finally:
                temporary.unlink(missing_ok=True)


def history_parts(runtime, messages, settings):
    """References persist in history. Only the provider hydrates media bytes."""
    parts, seen = [], set()
    for message in messages:
        for ident in message.get('attachments', []):
            if isinstance(ident, dict):
                ident = ident['id']
            if ident in seen:
                continue
            seen.add(ident)
            item = runtime.assets.get(message['project_id'], ident)
            cap = capability(item, settings)
            text = f"Shared attachment {item['id']}: {item['name']} ({item['mime_type']}, {item['size']} bytes), workspace path {item['path']}. "
            # Keep portable references even when the initial recipient is text
            # only. The *current* provider decides how to project them; a later
            # model change must not lose a still-unprocessed image or video.
            if item['mime_type'] in NATIVE_MEDIA:
                parts.append({'text': text, '_asset': {'project_id': item['project_id'], 'id': item['id'],
                                                      'mime_type': item['mime_type'], 'sha256': item['sha256'],
                                                      'size': item['size']}})
            else:
                parts.append({'text': text + cap['notice'] + ' Do not claim you analyzed unsupported content.'})
    return [{'role': 'user', 'parts': parts}] if parts else []


def hydrate(history, settings):
    """Build SDK parts using only controller-created references, never arbitrary paths."""
    from google.genai import types
    result = []
    for turn in history:
        parts = []
        for part in turn.get('parts', []):
            reference = part.get('_asset')
            parts.append(types.Part.model_validate({k: v for k, v in part.items() if k != '_asset'}))
            if not reference:
                continue
            pid, ident = reference['project_id'], reference['id']
            if not re.fullmatch(r'[a-f0-9]{16}', pid) or not re.fullmatch(r'[a-f0-9]{16}', ident):
                raise ValueError('Invalid attachment reference')
            cap = capability(reference, settings)
            if not cap['supported'] or cap['mode'] != 'native':
                parts.append(types.Part.from_text(text=cap['notice']))
                continue
            raw = files.read_bytes(Path(settings.data_dir).resolve() / 'assets', f'{pid}/{ident}/blob',
                                   MAX_BYTES, internal=True)
            if hashlib.sha256(raw).hexdigest() != reference['sha256']:
                raise ValueError('Attachment integrity mismatch; original reference preserved')
            cap = capability({**reference, 'size': len(raw)}, settings)
            if cap['supported'] and cap['mode'] == 'native':
                parts.append(types.Part.from_bytes(data=raw, mime_type=reference['mime_type']))
            else:
                parts.append(types.Part.from_text(text=cap['notice']))
        result.append(types.Content(role=turn.get('role', 'user'), parts=parts))
    return result


def install_assets(app, runtime):
    runtime.assets = getattr(runtime, "assets", None) or Assets(runtime)

    @app.get('/api/projects/{pid}/assets')
    async def listing(pid: str):
        return {'items': runtime.assets.listing(pid), 'max_bytes': runtime.assets.max_bytes,
                'sharing': 'Files are shared with the project team; message text keeps its conversation privacy.'}

    @app.post('/api/projects/{pid}/assets', status_code=201)
    async def upload(pid: str, request: Request, filename: str):
        return await runtime.assets.upload(pid, request, filename)

    @app.post('/api/projects/{pid}/assets/publish', status_code=201)
    async def publish(pid: str, body: dict):
        runtime.store.get(pid, 'project')
        return await runtime.assets.publish(pid, 'human', str(body['path']))

    @app.get('/api/projects/{pid}/assets/{ident}/content')
    async def content(pid: str, ident: str, download: bool = False):
        item = runtime.assets.get(pid, ident)
        inline = not download and item['mime_type'] in SAFE_INLINE
        return FileResponse(runtime.assets.root / pid / ident / 'blob',
                            media_type=item['mime_type'] if inline else 'application/octet-stream',
                            filename=item['name'], content_disposition_type='inline' if inline else 'attachment',
                            headers={'Content-Security-Policy': "sandbox; default-src 'none'; style-src 'unsafe-inline'",
                                     'Cache-Control': 'private, max-age=31536000, immutable',
                                     'X-Content-Type-Options': 'nosniff'})

    @app.post('/api/projects/{pid}/assets/{ident}/preview')
    async def preview(pid: str, ident: str):
        item = runtime.assets.get(pid, ident)
        if item['mime_type'] not in {'text/html', 'image/svg+xml'}:
            return {'url': item['preview_url'], 'immutable': True}
        url = runtime.workbench.preview_file('asset:' + pid + ':' + ident,
                                            runtime.assets.root / pid / ident / 'blob', item['mime_type'])
        return {'url': url, 'immutable': True,
                'notice': 'Isolated snapshot preview. Only this file was captured; use a running service for a multi-file web app.'}

    @app.get('/api/projects/{pid}/assets/{ident}')
    async def detail(pid: str, ident: str):
        return runtime.assets.get(pid, ident)
