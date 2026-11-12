# Local GPU models and the model picker

The reference machine used for the measurements below has an RTX 5090 Laptop GPU with 24 GB of VRAM. The bundled installer targets Linux x86-64 with NVIDIA CUDA; other platforms need a separately configured inference server. Its driver works outside the restricted tool sandbox. THE LAB runs local inference on the controller's GPU; agent shell commands remain in their project containers.

## Model choices

These candidates are available for this GPU, rather than claiming a universal best model:

| Preset | Quantized weights | Intended use |
|---|---|---|
| Qwen3.8 27B | Unsloth UD-Q4_K_M, 16.46 GB | Newer general reasoning/coding candidate; thinking can be enabled |
| Qwen3-Coder 30B-A3B | Unsloth Q4_K_M, 18.56 GB | Coding-focused mixture-of-experts model; only 3B active parameters |
| Gemma 4 31B | ggml-org Q4_0, 17.99 GB | Google dense instruction model; configurable thinking and native tools |

The Qwen models are published by Qwen, with GGUF quantizations by Unsloth. Gemma is published by Google, with the selected GGUF from ggml-org. Downloads are pinned to repository revisions and verified against SHA256 values from the file metadata. The installer also verifies the official llama.cpp CUDA release archives. Weights and engine are stored in `data/local-inference`, outside project storage quotas and sandbox mounts. No CUDA toolkit or driver reinstall is required.

Sources: [Qwen3.8 model card](https://huggingface.co/Qwen/Qwen3.8-27B), [Qwen3-Coder model card](https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct), [Qwen3.8 quantization](https://huggingface.co/unsloth/Qwen3.8-27B-GGUF), [Qwen3-Coder quantization](https://huggingface.co/unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF).

Qwen3-Coder-Next has 80B total parameters and is a different memory/CPU-offload tradeoff. It is not selected as the default for 24 GB VRAM. The quantized models above still need application-level evaluation; model-card scores do not predict THE LAB's challenge scores.

## Using the interface

Click the current model name below the message box. The compact picker offers **Model** and
**Thinking** without opening project budgets. **Use model** switches at the next safe boundary
after current model/tool actions finish; sandbox jobs continue. A pending switch can be cancelled.
Choose a model on an agent card to change that agent only. Children inherit their parent at creation. The global picker sets the default for new projects; existing teams keep their assignments. No change resumes a paused project.

Gemini 3.7 supports Auto/Low/Medium/High; Gemini 2.5 Pro maps these controls to automatic
or 1K/4K/8K thinking-token budgets. Qwen3.8 offers On/Off, while Qwen3-Coder Instruct is
non-thinking. See the [September 29 audit](ghash2-audit-2026-09-29/README.md) for validation.

Open **Advanced settings**, or **Project settings → Models & execution**, for custom configuration:

- Pick Gemini 3.7 Flash, Gemini 2.5 Pro, an installed Qwen or Gemma, or **Custom model / future release…**.
- Review model ID, Vertex region, prices and local limits. Presets do not guarantee provider permission. A newly released Gemini may still be blocked by the organization's policy.
- **Test connection** makes a tiny real request. It does not change the active selection, send project history or execute agent tools. Cloud checks may be billed; their usage is returned separately from project work.
- **Save model & execution settings** changes either the selected agent or the default for new projects, as indicated by the dialog title. Agent changes apply at a safe model/tool boundary. Existing messages, notes and work remain, with a text handoff when the inference model changes. Saving does not resume a paused project.
- Local presets automatically start the installed server on save and verify a real text response before saving the selection. If loading fails, the previous settings remain selected. One local model type can coexist with cloud models in each team. Requests across projects are serialized before switching the single local engine, so another project cannot unload a model during its request.
- **Release local GPU** stops THE LAB's managed inference server. It never kills an independently launched server. The server is also stopped cleanly with the controller; if local inference was selected, it is restarted when the controller starts again.

The managed server uses `127.0.0.1:18080`, separate from project servers commonly using port 8080. Set `LAB_LOCAL_SERVER_PORT` before starting the controller to change it; local presets follow that port. Custom external URLs remain unchanged. An occupied managed port produces an actionable error, and THE LAB never adopts or kills the occupying process.

The local server uses llama.cpp's [model router](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#using-multiple-models), with one model, one inference slot, automatic GPU layer fitting, a fixed 32768-token server window, and idle sleep after five minutes. If another application occupies VRAM, some layers can run in system RAM; this can be substantially slower and still requires enough RAM. THE LAB does not stop other GPU services. This keeps process ownership and model switching in the inference engine. The controller does not implement a second GPU scheduler.

THE LAB now counts the rendered local prompt with llama.cpp's tokenizer, including tools and project state. The token window is capped by the server's reported capacity and reserves room for generation. Older work is summarized only under pressure; the latest complete tool round stays intact. The UI exposes token settings and per-agent context occupancy under Memory. See [memory](memory.md) for fallback counting and source pagination.

This integration is text-and-tools only. The model may support vision, but no vision projector is installed here. Local inference sends no prompts to a cloud model and has no fallback. Agent commands can still access the network normally; local inference does not imply an air-gapped sandbox.

## Installation and verification

```bash
# From the root of your THELAB checkout:
uv run --frozen python scripts/install_local_models.py
# Controller starts the installed server through the UI.
uv run --frozen python scripts/check_provider_live.py --provider local --model qwen3-coder
uv run --frozen python scripts/check_provider_live.py --provider local --model qwen3.8-27b
```

Installing all three models downloads approximately 53 GB plus the CUDA runtime; use --model for a selective installation. Partial downloads are resumable. Installation is considered complete only after checksum verification. The GPU server log is `data/local-inference/server.log`. Installed revisions, hashes and engine release are recorded in `data/local-inference/installed.json`.

Validation results are appended after real GPU runs. Cloud presets are configuration choices; custom IDs need no source-code edit, and model access remains subject to the provider's rules.

## Results on this machine — 2026-09-28

Both files are installed and checksum-verified, served by official llama.cpp release **b11146**, CUDA 12.8 runtime, using the working NVIDIA 610.43.03 driver. Driver installation was not changed.

| Actual local run | Qwen3.8 27B Q4 | Qwen3-Coder 30B-A3B Q4_K_M |
|---|---:|---:|
| Observed GPU memory | 17397 MiB | 21117 MiB |
| Observed generation rate in small tests | ~32 tokens/s | ~130 tokens/s |
| File tool round trip and summary | passed | passed |
| Code + own pytest + independent assertions | passed, thinking on | passed, thinking off |
| Small coding phase | ~34 s | ~16 s including independent check |
| Cloud API cost for local checks | $0 | $0 |

These are smoke-test measurements, not equal-quality benchmark comparisons. Prompt processing, first model load and long-context behavior have different costs. Qwen3.8 is the newer broad-capability candidate; Qwen3-Coder is a useful faster option. Neither is claimed equivalent to a larger hosted model on difficult research tasks.

The first Qwen3-Coder coding run exposed a harness mismatch: `cwd="/project"`, the actual advertised sandbox mount, was rejected by the controller's host-path resolver. The model tried alternative commands and never executed its tests. The resolver now translates sandbox absolute paths to the project folder before the existing containment/symlink checks. A fresh real run then passed. This is a generic path-contract correction, not a Qwen-specific prompt exception. Traversal outside the workspace and access to internal directories remain rejected.

The independent Qwen3.8 checker initially used an invalid diagnostic job identifier. That checker was corrected; the model's preserved code passed independent assertions without another generation. Evidence remains under `artifacts/local-coding-qwen3.8-27b-1790604344/` and `artifacts/local-coding-qwen3-coder-1790604670/`.

The real browser test passed Gemini 2.5 Pro/3.7 Flash selection, custom model ID editing, actual 2.5 Pro connectivity without changing the selection, local preset switching and persistence of their thinking settings. The router's status confirmed that loading Qwen3-Coder unloaded Qwen3.8. Production retains its current Gemini model until the human explicitly switches.

Validation total: **107 unit/API tests passed**, plus **7 real-container tests passed**. A catalog test initially assumed no external inference server; it now checks both running-server and absent-server cases without taking ownership of an external process.

Production activation was deferred by automatic approval review while `ghash2` was active; explicit restart authorization was requested. The model files and tested implementation are already installed.

The managed-server lifecycle test also passed: THE LAB started its owned router, loaded Qwen3-Coder for a real request, then stopped the router and model cleanly. The diagnostic process was cleaned up without stopping production.

## Gemma 4 31B installation — 2026-10-22

Sources: [Google model card](https://huggingface.co/google/gemma-4-31B-it),
[pinned ggml-org weights](https://huggingface.co/ggml-org/gemma-4-31B-it-GGUF/tree/3d47a7e680fb9526dcac74335858f0f31acc9c27).

Install only Gemma with `.venv/bin/python scripts/install_local_models.py --model gemma4-31b`.
Selective installation preserves existing models and the inference engine. Restart the controller
when installation finishes to refresh the managed router's model list. Select **Gemma 4 31B · Q4_0**
below the composer, with **Thinking Off** or **On**. The preset uses the existing 32768-token
server window and reserves 4096 output tokens; the model's advertised maximum context is not
the GPU server's allocated capacity. Only text and tools are integrated; no vision projector
is downloaded. Other GPU inference services must leave enough VRAM for the selected model.

Installation result: the 17,992,313,088-byte file passed SHA256 verification
(`031dc1c5fa9c5a0abbf3c39c5173fb2af65f5ac2dc2a090268561d3c72dcd834`).
The restarted controller advertises the installed Gemma preset and its managed router registers
`gemma4-31b`. The 16 catalog, switching and local-adapter tests pass. Real Gemma inference and
coding acceptance have **not yet run**: a separate vLLM service for the `life` project occupies
about 18 GB VRAM. Its shutdown needs operator agreement; no external process was stopped.
The active THELAB selection remains Qwen3-Coder. After releasing VRAM, run the real checks:

```bash
.venv/bin/python scripts/check_provider_live.py --provider local --model gemma4-31b
.venv/bin/python scripts/check_local_coding.py --model gemma4-31b --seconds 600
```

These checks use real local inference and the second uses the actual Docker sandbox.
Do not interpret installation or catalog tests as proof of agentic performance.
