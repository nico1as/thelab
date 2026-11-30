"""Resumable, verified installation used by the UI and CLI; no system changes."""

import hashlib
import json
import os
import platform
import shutil
import tarfile
import threading
import time
from pathlib import Path

import httpx

from .local_artifacts import artifacts


class DownloadCancelled(Exception):
    pass


class Installer:
    def __init__(self, root, progress=lambda **state: None):
        self.root = Path(root).resolve()
        self.progress = progress
        self.cancelled = threading.Event()

    def check(self):
        if self.cancelled.is_set():
            raise DownloadCancelled('Download paused. Partial files are kept for Resume.')

    def fetch(self, url, path, sha, size):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.check()
        self.progress(phase='verifying', file=path.name, downloaded=0, total=size)
        if path.is_file() and path.stat().st_size == size and self.digest(path) == sha:
            self.progress(downloaded=size)
            return path
        part = path.with_suffix(path.suffix + '.part')
        if part.exists() and part.stat().st_size > size:
            part.unlink()
        remaining = size - (part.stat().st_size if part.exists() else 0)
        if shutil.disk_usage(path.parent).free < remaining + 1024**3:
            raise ValueError('Insufficient disk space: keep at least 1 GB free in addition to this download.')
        # Requests honor the host proxy/CA configuration for enterprise networks.
        with httpx.Client(timeout=httpx.Timeout(60, connect=30), follow_redirects=True) as client:
            for attempt in range(4):
                self.check()
                offset = part.stat().st_size if part.exists() else 0
                if offset == size:
                    break
                try:
                    with client.stream('GET', url, headers={'Range': f'bytes={offset}-', 'Accept-Encoding': 'identity'}) as response:
                        response.raise_for_status()
                        if response.status_code == 206:
                            expected = f'bytes {offset}-{size - 1}/{size}'
                            if response.headers.get('content-range') != expected:
                                raise ValueError('Unexpected download range; partial file preserved.')
                        elif response.status_code == 200:
                            offset = 0  # Range unsupported: safely restart, never append a whole response.
                        else:
                            raise ValueError('Unexpected download response')
                        self.progress(phase='downloading', downloaded=offset)
                        last = 0
                        with part.open('ab' if offset else 'wb') as output:
                            for chunk in response.iter_bytes(1024 * 1024):
                                self.check()
                                if offset + len(chunk) > size:
                                    raise ValueError('Download larger than the pinned artifact size')
                                output.write(chunk)
                                offset += len(chunk)
                                if time.monotonic() - last > .5:
                                    self.progress(downloaded=offset)
                                    last = time.monotonic()
                        if offset != size:
                            raise httpx.ReadError('Incomplete artifact')
                    break
                except httpx.HTTPError:
                    if attempt == 3:
                        raise ValueError('Download failed. Check internet/proxy/certificate settings, then Resume.') from None
                    if self.cancelled.wait(2**attempt):
                        self.check()
        self.progress(phase='verifying', downloaded=size)
        if self.digest(part) != sha:
            part.unlink(missing_ok=True)
            raise ValueError('SHA256 mismatch: corrupt partial file removed. Retry the download.')
        part.replace(path)
        return path

    def digest(self, path):
        digest = hashlib.sha256()
        with path.open('rb') as source:
            while chunk := source.read(8 * 1024 * 1024):
                self.check()
                digest.update(chunk)
        return digest.hexdigest()

    def engine(self):
        manifest = self.root / 'installed.json'
        if manifest.exists():
            engine = json.loads(manifest.read_text()).get('engine', {})
            binary = Path(engine.get('binary', '')).resolve()
            if binary.is_relative_to(self.root / 'engine') and binary.is_file():
                return engine
        if platform.system() != 'Linux' or platform.machine() not in {'x86_64', 'AMD64'}:
            raise ValueError('Managed installation requires Linux x64 with NVIDIA CUDA. Use LM Studio on Mac/Windows.')
        with httpx.Client(timeout=45, follow_redirects=True) as client:
            base = 'https://api.github.com/repos/ggml-org/llama.cpp/releases/'
            release = client.get(base + 'latest').raise_for_status().json()
            pointer = next((x for x in release['assets'] if x['name'] == 'nightly-tag.txt'), None)
            if pointer:
                tag = client.get(pointer['browser_download_url']).raise_for_status().text.strip()
                if not tag.startswith('b') or not tag[1:].isdigit():
                    raise ValueError('Unrecognized llama.cpp release')
                release = client.get(base + 'tags/' + tag).raise_for_status().json()
        selected = [a for a in release['assets'] if 'ubuntu-cuda-12.8-x64' in a['name'] and a['name'].endswith('.tar.gz')]
        if not selected:
            raise ValueError('No supported CUDA release available. Use an external local engine.')
        directory = self.root / 'engine' / release['tag_name']
        directory.mkdir(parents=True, exist_ok=True)
        for asset in selected:
            sha = asset.get('digest', '').removeprefix('sha256:')
            if len(sha) != 64:
                raise ValueError('Engine release has no published SHA256')
            archive = self.fetch(asset['browser_download_url'], self.root / 'downloads' / asset['name'], sha, asset['size'])
            self.progress(phase='installing')
            with tarfile.open(archive) as tf:
                tf.extractall(directory, filter='data')
        binaries = list(directory.rglob('llama-server'))
        if len(binaries) != 1:
            raise ValueError('Expected one llama-server binary in the release')
        return dict(binary=str(binaries[0]), release=release['tag_name'], assets=[a['name'] for a in selected])

    def install(self, ident):
        # Cross-process ownership also protects a concurrent CLI invocation.
        self.root.mkdir(parents=True, exist_ok=True)
        import fcntl
        with (self.root / 'install.lock').open('w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Another local installation is running.') from None
            engine = self.engine()
            installed = []
            for artifact in artifacts(ident):
                # Per-model subdirectory prevents different mmproj-F16 names colliding.
                path = self.root / 'models' / ident / artifact['filename']
                old = self.root / 'models' / artifact['filename']
                if old.is_file() and artifact['role'] == 'weights':
                    path = old  # Keep existing multi-GB weights, no redundant copy/download.
                url = f"https://huggingface.co/{artifact['repository']}/resolve/{artifact['revision']}/{artifact['filename']}"
                self.fetch(url, path, artifact['sha256'], artifact['size'])
                installed.append({**artifact, 'path': str(path), 'verified_at': time.time()})
            self.check()
            manifest = self.root / 'installed.json'
            previous = json.loads(manifest.read_text()) if manifest.exists() else {'models': []}
            models = {m['id']: m for m in previous['models']}
            entry = {'id': ident, **installed[0]}
            if len(installed) > 1:
                entry['projector'] = installed[1]
            models[ident] = entry
            temporary = manifest.with_suffix('.tmp')
            with temporary.open('w') as stream:
                json.dump({'engine': engine, 'models': list(models.values())}, stream, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(manifest)
            return entry
