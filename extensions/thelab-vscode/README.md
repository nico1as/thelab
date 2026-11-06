# THELAB for VS Code — local prototype

Use the existing THELAB room with VS Code's native editor, Explorer and terminal.
The controller keeps running independently; closing the room does not stop agents.

## Try it

1. Start your existing THELAB controller on `http://127.0.0.1:8001`.
2. Install `thelab-0.1.0.vsix` using **Extensions: Install from VSIX…**.
3. Run **THELAB: Open Room** from the command palette and select a project.
4. Click **Files** (or run **THELAB: Open Project Folder**) to open the project in a
   new VS Code window. The room reopens there automatically.
5. Click **Local terminal**. It opens your shell in the actual project directory.
   Type your own run/install/test commands; the extension never injects agent code.

File links in the room open native editors. Save edits to make them visible in the
shared workspace. The **Team** button opens existing team controls and private chats.
**Activity** still shows sandbox command logs; it is distinct from your local terminal.

The local environment and sandbox dependencies are separate. Install host dependencies
in a host virtual environment. Manual terminal output is not automatically sent to agents;
paste relevant results into the room. Local file access is required: this initial version
is for desktop VS Code on the controller machine. Remote SSH/Codespaces are not validated.

Controller URL: `thelab.controllerUrl` in user settings (loopback HTTP only).
The extension does not store Google credentials or make model calls itself.

## Build

```sh
npm ci --ignore-scripts
npm test
npm run package
```

The build copies the existing web assets from `../../src/the_lab/static`. There is
one room implementation. `host.js` supplies the optional API/event/native-command
bridge; the browser keeps normal HTTP/SSE. The webview cannot connect to arbitrary
servers, and native file opens reject paths outside the selected project, including
symlink escapes. Panel disposal aborts its event stream and outstanding API requests.
No controller CORS or iframe protections are relaxed.

See the [VS Code webview API](https://code.visualstudio.com/api/extension-guides/webview)
and [VSIX packaging documentation](https://code.visualstudio.com/api/working-with-extensions/publishing-extension).

## Validation

`python scripts/check_vscode.py` (from the repository virtual environment) runs the
installed VS Code executable in an isolated profile against a temporary real
controller. It checks chat delivery, live events, native Explorer, saved file edits,
file links and a real host-terminal command. Projects stay paused; no model call
is required. The ordinary browser room is checked separately with
`scripts/check_chatroom_browser.py`.
