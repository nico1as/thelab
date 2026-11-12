"""Isolated loopback browser origin for generated artifacts and legacy services."""

import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

_SERVERS = {}
_LOCK = threading.RLock()


class PreviewServer:
    """Route distinct loopback origins through one published Docker port."""

    def __init__(self, bind_host, port):
        self.sources = {}
        self.lock = threading.RLock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def handle_request(self):
                expected = self.headers.get("Host", "")
                with owner.lock:
                    source = owner.sources.get(expected)
                if source is None:
                    self.send_error(403, "This preview only accepts its loopback host")
                    return
                if self.command == "OPTIONS":
                    self.send_response(204)
                    self.send_header("Access-Control-Allow-Origin", "null")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.headers.get("Upgrade"):
                    self.send_error(501, "WebSocket previews are not supported yet; use a regular HTTP app")
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 8_000_000:
                    self.send_error(413)
                    return
                if not self.path.startswith("/") or self.path.startswith("//"):
                    self.send_error(400)
                    return
                try:
                    headers = {k: v for k, v in self.headers.items() if k.lower() in {
                        "accept", "accept-language", "content-type", "range", "if-none-match",
                    }}
                    status, response_headers, body = source(
                        self.command, self.path, headers, self.rfile.read(length))
                except Exception as exc:
                    status, response_headers, body = 502, [], str(exc).encode()
                self.send_response(status)
                for key, value in response_headers:
                    if key.lower() in {"content-type", "etag", "last-modified", "content-range", "accept-ranges"}:
                        self.send_header(key, value)
                    elif key.lower() == "location":
                        # Redirects must stay within this preview origin.
                        parsed = urlsplit(value)
                        if not parsed.netloc and value.startswith("/") and not value.startswith("//"):
                            self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", (
                    f"sandbox allow-scripts allow-forms; default-src http://{expected} data: blob:; "
                    f"script-src http://{expected} 'unsafe-inline' 'unsafe-eval'; "
                    f"style-src http://{expected} 'unsafe-inline'; "
                    f"connect-src http://{expected}; form-action http://{expected}; "
                    "object-src 'none'; frame-src 'none'; base-uri 'self'"
                ))
                # Requests from a sandboxed document have an opaque origin. This gives
                # it access only to its own preview API, never the controller API.
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_request

        self.server = ThreadingHTTPServer((bind_host, port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.1), daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class Preview:
    """Each preview has a distinct origin, including when Docker publishes one port.

    Browsers resolve *.localhost to loopback. A random hostname selects the source;
    path routing, root-relative assets and the CSP stay confined to that origin.
    """

    def __init__(self, source, *, bind_host="127.0.0.1", port=0):
        self.closed = False
        self.key = (bind_host, port) if port else None
        with _LOCK:
            self.hub = _SERVERS.get(self.key) if self.key else None
            if self.hub is None:
                self.hub = PreviewServer(bind_host, port)
                if self.key:
                    _SERVERS[self.key] = self.hub
            hostname = uuid.uuid4().hex + ".localhost" if port else "127.0.0.1"
            self.host = f"{hostname}:{self.hub.server.server_port}"
            with self.hub.lock:
                self.hub.sources[self.host] = source
            self.url = f"http://{self.host}/"

    def close(self):
        with _LOCK:
            if self.closed:
                return
            self.closed = True
            with self.hub.lock:
                self.hub.sources.pop(self.host, None)
                empty = not self.hub.sources
            if empty:
                if self.key:
                    _SERVERS.pop(self.key, None)
                self.hub.close()
