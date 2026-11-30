# Local model audit — 30 November 2026

## Installed machine and model

- Alienware: NVIDIA RTX 5090 **Laptop GPU**, 24,463 MiB VRAM; approximately 64 GB host RAM.
- Installed Gemma: `ggml-org/gemma-4-31B-it-GGUF`, `gemma-4-31B-it-Q4_0.gguf`, 17,992,313,088 bytes. Its SHA256 was recomputed and matches the published pinned artifact.
- Installed engine: llama.cpp `b11146`, CUDA 12.8 build. A newer engine was not required for the successful checks below.
- The original installation lacked a vision projector and the adapter accepted only text. The matching Q8 projector (809,541,728 bytes) was downloaded and hash-verified. The local adapter now sends supported image attachments.

## Recommendation

**Keep Gemma 4 31B Q4 on this machine as the quality-first local option**, with the tested cache configuration. The installed weights are valid; replacing them solely because “Q4” appears in the name is not justified.

**Gemma 4 26B-A4B Q4 is the next speed-oriented candidate**, with fewer active parameters and lower published scores on several demanding benchmarks. It is available in the download catalog but was not downloaded or benchmarked in this audit. **Qwen3.8 27B** is another plausible code/reasoning/vision candidate; published results use different harnesses and do not prove superiority in THELAB. Qwen3-Coder is useful for text/code but is not a VLM.

These are recommendations within the practical 24 GB envelope, not a claim to have benchmarked every available open model. Primary references: [Gemma model card and benchmarks](https://huggingface.co/google/gemma-4-31B-it), [Qwen3.8 model card](https://huggingface.co/Qwen/Qwen3.8-27B), [llama.cpp Gemma artifacts](https://huggingface.co/ggml-org/gemma-4-31B-it-GGUF).

## Real GPU checks

The test used synthetic input only, a dedicated localhost server, and shut down that server afterwards. No project data or paid cloud calls were involved.

| Check | Observation |
| --- | --- |
| 32K context + projector + default KV precision | GPU allocation failed when loading the projector |
| Same setup with Q8 K/V cache, flash attention, batch 256 / microbatch 128 | Successful load; 20,601 MiB GPU memory used |
| Cold server load | 7.52 s in this run; filesystem caching affects this figure |
| Synthetic image | Correctly identified a blue square left of a red circle; 0.70 s request |
| Tool call | Correct `record_answer` call with integer `42`; 0.55 s request |
| Python generation | 276 output tokens in 7.92 s; measured decode ≈35.3 tokens/s |
| Generated palindrome function | Passed exhaustive comparison on 21,845 strings over `a`, `b`, `#`, `é`; also passed 200,000 repeated characters |

Raw diagnostic artifacts are local under `artifacts/local-model-audit/` and are not committed. This is a short functional test, **not** a sustained throughput, long-context reasoning or autonomous agent benchmark. The output contained no reasoning stream; thinking was disabled for these checks. More complex prompts and longer thinking runs will take longer.

## Cross-platform design

The Linux managed path reuses llama.cpp. The optional LM Studio path delegates native runtime/model management to the host; THELAB retains its agent loop. This avoids attempting to start a Linux CUDA binary inside a macOS controller container and presenting it as a native Mac installation.

The Linux model/image path and browser workflow are testable here. No macOS or Windows machine is available in this environment, so those native runtime paths still require an actual host acceptance test. LM Studio protocol support follows its [documented download](https://lmstudio.ai/docs/developer/rest/download), [status](https://lmstudio.ai/docs/developer/rest/download-status), [load](https://lmstudio.ai/docs/developer/rest/load) and [model listing](https://lmstudio.ai/docs/developer/rest/list) endpoints.
