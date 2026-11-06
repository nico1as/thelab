'use strict';
// A project workbench beside the conversation. Commands always name their environment.
const labWorkbench = {
    mode: null, pid: null, data: null, selected: null, terminal: null, offset: 0,
    socket: null, socketEnded: false, pollBusy: false, loadBusy: false, terminalEpoch: 0, requestDraft: null,
    async show(mode = 'terminal', load = true) {
        if (!state.pid) return toast('Select a project first.');
        this.mode = mode; this.pid = state.pid;
        $('.workspace').classList.add('workbench-open');
        $('#lab-workbench').classList.remove('hidden');
        $('#workbench-divider').classList.remove('hidden');
        for (const panel of ['editor','terminal','preview','assets','history']) {
            const selector = panel === 'editor' ? '#file-workbench' : '#workbench-' + panel;
            $(selector).classList.toggle('hidden', panel !== mode);
        }
        for (const button of document.querySelectorAll('.workbench-header [data-workbench]')) button.setAttribute('aria-pressed', String(button.dataset.workbench === mode));
        fileWorkbench.visible = mode === 'editor';
        if (mode === 'editor') {
            if (fileWorkbench.active) { fileWorkbench.init(); fileWorkbench.view(); }
            else {
                $('#file-binary').innerHTML = '<p>Select a file in the explorer to open it here.</p>';
                $('#file-binary').classList.remove('hidden');
                $('#file-code-area').classList.add('hidden');
                $('#file-preview').classList.add('hidden');
                $('#file-save').disabled = true;
            }
        }
        if (!load) return;
        if (mode === 'terminal') { await this.load(); this.renderTerminal(); }
        else if (mode === 'preview') { await this.load(); this.renderPreview(); }
        else if (mode === 'assets') await projectAssets.show();
        else if (mode === 'history') await projectHistory.show();
        this.fit();
    },
    hide() {
        this.mode = null;
        fileWorkbench.visible = false;
        $('.workspace').classList.remove('workbench-open', 'editing-file');
        $('#lab-workbench').classList.add('hidden');
        $('#workbench-divider').classList.add('hidden');
        $('#file-workbench').classList.add('hidden');
    },
    changeProject() {
        this.hide(); this.pid = state.pid; this.data = null; this.selected = null;
        this.disposeTerminal();
        fileWorkbench.current = null; state.editor = null;
        fileWorkbench.editor?.setSession(fileWorkbench.emptySession);
        fileWorkbench.tabs();
        $('#file-path').textContent = ''; $('#file-details').innerHTML = '';
        $('#workbench-terminal').innerHTML = '';
        $('#workbench-preview').innerHTML = '';
        $('#host-approvals').innerHTML = '';
        projectAssets.renderDrafts();
    },
    async load() {
        const pid = state.pid;
        if (!pid) return;
        const data = await api(`/projects/${pid}/workbench`);
        if (pid !== state.pid) return;
        this.pid = pid; this.data = data;
        this.renderApprovals();
        return data;
    },
    schedule() {
        if (this.refreshTimer) return;
        this.refreshTimer = setTimeout(async () => {
            this.refreshTimer = null;
            if (!state.pid) return;
            if (this.loadBusy) { this.schedule(); return; }
            this.loadBusy = true;
            try { await this.load(); if (this.mode === 'terminal') this.renderTerminal(); }
            catch (error) { if (this.mode === 'terminal' && $('#run-status')) $('#run-status').textContent = error.message; }
            finally { this.loadBusy = false; }
        }, 250);
    },
    runLabel(run) { return run.label || run.command || 'Terminal'; },
    runOptions() {
        return (this.data?.runs || []).map(run => `<option value="${esc(run.id)}" ${run.id === this.selected ? 'selected' : ''}>${esc(run.target === 'host' ? 'My machine' : 'Container')} · ${esc(this.runLabel(run))} · ${esc(run.status)}</option>`).join('');
    },
    renderTerminal() {
        const element = $('#workbench-terminal');
        const same = element.dataset.pid === state.pid && element.querySelector('#run-form');
        if (!same) {
            this.disposeTerminal();
            element.dataset.pid = state.pid;
            element.innerHTML = `<div class="workbench-page-header"><h2>Run &amp; test</h2><button class="quiet" data-new-shell>＋ Terminal</button></div>
                <p class="muted">Container commands reuse the agents’ environment. My machine uses your host environment.</p>
                <details class="run-composer" open><summary>Command &amp; environment</summary><form id="run-form">
                <div class="run-field-row"><label>Environment<select name="target"><option value="container">Project container</option><option value="host">My machine</option></select></label><label>Action<select name="kind"><option value="run">Run</option><option value="test">Test</option><option value="service">Web service</option><option value="terminal">Interactive shell</option></select></label></div>
                <label>Command<textarea name="command" rows="2" placeholder="python main.py" required spellcheck="false"></textarea></label>
                <div class="run-field-row"><label>Working directory<input name="cwd" value="." autocomplete="off" spellcheck="false"></label><label id="run-port-label" class="hidden">Web port<input name="port" type="number" min="1" max="65535" placeholder="8000"></label></div>
                <p id="run-environment-notice" class="environment-notice">Project container · the same files and dependencies as your agents.</p>
                <div class="run-buttons"><button class="primary" type="submit">Run command</button><button class="quiet" type="button" data-save-entry>Save as entrypoint</button></div><p id="run-error" class="notice" role="status"></p>
                </form></details><div id="run-entrypoints" class="run-entrypoints"></div>
                <div class="terminal-heading"><label class="sr-only" for="run-selector">Command sessions</label><select id="run-selector"><option value="">Select a session…</option>${this.runOptions()}</select><button class="quiet" data-run-action="restart">Restart</button><button class="quiet" data-run-action="stop">Stop</button></div>
                <div id="run-metadata" class="run-metadata"></div><div id="live-terminal" class="live-terminal" aria-label="Interactive terminal"></div>
                <form id="run-input-form" class="terminal-input"><input id="run-input" autocomplete="off" spellcheck="false" aria-label="Terminal input" placeholder="Type input and press Enter"><button>Send</button><button type="button" data-run-input="interrupt">Ctrl+C</button><button type="button" data-run-input="eof">Ctrl+D</button></form>
                <div class="terminal-footer"><span id="run-status" role="status">No session selected</span><button class="quiet" data-share-run>Share result in chat</button><button class="quiet" data-workbench="preview">Open preview ↗</button></div>`;
            $('#run-form').onsubmit = event => { event.preventDefault(); this.start().catch(error => { $('#run-error').textContent = error.message; }); };
            $('#run-form').onchange = () => this.updateEnvironment();
            $('#run-selector').onchange = event => this.selectRun(event.target.value);
            $('#run-input-form').onsubmit = event => {
                event.preventDefault(); const input = $('#run-input'), value = input.value;
                this.input(value + '\n').then(() => { if (input.value === value) input.value = ''; }).catch(error => toast(error.message));
            };
            element.querySelector('[data-new-shell]').onclick = () => {
                const form = $('#run-form'); form.elements.kind.value = 'terminal'; form.elements.command.value = 'bash';
                form.closest('details').open = true; this.updateEnvironment(); form.elements.command.focus();
            };
            element.querySelector('[data-save-entry]').onclick = () => this.saveEntry().catch(error => toast(error.message));
            element.querySelector('[data-share-run]').onclick = () => this.shareRun();
            this.updateEnvironment();
        } else {
            const select = $('#run-selector');
            const html = '<option value="">Select a session…</option>' + this.runOptions();
            if (select.innerHTML !== html) { select.innerHTML = html; select.value = this.selected || ''; }
        }
        this.renderEntries();
        if (!this.selected && this.data?.runs?.length) this.selectRun(this.data.runs[0].id);
        else if (this.selected) this.renderRunMetadata();
    },
    formData() {
        const form = $('#run-form'), data = Object.fromEntries(new FormData(form));
        data.cwd = data.cwd || '.';
        if (data.kind === 'service' && data.port) data.port = Number(data.port); else delete data.port;
        return data;
    },
    updateEnvironment() {
        const form = $('#run-form');
        const host = form.elements.target.value === 'host';
        $('#run-environment-notice').textContent = host ? 'My machine · runs with your local account. Container dependencies are not inherited.' : 'Project container · the same files and dependencies as your agents.';
        $('#run-environment-notice').classList.toggle('host-environment', host);
        $('#run-port-label').classList.toggle('hidden', form.elements.kind.value !== 'service');
    },
    async start() {
        const data = this.formData(), pid = state.pid;
        if (!data.command.trim()) return;
        const signature = JSON.stringify({pid, ...data});
        if (this.requestDraft?.signature !== signature) this.requestDraft = {signature, id: crypto.randomUUID()};
        data.request_id = this.requestDraft.id;
        const button = $('#run-form button[type="submit"]'); button.disabled = true; $('#run-error').textContent = 'Starting…';
        try {
            const run = await api(`/projects/${pid}/runs`, 'POST', data);
            if (pid !== state.pid) return;
            this.requestDraft = null;
            await this.load(); this.renderTerminal(); this.selectRun(run.id);
            $('#run-error').textContent = '';
        } finally { button.disabled = false; }
    },
    renderEntries() {
        const element = $('#run-entrypoints');
        if (!element) return;
        const entries = this.data?.entrypoints || [];
        const html = entries.map(entry => `<div class="entrypoint"><button class="quiet" data-entry-load="${esc(entry.id)}" title="${esc(entry.command)}"><strong>${esc(entry.label)}</strong><small>${esc(entry.target === 'host' ? 'My machine' : 'Container')} · ${esc(entry.kind || 'run')}</small></button><button class="quiet" data-entry-delete="${esc(entry.id)}" aria-label="Delete entrypoint ${esc(entry.label)}">×</button></div>`).join('');
        if (element.innerHTML !== html) element.innerHTML = html;
    },
    async saveEntry() {
        const data = this.formData();
        if (!data.command.trim()) return toast('Enter a command first.');
        const label = prompt('Name this entrypoint', data.kind === 'test' ? 'Run tests' : 'Run project');
        if (!label?.trim()) return;
        await api(`/projects/${state.pid}/entrypoints`, 'POST', {...data, label:label.trim()});
        await this.load(); this.renderEntries();
    },
    loadEntry(id) {
        const entry = this.data?.entrypoints.find(item => item.id === id), form = $('#run-form');
        if (!entry || !form) return;
        for (const key of ['command','cwd','target','kind','port']) if (form.elements[key]) form.elements[key].value = entry[key] ?? (key === 'cwd' ? '.' : '');
        form.closest('details').open = true; this.updateEnvironment(); form.elements.command.focus();
    },
    disposeTerminal() {
        ++this.terminalEpoch;
        const socket = this.socket; this.socket = null; this.socketEnded = false; socket?.close();
        this.terminal?.dispose(); this.terminal = null; this.fitAddon = null;
        this.offset = 0;
    },
    selectRun(id) {
        this.disposeTerminal(); this.selected = id || null;
        const container = $('#live-terminal');
        if (!container) return;
        container.replaceChildren();
        if (this.selected && typeof Terminal !== 'undefined') {
            this.terminal = new Terminal({cursorBlink: true, fontFamily: '"SFMono-Regular", Consolas, monospace', fontSize: 12, scrollback: 6000, theme:{background:'#20241f',foreground:'#e1e6da',cursor:'#e1e6da'}});
            if (typeof FitAddon !== 'undefined') { this.fitAddon = new FitAddon.FitAddon(); this.terminal.loadAddon(this.fitAddon); }
            this.terminal.open(container);
            this.terminal.onData(text => this.input(text).catch(error => toast(error.message)));
            this.terminal.onResize(({cols, rows}) => { if (this.socket?.readyState === WebSocket.OPEN) this.sendAction('resize',{cols,rows}).catch(() => {}); });
            $('#run-input-form').classList.add('hidden');
        } else {
            container.innerHTML = '<pre id="run-transcript" class="run-transcript"></pre>';
            $('#run-input-form').classList.remove('hidden');
        }
        $('#run-selector').value = id || '';
        this.renderRunMetadata(); this.fit(); this.connectTerminal();
    },
    renderRunMetadata() {
        const run = this.data?.runs.find(item => item.id === this.selected);
        if (!$('#run-metadata')) return;
        const metadata = run ? `<span class="environment-badge ${run.target === 'host' ? 'host-environment' : ''}">${run.target === 'host' ? 'MY MACHINE' : 'PROJECT CONTAINER'}</span><code>${esc(run.cwd || '.')} $ ${esc(run.command)}</code>` : '';
        if ($('#run-metadata').innerHTML !== metadata) $('#run-metadata').innerHTML = metadata;
        $('#run-status').textContent = run ? `${run.status}${run.exit_code != null ? ' · exit '+run.exit_code : ''}${run.error ? ' · '+run.error : ''}` : 'No session selected';
        for (const button of document.querySelectorAll('[data-run-action]')) button.disabled = !run;
    },
    connectTerminal() {
        if (!this.selected) return;
        const epoch = this.terminalEpoch, pid = this.pid, id = this.selected;
        const url = new URL(`/api/projects/${pid}/runs/${id}/terminal?offset=${this.offset}`, location.href);
        url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const socket = this.socket = new WebSocket(url.href);
        socket.onopen = () => { if (epoch === this.terminalEpoch && this.terminal) this.sendAction('resize',{cols:this.terminal.cols,rows:this.terminal.rows}).catch(() => {}); };
        socket.onmessage = event => {
            if (epoch !== this.terminalEpoch || pid !== state.pid) return;
            try { this.writeOutput(JSON.parse(event.data)); } catch (error) { toast(error.message); }
        };
        socket.onclose = () => { if (this.socket === socket) { this.socket = null; this.poll(); } };
        socket.onerror = () => { /* HTTP polling remains available if WebSockets are unavailable. */ };
    },
    writeOutput(data) {
        const text = data.text || data.output || '';
        this.offset = data.offset ?? data.next_offset ?? this.offset + new TextEncoder().encode(text).length;
        if (data.status && !['running','starting'].includes(data.status) && data.next_offset == null) this.socketEnded = true;
        if (!text) return;
        if (this.terminal) this.terminal.write(text);
        else {
            const element = $('#run-transcript');
            if (!element) return;
            const clean = text.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '').replace(/\x1b\][^\x07]*(?:\x07|\x1b\\)/g, '');
            element.textContent = (element.textContent + clean).slice(-2_000_000);
            element.scrollTop = element.scrollHeight;
        }
    },
    async poll() {
        if (this.socket || this.socketEnded || this.pollBusy || this.mode !== 'terminal' || !this.selected || document.hidden) return;
        const id = this.selected, pid = this.pid, epoch = this.terminalEpoch;
        this.pollBusy = true;
        try {
            const data = await api(`/projects/${pid}/runs/${id}/output?offset=${this.offset}`);
            if (id !== this.selected || pid !== state.pid || epoch !== this.terminalEpoch) return;
            this.writeOutput(data);
        } catch (error) { if (epoch === this.terminalEpoch && $('#run-status')) $('#run-status').textContent = error.message; }
        finally { this.pollBusy = false; }
    },
    async sendAction(action, payload = {}) {
        if (!this.selected) throw new Error('Select a running session first.');
        if (['input','resize'].includes(action) && this.socket?.readyState === WebSocket.OPEN) { this.socket.send(JSON.stringify({action,...payload})); return; }
        return api(`/projects/${state.pid}/runs/${this.selected}/${action}`, 'POST', payload);
    },
    input(text) { return this.sendAction('input', {text}); },
    fit() { requestAnimationFrame(() => { this.fitAddon?.fit(); if (fileWorkbench.visible) fileWorkbench.editor?.resize(); }); },
    shareRun() {
        const run = this.data?.runs.find(item => item.id === this.selected);
        if (!run) return;
        const text = `Please inspect this ${run.kind || 'command'} result: ${run.id}\nEnvironment: ${run.target === 'host' ? 'my machine' : 'project container'}\nCommand: \`${run.command}\`\nStatus: ${run.status}${run.exit_code != null ? ', exit '+run.exit_code : ''}`;
        $('#message').value = ($('#message').value ? $('#message').value+'\n\n' : '') + text;
        $('#message').focus();
        toast('Result added to your draft. Add context, then send it.');
    },
    previewURL(value) {
        try {
            const url = new URL(value, location.origin);
            return ['http:', 'https:'].includes(url.protocol) && url.origin !== location.origin && ['127.0.0.1','localhost','[::1]'].includes(url.hostname) ? url.href : '';
        } catch { return ''; }
    },
    renderPreview() {
        const element = $('#workbench-preview');
        const runs = (this.data?.runs || []).filter(run => run.kind === 'service' && this.previewURL(run.preview_url));
        element.innerHTML = `<div class="workbench-page-header"><h2>Web preview</h2><button class="quiet" data-workbench="terminal">Run a service</button></div><p class="muted">A live application in an isolated browser origin. Source files and published snapshots remain separate.</p><div class="preview-services">${runs.map(run => `<button class="quiet" data-preview-run="${esc(run.id)}">${esc(this.runLabel(run))} · ${esc(run.status)}</button>`).join('') || '<p class="muted">Choose “Web service” in Run &amp; test, enter its port, then start it. Bind the app to 0.0.0.0 inside the container.</p>'}</div><div id="preview-content"></div>`;
        const current = runs.find(run => run.id === this.selected) || runs.find(run => ['running','starting'].includes(run.status)) || runs[0];
        if (current) this.preview(current.id);
    },
    preview(id) {
        const run = this.data?.runs.find(item => item.id === id), url = this.previewURL(run?.preview_url);
        if (!url) return;
        $('#preview-content').innerHTML = `<div class="preview-address"><span class="environment-badge">${run.target === 'host' ? 'MY MACHINE' : 'CONTAINER'}</span><code>${esc(url)}</code><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open ↗</a><button class="quiet" data-preview-run="${esc(id)}">↻ Reload</button></div>${run.preview_notice ? `<p class="muted">${esc(run.preview_notice)}</p>` : ''}<iframe class="application-preview" sandbox="allow-scripts allow-forms allow-modals allow-downloads" src="${esc(url)}" referrerpolicy="no-referrer" title="${esc(this.runLabel(run))}"></iframe>`;
    },
    renderApprovals() {
        const open = (this.data?.approvals || []).filter(a => ['open','pending'].includes(a.status));
        const html = open.map(a => `<div class="host-approval"><strong>${esc(name(a.agent_id || a.requester))} requests a command on your machine</strong><p>${esc(a.reason || a.purpose || a.label || '')}</p><code>${esc(a.cwd || '.')} $ ${esc(a.command)}</code><small>Approves this exact command once, using the current project files and your local account’s access.</small><div><button class="primary" data-host-decision="approve" data-host-request="${esc(a.id)}">Approve once</button><button class="quiet" data-host-decision="reject" data-host-request="${esc(a.id)}">Decline</button></div></div>`).join('');
        if ($('#host-approvals').innerHTML !== html) $('#host-approvals').innerHTML = html;
    },
    async decide(id, approve, button) {
        button.disabled = true;
        try { await api(`/projects/${state.pid}/host-requests/${id}/decision`, 'POST', {approve}); await this.load(); }
        catch (error) { toast(error.message); button.disabled = false; }
    },
    async openFileAction(kind) {
        const doc = fileWorkbench.active;
        if (!doc) return;
        if (fileWorkbench.dirty(doc)) { await fileWorkbench.save(); if (fileWorkbench.dirty(doc)) return; }
        await this.show('terminal');
        const form = $('#run-form'), quote = value => "'" + value.replace(/'/g, "'\\''") + "'";
        form.elements.command.value = doc.mode === 'python' ? `python ${quote(doc.path)}` : doc.mode === 'javascript' ? `node ${quote(doc.path)}` : doc.mode === 'sh' ? `bash ${quote(doc.path)}` : '';
        if (kind === 'test' && doc.mode === 'python') form.elements.command.value = `python -m pytest ${quote(doc.path)}`;
        form.elements.kind.value = kind; form.elements.target.value = 'container'; form.elements.cwd.value = '.';
        form.closest('details').open = true; this.updateEnvironment(); form.elements.command.focus();
    }
};
document.addEventListener('DOMContentLoaded', () => {
    const divider = $('#workbench-divider');
    const setWidth = width => { const bounded = Math.max(320, Math.min(window.innerWidth - 420, width)); $('.workspace').style.setProperty('--workbench-width', bounded + 'px'); localStorage.setItem('lab-workbench-width', String(bounded)); labWorkbench.fit(); };
    const stored = Number(localStorage.getItem('lab-workbench-width')); if (stored > 0) setWidth(stored);
    divider.onpointerdown = event => {
        const move = e => setWidth($('.workspace').getBoundingClientRect().right - e.clientX);
        divider.setPointerCapture(event.pointerId); divider.onpointermove = move;
        divider.onpointerup = () => { divider.onpointermove = null; };
    };
    divider.onkeydown = event => { if (!['ArrowLeft','ArrowRight'].includes(event.key)) return; event.preventDefault(); setWidth($('#lab-workbench').getBoundingClientRect().width + (event.key === 'ArrowLeft' ? 30 : -30)); };
    new ResizeObserver(() => labWorkbench.fit()).observe($('#lab-workbench'));
    document.addEventListener('click', async event => {
        const button = event.target.closest('button'); if (!button) return;
        try {
            if (button.dataset.workbench) {
                if (button.dataset.workbench === 'close') labWorkbench.hide(); else await labWorkbench.show(button.dataset.workbench);
            }
            if (button.dataset.runAction) { const result = await labWorkbench.sendAction(button.dataset.runAction); await labWorkbench.load(); labWorkbench.renderTerminal(); if (button.dataset.runAction === 'restart' && result?.id) labWorkbench.selectRun(result.id); }
            if (button.dataset.runInput) await labWorkbench.input(button.dataset.runInput === 'interrupt' ? '\x03' : '\x04');
            if (button.dataset.entryLoad) labWorkbench.loadEntry(button.dataset.entryLoad);
            if (button.dataset.entryDelete && confirm('Remove this saved entrypoint? Project files are kept.')) { await api(`/projects/${state.pid}/entrypoints/${button.dataset.entryDelete}`, 'DELETE'); await labWorkbench.load(); labWorkbench.renderEntries(); }
            if (button.dataset.previewRun) labWorkbench.preview(button.dataset.previewRun);
            if (button.dataset.hostRequest) await labWorkbench.decide(button.dataset.hostRequest, button.dataset.hostDecision === 'approve', button);
            if (button.dataset.fileRun) await labWorkbench.openFileAction(button.dataset.fileRun);
        } catch (error) { toast(error.message); }
    });
    setInterval(() => labWorkbench.poll(), 700);

});
