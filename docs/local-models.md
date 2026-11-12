# Local models

For the Docker Compose installation on Windows/macOS, use an external compatible server on the host with `LAB_LOCAL_BASE_URL=http://host.docker.internal:18080/v1` and the actual model alias. The server must accept Docker connections. GPU passthrough is not enabled by the base Compose file; the managed CUDA downloader below is the native Linux path, not a macOS/Windows installer.

Local inference is optional. Gemini-only installations do not require model downloads or a GPU. The bundled installer targets Linux x86-64 with an NVIDIA driver and CUDA-compatible hardware; it does not install a driver. Other platforms need a separately configured server compatible with the local adapter.

## Install one preset

From the repository root after setup:

```bash
.venv/bin/python scripts/install_local_models.py --model qwen3-coder
```

The installer currently defines these artifacts:

| Installer ID | Model / quantization | Approximate weights |
| --- | --- | --- |
| `qwen3-coder` | Qwen3-Coder 30B-A3B Instruct, Q4_K_M | 18.6 GB |
| `qwen3.8-27b` | Qwen3.8 27B, UD-Q4_K_M | 16.5 GB |
| `gemma4-31b` | Gemma 4 31B, Q4_0 | 18.0 GB |

These describe the artifacts pinned in `scripts/install_local_models.py`, not a recommendation or guarantee that a model will fit your GPU. KV cache, context length, offloaded layers and other processes also consume RAM/VRAM. Running without `--model` downloads all presets, approximately 53 GB of weights plus the engine.

Downloads are resumable and verified against recorded hashes. Files live in `data/local-inference/`; installed metadata is in `installed.json`. This directory is outside individual project quotas. Installation does not prove coding performance or inference throughput.

For local-only startup, configure `.env`:

```dotenv
LAB_PROVIDER=local
LAB_LOCAL_MODEL=qwen3-coder
```

After installing a new preset, restart the controller at a safe point to refresh its managed model list. No Google credentials are needed for local-only inference.

## Select and run

Use the model picker for defaults or an agent card for that agent's assignment. Changes wait for the current model/tool boundary. Children inherit the parent's model. One local model type can coexist with multiple Gemini models within a team; requests to the managed engine are serialized. Switching a model does not resume paused work.

The managed llama.cpp router listens on `127.0.0.1:18080` by default. `LAB_LOCAL_SERVER_PORT` changes this port. The controller owns the processes it starts and stops them on shutdown; **Release local GPU** releases its managed server without killing independent GPU services. No automatic cloud fallback occurs.

The local integration supports text and tool calls. Native image/audio/video analysis is not integrated even when the underlying model family has multimodal variants. Network tools still work in project containers: local inference does not imply an air-gapped workspace.

## External local server

For a compatible llama.cpp server you run yourself, set its API URL and model alias:

```dotenv
LAB_PROVIDER=local
LAB_LOCAL_BASE_URL=http://127.0.0.1:18080/v1
LAB_LOCAL_MODEL=your-served-model-alias
```

Use native tools / the appropriate chat template (`--jinja` for llama.cpp), and set context/output limits to the server's actual capacity. THELAB does not own or stop an externally managed server. `scripts/serve_local.sh` is a manual launcher for an already downloaded GGUF; review its port and context environment variables before use.

## Diagnostics

Run `.venv/bin/python scripts/doctor.py` to check installed metadata or external-server connectivity without generation. Use **Test connection** in the UI for an actual inference check. Inspect `data/local-inference/server.log`, `nvidia-smi`, RAM and context occupancy when loading fails or generation slows.

For explicit developer acceptance checks, see [tests/acceptance](../tests/acceptance/README.md). These run actual inference and are not part of normal installation.
