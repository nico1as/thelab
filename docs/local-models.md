# Local models

THELAB can use text, tool calls and **images** with a compatible local model. The chat, agents, memory and tools remain in THELAB; the local engine only runs inference. There is no automatic cloud fallback.

Open **Models & connections → Local → Browse & install local models**, or use the same button in an agent's model picker. Selecting a missing local preset also opens the library.

## Native Linux with NVIDIA

On a native Linux x64 controller with an NVIDIA driver, choose **THELAB · native Linux / NVIDIA**:

1. Choose a model and click **Download**. The download includes its image projector when available.
2. Follow download and verification progress. **Pause download** preserves partial files; **Resume / retry** continues. Closing the dialog does not stop the download.
3. Pause working agents, then click **Load & select**. THELAB starts its managed llama.cpp engine and checks a real response.
4. Apply the model to the selected agent, or save the connection as the default for new projects. Existing agents retain their own model.

The installer verifies pinned SHA256 hashes before publishing the installation manifest. It reuses existing weights instead of downloading them again. The CUDA engine is installed under THELAB's data directory; no drivers or system packages are changed. Runtime and weights are outside project disk budgets. The library shows their location and free disk space.

| Preset | Weight + image projector download | Suggested use |
| --- | --- | --- |
| Gemma 4 31B Q4 | 18.8 GB | Quality priority on a 24 GB GPU |
| Gemma 4 26B-A4B Q4 | 15.4 GB | Faster MoE alternative with more memory headroom |
| Gemma 4 E4B Q4 | 5.2 GB | Smaller machines; lower capability |
| Qwen3.8 27B UD-Q4_K_M | 17.4 GB | Alternative for coding, reasoning and images |
| Qwen3-Coder 30B-A3B Q4_K_M | 18.6 GB | Coding MoE; **text only** |

These are download sizes, **not total RAM/VRAM requirements**. Cache, context, vision processing, temporary buffers and other applications also consume memory. Capability is not a guarantee that every model will fit every host.

The managed engine loads at most one model at a time, uses a 32K context and serializes inference. Gemma 31B uses a Q8 KV cache: the original full-precision cache plus its projector exceeded a 24 GB GPU in our local test. Flash attention is enabled; Gemma 31B uses bounded batch sizes. The model's advertised 256K maximum is not the practical default on this hardware.

The CLI uses the same installer. A model must be selected explicitly; there is no accidental download of the entire catalog:

```bash
.venv/bin/python scripts/install_local_models.py --model gemma4-31b
```

Artifacts are pinned in `src/the_lab/local_artifacts.py`. The installed manifest lives at `data/local-inference/installed.json`. Downloads honor the controller's HTTP proxy and CA configuration (`HTTPS_PROXY`, `SSL_CERT_FILE`, etc.); TLS verification is not disabled.

## macOS / Windows / Docker: LM Studio on the host

A Docker controller cannot install a native macOS/Windows GPU engine on its host. Install [LM Studio](https://lmstudio.ai/download) **once on that machine**. THELAB can then manage model downloads and loading through [its v1 REST API](https://lmstudio.ai/docs/developer/rest), available in LM Studio 0.4+.

1. Start LM Studio's local server. For Docker access, configure its server to accept connections from the controller. Follow the engine's authentication/network settings; use an API token when required.
2. In THELAB's local model library, select **LM Studio · host machine**.
3. Enter the URL: typically `http://host.docker.internal:1234/v1` for Docker Desktop, or `http://127.0.0.1:1234/v1` for a native controller. Add the LM Studio token if required and click **Connect**.
4. Click **Download** on a catalog model. LM Studio downloads and stores it **on the host**, not inside the THELAB container. Progress is visible in THELAB. To pause/cancel an LM Studio download, use LM Studio; its public API does not expose that operation.
5. Refresh the installed model list, choose a context size appropriate to the host, then **Load & select** and apply/save the selection.

Models already installed in LM Studio are listed too, including their quantization and reported vision capability. The actual loaded instance ID is used for inference. LM Studio manages its own model versions, quantization selection and downloads; THELAB's pinned artifact hashes apply to the managed Linux installer only. Use the host engine to resolve insufficient memory or unload models used by another application; THELAB does not kill unrelated GPU processes.

Tokens are stored only on the controller in `data/credentials/local-api-keys.json`, scoped to the exact endpoint. They are not returned to the browser or included in agent settings/workspaces. Do not change endpoint credentials while agents are working.

LM Studio currently requires Apple Silicon and macOS 14+ on Mac; it does not support Intel Macs. Its GGUF/MLX runtimes and memory limits differ across platforms. A 16 GB Mac should start with E4B rather than 31B. See [system requirements](https://lmstudio.ai/docs/app/system-requirements).

This path is optional. An OpenAI-compatible local engine can still be configured directly in **Models & connections**. Management/download actions specifically require LM Studio's API, not merely `/v1/chat/completions`. Ollama and Docker Model Runner are not managed download backends in this version.

## Images and context

Enable image input only for a model whose engine has a vision encoder/projector. The library enables it when the managed projector is installed or LM Studio reports vision support. PNG, JPEG and WebP attachments up to 10 MB are hydrated from immutable controller storage only at request time, with their SHA256 checked. Unsupported media remain available as files, with an explicit limitation; audio/video/PDF are not silently treated as analyzed.

Base64 image data are never persisted in conversation history or counted as text tokens. Text uses the engine's tokenizer when available, otherwise an explicit estimate (UTF-8 bytes / 2 plus a margin). This fallback is not a guaranteed upper bound, especially for unusual token-dense content. Images add a conservative allowance of 8,192 tokens each, **not an exact multimodal token count**. The managed server caps image tokens at 4,096; external engines may have different processing limits. Use small images/excerpts and match context settings to the host. Context pressure still preserves original history.

## Verification and troubleshooting

- **Test connection** runs actual inference. A file marked downloaded is not proof that it fits in memory or generates good code.
- Managed engine log: `data/local-inference/server.log`.
- Download state: `data/local-inference/download.json`; partial files survive controller restarts.
- **Release local GPU** stops only THELAB's managed engine. External engines are owned by their host application.
- Model loading waits for idle agents. Downloading can run while agents work. Switching does not resume paused agents automatically.
- Offline inference works after installation. Agent network tools still work unless separately restricted; “local model” does not mean an air-gapped workspace.

See [the Alienware audit](local-model-audit-2026-11-30.md) for the measured Gemma configuration and the limits of these measurements. The opt-in `tests/acceptance/check_local_library.py` exercises a real browser, controller, installed GPU model and image attachment; it never uses production project histories.
