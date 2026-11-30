"""Immutable shared attachments; private captions stay in their conversation."""

import asyncio
import hashlib
import mimetypes
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

from . import files
from .artifact_bundle import capture, project_path
from .previews import Preview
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
    if settings.provider == 'local' and settings.local_vision:
        if mime in {'image/png', 'image/jpeg', 'image/webp'} and asset['size'] <= 10 * 1024 * 1024:
            return {'supported': True, 'mode': 'native', 'notice': 'Image sent to the selected local vision model. Audio, video and PDF require explicit conversion.'}
        return {'supported': False, 'mode': 'file', 'notice': 'Local vision accepts PNG, JPEG and WebP images up to 10 MB. Other files remain available in the workspace.'}
    if settings.provider not in {'gemini', 'gemini_api'}:
        return {'supported': False, 'mode': 'file', 'notice': 'This adapter currently accepts text only. The file is available; its visual/audio/video content has not been analyzed.'}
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
        self.previews = {}
        self.max_bytes = int(os.environ.get('LAB_ATTACHMENT_MAX_BYTES', MAX_BYTES))

    def get(self, pid, ident):
        item = self.runtime.store.get(ident, 'asset')
        if item['project_id'] != pid:
            raise KeyError(ident)
        return self.public(item)

    def public(self, item):
        base = f"/api/projects/{item['project_id']}/assets/{item['id']}/content"
        result = {**item, 'url': base, 'preview_url': base, 'download_url': base + '?download=true'}
        if item['mime_type'] in {'text/html', 'image/svg+xml'}:
            result['render_notice'] = ('Displayed directly in chat as a saved static preview. Publish built HTML/SVG, '
                                       'not JSX or server source. Local references are captured; use files for '
                                       'variable-built paths. External resources and server APIs are unavailable.')
        return result

    def listing(self, pid):
        self.runtime.store.get(pid, 'project')
        return [self.public(x) for x in self.runtime.store.list('asset', pid, 10000)]

    def bytes_used(self, pid):
        with self.runtime.store.lock:
            return self.runtime.store.db.execute(
                "SELECT COALESCE(SUM(json_extract(data,'$.size') + COALESCE(json_extract(data,'$.bundle.bytes'),0)),0) "
                "FROM records WHERE kind='asset' AND project=?", (pid,)
            ).fetchone()[0]

    def check_capacity(self, pid, extra):
        project = self.runtime.store.get(pid, 'project')
        used = self.runtime.project_disk_usage(pid)
        if used + extra > project['disk_bytes']:
            raise HTTPException(413, 'Project disk budget would be exceeded. Increase it in project settings before retrying.')

    def commit(self, pid, temporary, name, *, author='human', source_path=None, call_id=None, workspace_copy=True,
               bundle=None, bundle_directory=None):
        """Install a completed upload/snapshot, then expose its metadata atomically."""
        size = temporary.stat().st_size
        if size > self.max_bytes:
            raise HTTPException(413, f'Attachment exceeds {self.max_bytes // 1024 // 1024} MB')
        self.check_capacity(pid, size * (2 if workspace_copy else 1) + (bundle or {}).get('bytes', 0))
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
            if bundle_directory is not None:
                os.replace(bundle_directory, destination / 'bundle')
            if workspace_copy:
                files.write_bytes(self.runtime.workspace(pid), shared, blob.read_bytes())
            item = self.runtime.store.put('asset', pid, {
                'name': name, 'size': size, 'mime_type': media_type(name, head),
                'sha256': digest.hexdigest(), 'author': author, 'path': shared,
                'source_path': source_path, 'source_call': call_id, 'shared': True,
                'immutable': True,
                **({'bundle': bundle} if bundle else {}),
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

    async def publish(self, pid, aid, path, call_id=None, *, include=None):
        path = project_path(path)
        async with self.lock:
            fd, value = tempfile.mkstemp(prefix='publish-', dir=self.root)
            temporary = Path(value)
            bundle_directory = None
            try:
                with os.fdopen(fd, 'wb') as output, files.open_regular(self.runtime.workspace(pid), path, internal=True) as source:
                    size = 0
                    while chunk := await asyncio.to_thread(source.read, 1024 * 1024):
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise ValueError('Artifact exceeds attachment size limit')
                        await asyncio.to_thread(output.write, chunk)
                bundle = None
                if Path(path).suffix.lower() in {'.html', '.htm', '.svg'}:
                    bundle_directory = Path(tempfile.mkdtemp(prefix='bundle-', dir=self.root))
                    bundle = await asyncio.to_thread(capture, self.runtime.workspace(pid), path, temporary,
                                                     bundle_directory, self.max_bytes, include)
                elif include:
                    raise ValueError('Additional files are supported for HTML and SVG artifacts only')
                return await asyncio.to_thread(self.commit, pid, temporary, Path(path).name,
                                               author=aid, source_path=path, call_id=call_id, workspace_copy=False,
                                               bundle=bundle, bundle_directory=bundle_directory)
            except OSError as error:
                raise ValueError(f'Cannot publish {path}: only readable regular project files are supported ({error.strerror})') from error
            finally:
                temporary.unlink(missing_ok=True)
                if bundle_directory is not None:
                    shutil.rmtree(bundle_directory, ignore_errors=True)

    def preview(self, pid, ident):
        item = self.get(pid, ident)
        if item['mime_type'] not in {'text/html', 'image/svg+xml'}:
            return {'url': item['preview_url'], 'immutable': True}
        key = (pid, ident)
        entry = item.get('bundle', {}).get('entry', item['name'])
        directory = self.root / pid / ident
        captured = {resource['path'] for resource in item.get('bundle', {}).get('files', [])}
        if key not in self.previews:
            def source(method, request_path, _headers, _body):
                # There is no filesystem fallback: only manifest-listed resources can be served.
                relative = unquote(urlsplit(request_path).path).removeprefix('/')
                if method not in {'GET', 'HEAD'}:
                    return 405, [], b'Read-only artifact'
                # A built site often lives under dist/ but uses /assets/ URLs.
                # Its entry directory also acts as its static web root.
                local = str(Path(entry).parent / relative)
                if relative in {'', entry}:
                    raw = files.read_bytes(directory, 'blob', self.max_bytes, internal=True)
                    mime = item['mime_type']
                elif relative in captured or local in captured:
                    resource = relative if relative in captured else local
                    raw = files.read_bytes(directory / 'bundle', resource, self.max_bytes, internal=True)
                    mime = media_type(resource, raw[:1024])
                else:
                    return 404, [], b'Not captured in this artifact'
                return 200, [('Content-Type', mime)], raw

            self.previews[key] = Preview(source, bind_host=self.runtime.s.preview_bind_host,
                                       port=self.runtime.s.preview_port)
        return {'url': self.previews[key].url + quote(entry, safe='/'), 'immutable': True,
                'notice': 'Saved static preview. Its captured local resources stay unchanged; server APIs and external network resources are unavailable.',
                'warnings': item.get('bundle', {}).get('notices', [])}

    async def delete_project(self, pid):
        for key in [key for key in self.previews if key[0] == pid]:
            await asyncio.to_thread(self.previews.pop(key).close)

    async def close(self):
        for preview in list(self.previews.values()):
            await asyncio.to_thread(preview.close)
        self.previews.clear()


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


def attachment_bytes(reference, settings):
    """Only immutable controller attachments; no workspace paths or remote URLs."""
    pid, ident = reference['project_id'], reference['id']
    if not re.fullmatch(r'[a-f0-9]{16}', pid) or not re.fullmatch(r'[a-f0-9]{16}', ident):
        raise ValueError('Invalid attachment reference')
    raw = files.read_bytes(Path(settings.data_dir).resolve() / 'assets', f'{pid}/{ident}/blob',
                           MAX_BYTES, internal=True)
    if hashlib.sha256(raw).hexdigest() != reference['sha256']:
        raise ValueError('Attachment integrity mismatch; original reference preserved')
    return raw


def hydrate(history, settings):
    """Build SDK parts using only controller-created references, never arbitrary paths."""
    from google.genai import types
    result = []
    for turn in history:
        parts = []
        for part in turn.get('parts', []):
            if '_provider_state' in part:
                continue
            reference = part.get('_asset')
            parts.append(types.Part.model_validate({k: v for k, v in part.items() if k != '_asset'}))
            if not reference:
                continue
            cap = capability(reference, settings)
            if not cap['supported'] or cap['mode'] != 'native':
                parts.append(types.Part.from_text(text=cap['notice']))
                continue
            raw = attachment_bytes(reference, settings)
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
        return await runtime.assets.publish(pid, 'human', str(body['path']), include=body.get('files'))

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
        return runtime.assets.preview(pid, ident)

    @app.get('/api/projects/{pid}/assets/{ident}')
    async def detail(pid: str, ident: str):
        return runtime.assets.get(pid, ident)
