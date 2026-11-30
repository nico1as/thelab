"""Named presets and a single, controller-owned llama.cpp router.

Weights stay outside project sandboxes. The router keeps at most one model in VRAM.
Only verified installer artifacts are accepted by the managed router.
"""

import asyncio
import json
import os
import re
import signal
import socket
import subprocess
from pathlib import Path

import httpx

from .local_artifacts import catalog as local_catalog

DEFAULT_LOCAL_PORT = 18080
DEFAULT_LOCAL_URL = f"http://127.0.0.1:{DEFAULT_LOCAL_PORT}/v1"

PRESETS = [
    {
        "id": "gemini-api-flash", "label": "Gemini 3.8 Flash · API key",
        "thinking": ["auto", "low", "medium", "high"],
        "description": "Google AI Studio · standard token estimate excludes promotional discounts and search fees.",
        "settings": {"provider": "gemini_api", "model": "gemini-3.8-flash",
                     "input_usd_per_million": 1.5, "output_usd_per_million": 7.5},
        "pricing_source": "https://aistudio.google.com/docs/pricing#gemini-3.8-flash",
    },
    {
        "id": "openai-gpt-5.4-mini", "label": "GPT-5.4 Mini · OpenAI",
        "thinking": ["auto", "low", "medium", "high"],
        "description": "OpenAI Responses · text and controller tools. Native media/search not yet enabled in this adapter.",
        "settings": {"provider": "openai", "model": "gpt-5.4-mini",
                     "input_usd_per_million": .75, "output_usd_per_million": 4.5},
        "pricing_source": "https://developers.openai.com/api/docs/models/gpt-5.4-mini",
    },
    {
        "id": "claude-sonnet", "label": "Claude Sonnet 5.5 · Anthropic",
        "thinking": ["auto", "low", "medium", "high"],
        "description": "Claude Messages · text and controller tools. Native media/search not yet enabled in this adapter.",
        "settings": {"provider": "anthropic", "model": "claude-sonnet-5-5",
                     "input_usd_per_million": 2, "output_usd_per_million": 10},
        "pricing_source": "https://platform.claude.com/docs/en/models/overview",
    },
    {
        "id": "vertex-claude-sonnet-5-5", "label": "Claude Sonnet 5.5 · Vertex AI · 1M",
        "thinking": ["auto", "low", "medium", "high"],
        "description": "Google ADC · EU endpoint · 1M context. Text and THELAB tools; native media/search not enabled. Requires model access in your Google project. Prices estimate EU standard usage.",
        "settings": {"provider": "anthropic_vertex", "model": "claude-sonnet-5-5",
                     "google_location": "eu", "context_window_tokens": 1_000_000,
                     "model_output_tokens": 16384,
                     "input_usd_per_million": 2.2, "output_usd_per_million": 11},
        "pricing_source": "https://assets.claude.com/a04aca860a54b7323e33f449706e9b43680e1346.pdf",
    },
    {
        "id": "vertex-claude-opus-4-6", "label": "Claude Opus 4.6 · Vertex AI · 1M",
        "thinking": ["auto", "low", "medium", "high"],
        "description": "Google ADC · EU endpoint · 1M context. Text and THELAB tools; native media/search not enabled. Requires model access in your Google project. Prices estimate EU standard usage.",
        "settings": {"provider": "anthropic_vertex", "model": "claude-opus-4-6",
                     "google_location": "eu", "context_window_tokens": 1_000_000,
                     "model_output_tokens": 16384,
                     "input_usd_per_million": 5.5, "output_usd_per_million": 27.5},
        "pricing_source": "https://assets.claude.com/a04aca860a54b7323e33f449706e9b43680e1346.pdf",
    },
    {
        "id": "gemini-3.7-flash",
        "thinking": ["auto", "low", "medium", "high"],
        "label": "Gemini 3.7 Flash",
        "description": "Vertex AI · EU preset. Availability depends on your Google Cloud project.",
        "settings": {
            "provider": "gemini",
            "model": "gemini-3.7-flash",
            "google_location": "eu",
            "input_usd_per_million": 0.825,
            "output_usd_per_million": 4.125,
        },
    },
    {
        "id": "gemini-2.5-pro",
        "thinking": ["auto", "low", "medium", "high"],
        "label": "Gemini 2.5 Pro",
        "description": "Cloud · previous model, europe-west4",
        "settings": {
            "provider": "gemini",
            "model": "gemini-2.5-pro",
            "google_location": "europe-west4",
            "input_usd_per_million": 1.25,
            "output_usd_per_million": 10,
        },
    },

]

for item in local_catalog():
    PRESETS.append({
        'id': item['id'], 'label': item['label'], 'description': item['description'],
        'thinking': ['off'] if item['id'] == 'qwen3-coder' else ['off', 'on'],
        'settings': dict(provider='local', local_model=item['id'], local_base_url=DEFAULT_LOCAL_URL,
                         local_context_tokens=32768, local_output_tokens=8192 if item['id'] == 'qwen3.8-27b' else 4096,
                         local_thinking=item['id'] == 'qwen3.8-27b',
                         local_vision=False),
    })


class LocalServer:
    def __init__(self, data_dir, port=DEFAULT_LOCAL_PORT):
        self.root = Path(data_dir).resolve() / "local-inference"
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}/v1"
        self.process = None
        self.lock = asyncio.Lock()
        self.log_offset = 0

    def manifest(self):
        path = self.root / "installed.json"
        return json.loads(path.read_text()) if path.exists() else {"models": []}

    def installed(self):
        return {
            m["id"]: m
            for m in self.manifest()["models"]
            if Path(m["path"]).is_file() and Path(m["path"]).stat().st_size == m["size"]
        }

    def catalog(self):
        installed = self.installed()
        return [
            {**p, "settings": {**p["settings"], **({"local_base_url": self.base_url,
                "local_vision": self.has_vision(p["id"])}
                if p["settings"]["provider"] == "local" else {})},
             "installed": p["id"] in installed if p["settings"]["provider"] == "local" else None}
            for p in PRESETS
        ]

    def has_vision(self, ident):
        projector = self.installed().get(ident, {}).get('projector', {})
        path = Path(projector.get('path', '')).resolve()
        return (path.is_relative_to(self.root / 'models') and path.is_file()
                and path.stat().st_size == projector.get('size'))

    def command(self):
        manifest = self.manifest()
        binary = Path(manifest["engine"]["binary"]).resolve()
        if not binary.is_relative_to(self.root / "engine") or not binary.is_file():
            raise ValueError("Managed llama-server is missing; run scripts/install_local_models.py")
        lines = [
            "version = 1",
            "[*]",
            "ctx-size = 32768",
            "parallel = 1",
            "image-max-tokens = 4096",
            "n-gpu-layers = auto",
            "fit = on",
            "jinja = true",
            "flash-attn = on",
            "no-context-shift = true",
            "sleep-idle-seconds = 300",
            "load-on-startup = false",
        ]
        for alias, item in self.installed().items():
            path = Path(item["path"]).resolve()
            if (
                not re.fullmatch(r"[a-zA-Z0-9_.-]+", alias)
                or not path.is_relative_to(self.root / "models")
                or "\n" in str(path)
            ):
                raise ValueError("Invalid installed model path/alias")
            lines += [f"[{alias}]", f"model = {path}"]
            if alias == 'gemma4-31b':
                lines += ['cache-type-k = q8_0', 'cache-type-v = q8_0',
                          'batch-size = 256', 'ubatch-size = 128']
            if self.has_vision(alias):
                projector = Path(item['projector']['path']).resolve()
                if '\n' in str(projector):
                    raise ValueError('Invalid projector path')
                lines.append(f'mmproj = {projector}')
        preset = self.root / "models.ini"
        preset.write_text("\n".join(lines) + "\n")
        library_dirs = sorted({str(p.parent) for p in (self.root / "engine").rglob("*.so*")})
        env = {
            "PATH": os.defpath,
            "LANG": "C.UTF-8",
            "LD_LIBRARY_PATH": ":".join(library_dirs),
            "LLAMA_CACHE": str(self.root / "cache"),
        }
        return [
            str(binary),
            "--models-preset",
            str(preset),
            "--models-max",
            "1",
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
        ], env

    async def status(self):
        try:
            async with httpx.AsyncClient(timeout=2, trust_env=False) as c:
                response = await c.get(self.base_url.removesuffix('/v1') + '/models')
                response.raise_for_status()
                models = response.json().get("data", [])
            return {
                "running": True,
                "base_url": self.base_url,
                "owned": self.process is not None and self.process.poll() is None,
                "models": [{"id": m["id"], "status": m.get("status", {})} for m in models],
            }
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return {"running": False, "base_url": self.base_url, "models": []}

    def failure(self, reason):
        """Report the current launch's failure, not an older model's error."""
        path = self.root / 'server.log'
        tail = ''
        if path.exists():
            with path.open('rb') as log:
                log.seek(max(self.log_offset, path.stat().st_size - 12000))
                tail = log.read(12000).decode(errors='replace')
        if 'out of memory' in tail.lower():
            reason = ('The local model could not allocate enough memory. Free GPU/RAM resources '
                      'or select a smaller model. THE LAB has not stopped other GPU services.')
        elif "couldn't bind HTTP server socket" in tail:
            reason = f'Local inference port {self.port} is occupied. Set LAB_LOCAL_SERVER_PORT to a free port and restart the controller.'
        return ValueError(f'{reason} Log: {path}')

    async def ensure(self):
        async with self.lock:
            owned = self.process is not None and self.process.poll() is None
            if owned and (await self.status())["running"]:
                return
            if not owned:
                # Never adopt an unrelated service, even if it has a /models route.
                with socket.socket() as probe:
                    try:
                        probe.bind(('127.0.0.1', self.port))
                    except OSError as exc:
                        raise ValueError(
                            f'Local inference port {self.port} is unavailable: {exc}. '
                            'Set LAB_LOCAL_SERVER_PORT to a free port and restart the controller, '
                            'or configure an external server URL in Models & execution.'
                        ) from exc
            if not self.installed():
                raise ValueError(
                    "Local weights are not installed. Run scripts/install_local_models.py first."
                )
            command, env = self.command()
            if self.process is None or self.process.poll() is not None:
                with (self.root / "server.log").open("ab", buffering=0) as log:
                    self.log_offset = log.tell()
                    self.process = subprocess.Popen(
                        command,
                        cwd=self.root,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
            for _ in range(100):
                if self.process.poll() is not None:
                    raise self.failure(f"Local server exited ({self.process.returncode}).")
                if (await self.status())["running"]:
                    return
                await asyncio.sleep(0.1)
            raise ValueError(
                "Local server is still starting; inspect data/local-inference/server.log and retry."
            )

    async def close(self):
        async with self.lock:
            if self.process is not None:
                if self.process.poll() is None:
                    os.killpg(self.process.pid, signal.SIGTERM)
                    try:
                        await asyncio.wait_for(asyncio.to_thread(self.process.wait), 10)
                    except asyncio.TimeoutError:
                        os.killpg(self.process.pid, signal.SIGKILL)
                        await asyncio.to_thread(self.process.wait)
                self.process = None
