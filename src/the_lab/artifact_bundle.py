"""Capture only referenced static resources, never a whole workspace or environment."""

import hashlib
import posixpath
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import files

MAX_FILES = 128
PRIVATE_SUFFIXES = {'.pem', '.key', '.p12', '.pfx', '.sqlite', '.sqlite3', '.db'}


def project_path(value):
    """A lexical path lets open_regular reject even in-project symlinks."""
    value = str(value)
    if value.startswith('/project/'):
        value = value[len('/project/'):]
    if value.startswith('/') or '\\' in value or '\x00' in value:
        raise ValueError('Artifact paths must stay inside the project')
    value = posixpath.normpath(value)
    parts = Path(value).parts
    if not parts or any(part.startswith('.') or part in files.IGNORED for part in parts):
        raise ValueError('Artifact bundles cannot include hidden, environment or internal files')
    if Path(value).suffix.lower() in PRIVATE_SUFFIXES:
        raise ValueError('Artifact bundles cannot include credential or database files')
    return value


class References(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls, self.inline, self.mode, self.base = [], [], None, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'base' and attrs.get('href'):
            self.base = attrs['href']
        for attr in ('src', 'poster'):
            if attrs.get(attr):
                self.urls.append(attrs[attr])
        if tag in {'link', 'image', 'use'}:
            for attr in ('href', 'xlink:href'):
                if attrs.get(attr):
                    self.urls.append(attrs[attr])
        if tag == 'a' and attrs.get('href', '').split('?')[0].endswith(('.html', '.htm')):
            self.urls.append(attrs['href'])
        if attrs.get('srcset') and not attrs['srcset'].lstrip().startswith('data:'):
            self.urls.extend(piece.strip().split()[0] for piece in attrs['srcset'].split(',') if piece.strip())
        if attrs.get('style'):
            self.inline.append(('css', attrs['style']))
        if tag in {'script', 'style'}:
            self.mode = 'js' if tag == 'script' else 'css'

    def handle_endtag(self, tag):
        if tag in {'script', 'style'}:
            self.mode = None

    def handle_data(self, data):
        if self.mode:
            self.inline.append((self.mode, data))


def code_references(text, kind):
    if kind == 'css':
        pattern = r'''(?:url\(\s*|@import\s+)["']?([^\s"'()]+)'''
    else:
        # Static ESM, literal dynamic imports/fetch, and new URL(..., import.meta.url).
        # Variable-built paths intentionally need the explicit files list.
        pattern = r'''(?:\b(?:import|export)\s+(?:[^;\n]*?\s+from\s+)?|\b(?:import|fetch)\s*\(\s*|\bnew\s+URL\s*\(\s*)["']([^"'\n]+)["']'''
    return re.findall(pattern, text)


def references(path, data):
    suffix = Path(path).suffix.lower()
    if suffix not in {'.html', '.htm', '.svg', '.css', '.js', '.mjs'}:
        return [], None
    text = data.decode('utf-8', errors='replace')
    if suffix in {'.html', '.htm', '.svg'}:
        parser = References()
        parser.feed(text)
        return parser.urls + [url for kind, code in parser.inline for url in code_references(code, kind)], parser.base
    return code_references(text, 'css' if suffix == '.css' else 'js'), None


def capture(root, entry, original, destination, max_bytes, include=None):
    """Return a manifest for this immutable snapshot, with explicit missing-resource notices."""
    if include is not None and (not isinstance(include, list) or any(not isinstance(p, str) for p in include)):
        raise ValueError('files must be a list of workspace file paths')
    if len(include or []) > MAX_FILES:
        raise ValueError(f'An artifact can include at most {MAX_FILES} additional files')
    entry = project_path(entry)
    pending = [(project_path(path), True) for path in include or []]
    pending.insert(0, (entry, True))
    seen, manifest, notices = set(), [], []
    total = 0

    def notice(value):
        if value not in notices and len(notices) < 20:
            notices.append(value)

    while pending:
        path, required = pending.pop(0)
        if path in seen:
            continue
        seen.add(path)
        if len(seen) > MAX_FILES + 1:
            raise ValueError(f'Artifact references more than {MAX_FILES} resources; publish a smaller static build')
        try:
            raw = original.read_bytes() if path == entry else files.read_bytes(root, path, max_bytes - total, internal=True)
        except (OSError, ValueError) as error:
            if required:
                raise ValueError(f'Cannot capture {path}: {error}') from error
            notice(f'Local resource unavailable: {path}. Add it to the static build and publish again.')
            continue
        total += len(raw)
        if total > max_bytes:
            raise ValueError('Artifact and its resources exceed the attachment size limit')
        if path != entry:
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            target.chmod(0o600)
            manifest.append({'path': path, 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        urls, base = references(path, raw)
        relative_to = posixpath.dirname(path)
        if base:
            parsed_base = urlsplit(base)
            if parsed_base.scheme or parsed_base.netloc:
                notice('External base URL is blocked in the isolated preview; use local relative resources.')
                continue
            relative_to = posixpath.normpath(posixpath.join(relative_to, unquote(parsed_base.path)))
            if not base.endswith('/'):
                relative_to = posixpath.dirname(relative_to)
        for value in urls:
            parsed = urlsplit(value)
            if parsed.scheme in {'data', 'blob'} or not parsed.path:
                continue
            if parsed.scheme or parsed.netloc:
                notice('External network resources are not captured and are blocked in preview; bundle them locally.')
                continue
            raw_path = unquote(parsed.path)
            joined = (posixpath.join(posixpath.dirname(entry), raw_path.lstrip('/')) if raw_path.startswith('/')
                      else posixpath.join(relative_to, raw_path))
            try:
                candidate = project_path(joined)
            except ValueError:
                notice('A resource outside the allowed project files was excluded from the snapshot.')
                continue
            pending.append((candidate, False))
    return {'entry': entry, 'files': manifest, 'bytes': sum(item['size'] for item in manifest), 'notices': notices}
