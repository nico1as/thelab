# Evidence-driven tools and local inference — 2026-09-28

## Check receipts and durable recovery — 2026-10-01

Commands can now declare `check` (the behavior/assertions being checked) and `check_paths`
(exact project-relative implementation and test files). These are optional: ordinary
commands and non-coding work need no artificial test. A real test records its command,
output, exit code, scope and SHA-256 file fingerprints before and after execution.
Scope is declared by the agent, not inferred test coverage. Neither a successful command
nor the declaration establishes the scientific validity of a claim.

Receipts distinguish passed, failed, changed during the check, untracked scope and stale
files. Report-time assessment rechecks selected files; opening a receipt later checks
again. Existing ordinary commands cannot acquire a passing-check label retroactively.
Initial sandbox SELinux relabelling changes ctime but not code and does not invalidate a
receipt. Source identity uses content, inode, size and mtime. Checks observe selected
files; undeclared dependencies and the broader environment are outside this guarantee.

Declared checks automatically attach to the agent's report, keeping the latest execution
of each command/cwd. Explicit evidence IDs can select different receipts. The UI links
receipts from results to command output, file paths and their fingerprints, and marks
report labels as historical. Historical job outcomes remain available after container
removal. Source hashes are retained, not separate full copies of every tested file.

Recovery uses the durable job journal, grouping by agent, exact command and cwd. Distinct
failed executions are counted once, including asynchronous jobs; intervening inspections
or compaction do not reset them, and polling does not increment the count. A successful
later execution clears the active failure group while keeping prior attempts accessible.
There is no retry ban, forced helper agent or semantic failure classifier. Agents receive
recent groups and precise job IDs for complete output retrieval. Cards show repeated
failures discreetly and link to the same evidence view. Queries use a partial job index.

Acceptance uses real Docker failures, source inspection, unchanged retries, correction,
positive/zero/negative assertions, changed-file invalidation, changes during execution,
fresh-container verification and evidence retrieval after container removal. Chrome
checks exercise retry badges, all attempt links, logs, receipt links, stale checks and
mobile layout: `artifacts/verification-ui/result.json`.

A bounded Gemini 3.7 Flash acceptance reproduced a failing unittest suite, fixed the
implementation, preserved the tests, reran them and reported both command IDs. Two actual
commands, 24.66 seconds, estimated $0.088108. Receipt:
`artifacts/recovery-live-1790857872/result.json`. This small task validates the loop and
protocol; it does not establish parity with another coding harness on complex projects.

Validation: 184 standard tests passed (10 opt-in cases skipped), plus all 7 existing real
sandbox tests and both new container recovery/receipt tests. Collaboration and verification
Chrome checks passed without JavaScript errors. Deployed as `2026-10-01-check-receipts`,
PID 790125, with all project pause/budget/usage and model settings unchanged. Backup:
`data/backups/pre-check-receipts-20261001-143955.sqlite`; deployment receipt:
`artifacts/check-receipts-deploy-20261001-143955/result.json`.

This update addresses failure modes observed in `ghash`. It does not claim a better challenge score or model parity from a small acceptance test.

## What changed

- Short commands wait up to one second and return their real output and exit status in the same tool round. Longer jobs remain supervised, interruptible and inspectable. Output pages include offsets; the full captured log remains on disk.
- Each new command has a configurable 32 MB output guard. The supervisor stops an excessive producer with an explicit reason, drains the PTY, and retains what it captured. A small overshoot from buffered output is possible. This stops the command, not its project or colleagues. It does not limit arbitrary files written by the program; the existing global project quota still applies.
- The sandbox image includes `pdftotext`. Already-created containers keep their original image; agents are told about `pip install pypdf` as an alternative. Root remains read-only; the shared persistent Python environment accepts pip installs.
- `append_file` handles appends explicitly. Edits distinguish empty search text, no match and multiple matches and suggest a concrete recovery.
- The last 40 successfully read source paths carry read receipts (revision, coverage, timestamp). These survive restart and compaction and are supplied to the summary and working context. They are evidence of a read, not a claim that the current file is unchanged. Older full tool records remain archived.
- Repeated identical tool failures include a recovery notice. The last failure survives compression until the same operation/resource succeeds. This is diagnostic feedback, not a retry ban or a forced role assignment.
- The system instructions emphasize small reproductions, bounded smoke tests, negative tests that check the intended failure, end-to-end validation, and preserving a known valid artifact before optimization. These instructions help the model; they cannot guarantee a correct evaluator or algorithm.
- A command may include its purpose, shown in Activity. Human decisions, free-form notes, direct and room conversations, shared workspaces and the existing agent delegation tools are retained.

## Model settings

Open **Project settings → Models & execution · all projects**. Inference settings are shared by the controller. Pause working agents before switching. Saving does not resume any project and does not assert that a server is reachable.

Settings saved in `data/inference.json` override `.env` for the application. ADC credentials are never stored in this file or sent to the local server. CLI diagnostic scripts use `.env` and their explicit arguments.

Active configuration validated on this machine: **Gemini 3.7 Flash, Vertex `eu`**. Gemini 3.8 Flash was denied by the organization's model policy. No bypass or silent fallback is used. Model changes archive the original signed history and prepare a text handoff before generation with the new model. Summary failures retain the original history and use the existing recovery state.

Gemini token estimates accrue at the prices configured when the usage is recorded. Changing prices/provider through the UI preserves the previous estimate. Local tokens are counted separately and add no cloud API charge. Electricity/hardware are not estimated. Previously unpriced API usage remains unknown rather than being retroactively declared free.

The configured 3.7 EU estimate is $0.825/M input and $4.125/M output, the published non-global standard rate through 2026-12-31. Update your contract rates when applicable. Source: [Google Cloud pricing](https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing).

## Qwen locally

The provider uses the chat-completions HTTP protocol with structured tool calls, suitable for llama.cpp. It does not use Codex, an OpenAI service, Gemini credentials or a cloud fallback. It translates the existing tool/history format and rejects empty, truncated or invalid responses before any tool executes. Local grounded cloud search is unavailable. Sandbox commands retain their normal network access; local inference alone does not make the whole project air-gapped.

1. Install a current `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md).
2. Obtain a trusted GGUF quantization of [Qwen3-Coder-30B-A3B-Instruct](https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct), such as Q4_K_M. Keep weights outside the agent workspace and its project quota. Verify the distributor and checksum. The official Qwen repository contains the original model; a quantized distributor is a separate choice.
3. Start the server using a real model file:

   ```bash
   bash scripts/serve_local.sh /absolute/path/Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf
   ```

   If needed, set `LAB_LLAMA_SERVER=/path/to/llama-server`. The launcher enables `--jinja` for tool calling, binds to loopback, uses a single slot and 32768 context tokens, and disables automatic context shifting. It defaults to CPU. With a working accelerator, set `LAB_LLAMA_GPU_LAYERS` to an appropriate offload count. See [llama.cpp function calling](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md).

4. Select **Local** in settings, URL `http://127.0.0.1:8080/v1`, model alias `qwen3-coder`. Initial defaults: 48000 working-context characters, 4096 output tokens, one concurrent inference request. The context threshold is a character heuristic, not an exact tokenizer limit; server token capacity must also fit the tool schemas, current state and response. An oversized request is reported, not silently cropped.
5. Check the actual server before a long run:

   ```bash
   uv run --frozen python scripts/check_provider_live.py --provider local --model qwen3-coder
   ```

The controller queues model requests to avoid overlapping inference memory demand. Agents may still execute independent sandbox commands concurrently. The local server is a separate long-lived process, not another container for every command.

The first implementation did not install weights or llama.cpp. A subsequent host-level check confirmed that the NVIDIA driver and RTX 5090 Laptop GPU work; the earlier failure came from the restricted execution environment, not a broken driver. See [local model installation and switching](local-models.md) for the follow-up deployment. Protocol tests alone are not a model-quality benchmark.

## Validation

- Real Gemini 3.7 EU: tool request, actual file read, answer using its result, and summary generation all passed. First two generations: 8442 input / 168 output tokens; summary: 1019 / 189. No generated command was executed by this small protocol diagnostic.
- Real container tests exercise inline command output, the runaway-log stop, successful work after that stop, persistent environments, process reaping, pause/resume and controller restart. After a final process-group correction, all seven real-container tests passed again, including a noisy orphan whose original parent had already exited.
- Deterministic tests cover local protocol conversion and invalid-response rejection, settings persistence, source receipts, repeated-failure feedback and cost continuity. These do not simulate model intelligence.
- **109 tests passed**, including the real-container suite. Lint, Python compilation and shell syntax checks passed.
- Real coding/delegation acceptance, project `03053cb776a146aa`: the director asked a blocking human question, delegated to Maya, wrote tests in parallel, exchanged messages and received an intervening human mention. Three real commands completed, including the test suite. Maya was closed and the director handed back a result. Estimated API cost: **$0.2222**. Source/result files remain in this validation project and `artifacts/live-result.json`.
- Real browser acceptance passed: no JavaScript errors, model settings saved through the UI, editable budgets, stop/resume, decision and memory editing, no mobile horizontal overflow, and deletion of the temporary test project. An obsolete memory selector in the browser test was corrected before that run.

## Still to measure

A fair capability comparison needs the same challenge stage, data, time/budget and evaluator. The earlier qualification-vs-final comparison was not controlled. Re-run a bounded benchmark with a validated evaluator before claiming the harness now reaches the same algorithmic quality. A model may still choose poor tests, misunderstand an objective or summarize incorrectly; receipts and logs make those failures easier to detect and recover from.
