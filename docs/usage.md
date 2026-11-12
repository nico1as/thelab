# Using THELAB

Start with the [installation guide](installation.md). The interface is in English; conversations can use your preferred language.

## Start a project

Create a project and describe the outcome you want. The director can work directly or delegate to subagents. Projects do not require an experiment schema: they can hold code, research, datasets, analysis or a combination.

The shared chat is the main interface. You can contribute while commands run, ask for an explanation or change direction. Agent progress and summaries are separate from conversations; expand progress details to inspect earlier updates. These are public explanations, not private model reasoning.

## Talk to the team

| Action | Delivery |
| --- | --- |
| Post without a mention | The director receives your request |
| Use `@Name` | The named agent receives it |
| Use `@all` | All open agents receive it |
| Click an agent | Open a direct conversation with that agent |
| Reply to a message | Continue the associated discussion |

Private conversation messages are restricted to their participants and the human operator. Agent notebooks and project files are shared. A file attached to a private conversation is still a project-wide asset; its accompanying message remains private.

Agents can ask each other questions, report findings and wait for replies. They can also ask you for clarification. A blocking question pauses the asking agent until you answer; other agents can continue. Speaking in the room does not make every agent responsible for implementing your request.

## Control execution

**Stop** immediately pauses the project from the room, or the selected agent and its descendants from a direct conversation. **Resume** explicitly restarts paused work, subject to outstanding questions and limits. Typing “stop” is a conversational instruction for the model to interpret, not the immediate stop control.

Use **Activity** to inspect actual commands, output, exit codes and running processes. Closing the browser tab does not stop the team. The controller and containers have separate lifetimes; see [Operations](operations.md) before shutting down or moving an installation.

Project settings expose cost, storage, agent and command limits. Reaching a limit produces an actionable question instead of silently granting more resources. The default project has a USD 30 estimated budget, unlimited total tokens and 5 GB of storage. Configure valid prices before relying on financial estimates; disk enforcement is periodic, not a hard filesystem quota.

## Choose models

Select the model and thinking level on an agent card. Only the human changes model assignments; a new child inherits its parent's settings. Changes take effect at a safe boundary, preserving the agent's work. Global defaults apply to new projects, not to existing agents.

Gemini, OpenAI and Claude agents can work alongside one local model type within a team. Connect providers in **Models & connections** in the left sidebar, then choose a model on each agent card. OpenAI and Claude currently use text/tools; native media support remains with Gemini. Local inference is serialized through the managed engine. There is no automatic switch to a cloud provider if a local request fails. See [Local models](local-models.md).

## Inspect and publish files

The explorer shows the actual workspace mounted in the project's container. Open files in editor tabs, switch between source and Markdown preview, and save changes. If a file changed after you opened it, the editor preserves your draft instead of silently overwriting the newer version.

Attachments support documents, images, code, audio and video. The default limit is 100 MiB per file, configurable through `LAB_ATTACHMENT_MAX_BYTES`. Whether an agent can analyze a media file depends on its model adapter; the local integration currently accepts text and tools only.

Agents publish deliverables directly under chat messages: images, audio/video players, highlighted code and self-contained HTML/SVG. Published files are immutable snapshots. Interactive HTML runs in an isolated frame with local bundled resources; an application that requires a backend must be launched separately.

To test generated code on your own machine, ask the director for a setup-and-launch script and run it in your terminal. The web app does not provide a host terminal.

## Understand the history

**Decision graph** and **Timeline** connect recorded requests, messages, delegations, commands and results. These links describe recorded provenance; they do not prove why a model made a decision. This is an inspection tool, not a time-travel debugger or a mechanism to rerun old commands.

**Memory** searches notes and archived exchanges. An agent's **Notes** view exposes its perspective and working notebook. See [Memory](memory.md) for how these records relate to the model's active context.
