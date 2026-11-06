'use strict';
// One local editor, independent document sessions, no execution of workspace code.
const fileWorkbench = {
    documents: new Map(), current: null, editor: null, visible: false, request: 0,
    get active() { return this.documents.get(this.current); },
    key(pid, path) { return JSON.stringify([pid, path]); },
    language(path) {
        const file = path.split('/').at(-1).toLowerCase(), ext = file.split('.').at(-1);
        const modes = {py:'python', pyi:'python', md:'markdown', markdown:'markdown',
            js:'javascript', jsx:'javascript', mjs:'javascript', ts:'typescript', tsx:'typescript',
            json:'json', ipynb:'json', yaml:'yaml', yml:'yaml', toml:'toml', html:'html', htm:'html',
            css:'css', sh:'sh', bash:'sh', zsh:'sh', sql:'sql', c:'c_cpp', h:'c_cpp', cpp:'c_cpp',
            hpp:'c_cpp', cc:'c_cpp', rs:'rust', go:'golang', java:'java', xml:'xml', svg:'xml',
            r:'r', diff:'diff', patch:'diff'};
        return file === 'dockerfile' ? 'dockerfile' : modes[ext] || 'text';
    },
    init() {
        if (this.editor) return;
        ace.config.set('basePath', '/static/vendor/ace');
        // Ace injects its bundled styles; our CSP permits inline styles, not eval.
        this.editor = ace.edit('file-editor');
        this.emptySession = this.editor.getSession();
        this.editor.setTheme('ace/theme/textmate');
        this.editor.setOptions({fontSize: 13, fontFamily: '"SFMono-Regular", Consolas, "Liberation Mono", monospace',
            showPrintMargin: false, highlightActiveLine: true, showGutter: true,
            displayIndentGuides: true, tabSize: 4, scrollPastEnd: .25});
        this.editor.on('changeSelection', () => this.status());
        new ResizeObserver(() => { if (this.visible) this.editor.resize(); }).observe($('#file-code-area'));
    },
    dirty(doc) { return !!doc?.session && doc.session.getValue() !== doc.content; },
    async open(path, proposed) {
        if (labHost && proposed === undefined) return labHost.request('openFile', {pid: state.pid, path});
        const pid = state.pid, key = this.key(pid, path), request = ++this.request;
        let doc = this.documents.get(key);
        if (doc && proposed === undefined) {
            this.show(doc);
            if (this.dirty(doc) || doc.saving) return;
        }
        if (doc && this.dirty(doc) && !confirm(`Replace your unsaved draft of ${path} with this version?`)) return;
        const draft = doc?.session?.getValue();
        const data = await api(`/projects/${pid}/file?path=${encodeURIComponent(path)}`);
        if (request !== this.request || state.pid !== pid) return;
        if (doc && doc.session?.getValue() !== draft) return; // Never replace typing during a fetch.
        this.init();
        if (doc && proposed === undefined && !!doc.binary === !!data.binary) {
            Object.assign(doc, data, {error: ''});
            if (doc.session && doc.session.getValue() !== data.content) doc.session.setValue(data.content);
            this.show(doc); return;
        }
        if (doc?.session === this.editor.session) this.editor.setSession(this.emptySession);
        doc?.session?.destroy();
        doc = {...data, key, pid, project: state.projects.find(p => p.id === pid)?.name || pid,
            mode: this.language(path), error: '', saving: false};
        doc.preview = doc.mode === 'markdown' && proposed === undefined;
        if (!data.binary) {
            doc.session = ace.createEditSession(proposed ?? data.content);
            doc.session.setUseWorker(false);
            doc.session.setMode('ace/mode/' + doc.mode);
            doc.session.setTabSize(doc.mode === 'python' ? 4 : 2);
            doc.session.setUseSoftTabs(true);
            doc.session.setUseWrapMode(['markdown','text'].includes(doc.mode));
            doc.session.getUndoManager().markClean();
            doc.session.on('change', () => { this.tabs(); if (this.active === doc) this.status(); });
        }
        this.documents.set(key, doc);
        this.show(doc);
    },
    show(doc) {
        this.init();
        this.current = doc.key;
        state.editor = doc;
        this.visible = true;
        state.explorerOpen = false;
        if ($('#drawer').open) $('#drawer').close();
        $('.workspace').classList.add('editing-file');
        $('#file-workbench').classList.remove('hidden');
        this.editor.setSession(doc.session || this.emptySession);
        $('#file-path').textContent = doc.path;
        $('#file-project').textContent = doc.project;
        const note = ['OBJECTIVE.md','STATE.md','DECISIONS.md'].includes(doc.path) || doc.path.startsWith('notes/');
        $('#file-details').innerHTML = workspaceExplorer.details(doc.pid, doc.path)
            + (note ? `<div class="source-actions"><button class="quiet" data-versions="${esc(doc.path)}">Previous versions</button>${askSourceButton('file:'+doc.path, doc.ask_agent)}</div><div class="source-links">${sourceLinks(doc.links)}</div>` : '');
        this.tabs();
        this.view();
        workspaceExplorer.render();
    },
    tabs() {
        updateCards($('#file-tabs'), [...this.documents.values()].map(doc => {
            const active = doc.key === this.current;
            return `<div class="file-tab ${active?'active':''}"><button data-file-tab="${esc(doc.key)}" data-tab-path="${esc(doc.path)}" aria-pressed="${active}" title="${esc(doc.project+' / '+doc.path)}">${esc(doc.path.split('/').at(-1))}${this.dirty(doc)?'<span class="unsaved-dot" aria-label="Unsaved changes">●</span>':''}</button><button class="file-tab-close" data-file-close="${esc(doc.key)}" aria-label="Close ${esc(doc.path)}" ${doc.saving?'disabled':''}>×</button></div>`;
        }).join(''));
    },
    view() {
        const doc = this.active;
        if (!doc) return;
        const preview = doc.preview && doc.mode === 'markdown' && !doc.binary;
        $('#file-code-area').classList.toggle('hidden', !!doc.binary || preview);
        $('#file-preview').classList.toggle('hidden', !preview);
        $('#file-binary').classList.toggle('hidden', !doc.binary);
        $('#file-view-controls').classList.toggle('hidden', doc.mode !== 'markdown' || !!doc.binary);
        $('#file-source').setAttribute('aria-pressed', String(!preview));
        $('#file-rendered').setAttribute('aria-pressed', String(preview));
        if (preview) $('#file-preview').innerHTML = markdown(doc.session.getValue());
        if (doc.binary) $('#file-binary').textContent = `Binary file · ${bytes(doc.bytes)}. Text editing is disabled.`;
        $('#file-save').disabled = !!doc.binary || doc.saving;
        this.status();
        requestAnimationFrame(() => { if (this.visible && this.active === doc && !doc.binary && !preview) this.editor.resize(); });
    },
    status() {
        const doc = this.active;
        if (!doc || !this.visible) return;
        const cursor = doc.session?.selection.getCursor();
        $('#file-language').textContent = doc.binary ? 'Binary' : doc.mode === 'c_cpp' ? 'C / C++' : doc.mode;
        $('#file-position').textContent = cursor ? `Ln ${cursor.row+1}, Col ${cursor.column+1} · ${doc.session.getLength()} lines` : '';
        $('#file-save-state').textContent = doc.error || (doc.saving ? 'Saving…' : this.dirty(doc) ? 'Unsaved changes' : 'Saved');
        $('#file-save-state').classList.toggle('file-error', !!doc.error);
        this.syncBreadcrumb();
    },
    syncBreadcrumb() { if (this.visible && this.active) $('#channel-name').textContent = this.active.path; },
    hide() {
        ++this.request;
        this.visible = false;
        $('.workspace').classList.remove('editing-file');
        $('#file-workbench').classList.add('hidden');
        if (state.data) render();
    },
    async focus(key) {
        const doc = this.documents.get(key);
        if (!doc) return;
        ++this.request;
        if (state.pid !== doc.pid) await selectProject(doc.pid);
        if (state.pid === doc.pid) await this.open(doc.path);
    },
    async close(key) {
        const doc = this.documents.get(key);
        if (!doc || doc.saving) return;
        if (this.dirty(doc) && !confirm(`Discard unsaved changes to ${doc.path}?`)) return;
        this.documents.delete(key);
        if (this.current === key) {
            const next = [...this.documents.values()].at(-1);
            if (next) await this.focus(next.key);
            else {
                this.current = null; state.editor = null;
                this.editor.setSession(this.emptySession);
                this.hide();
            }
        }
        doc.session?.destroy();
        this.tabs();
        workspaceExplorer.render();
    },
    async save() {
        const doc = this.active;
        if (!doc?.session || doc.saving) return;
        const text = doc.session.getValue();
        doc.saving = true; doc.error = '';
        this.tabs(); this.status();
        $('#file-save').disabled = true;
        try {
            await api(`/projects/${doc.pid}/file`, 'PUT', {path: doc.path, previous: doc.content, content: text});
            doc.content = text; // Further typing during the request remains unsaved.
            await workspaceExplorer.refresh(doc.pid);
            toast('File saved.');
        } catch (error) {
            doc.error = error.message + ' Your draft is preserved.';
            toast(doc.error);
        } finally {
            doc.saving = false;
            this.tabs(); this.status();
            if (this.active === doc) $('#file-save').disabled = false;
        }
    },
    async reload() {
        const doc = this.active;
        if (!doc || doc.saving) return;
        if (this.dirty(doc) && !confirm(`Discard your draft and reload ${doc.path} from disk?`)) return;
        const draft = doc.session?.getValue();
        const data = await api(`/projects/${doc.pid}/file?path=${encodeURIComponent(doc.path)}`);
        if (this.documents.get(doc.key) !== doc) return;
        if (doc.session?.getValue() !== draft) {
            doc.error = 'You edited this file while it was loading. Your draft is preserved; reload again when ready.';
            this.status(); return;
        }
        if (!!data.binary !== !!doc.binary) {
            doc.error = 'File type changed on disk. Close this tab and reopen it.';
            this.status(); return;
        }
        doc.content = data.content; doc.bytes = data.bytes; doc.error = '';
        doc.session?.setValue(data.content);
        if (this.active === doc) this.view();
        this.tabs();
    },
    async handle(button) {
        const d = button.dataset;
        if (d.fileTab) await this.focus(d.fileTab);
        else if (d.fileClose) await this.close(d.fileClose);
        else if (d.editorAction === 'chat') this.hide();
        else if (d.editorAction === 'save') await this.save();
        else if (d.editorAction === 'reload') await this.reload();
        else if (d.editorAction === 'search') {
            if (!this.active?.session) return true;
            this.active.preview = false; this.view();
            this.editor.execCommand('find');
        } else if (['source','preview'].includes(d.editorAction)) {
            this.active.preview = d.editorAction === 'preview'; this.view();
        } else return false;
        return true;
    }
};
document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's'
            && fileWorkbench.visible && !document.querySelector('dialog[open]')) {
        event.preventDefault(); event.stopPropagation(); fileWorkbench.save();
    }
}, true);
window.addEventListener('beforeunload', event => {
    if ([...fileWorkbench.documents.values()].some(doc => fileWorkbench.dirty(doc))) {
        event.preventDefault(); event.returnValue = '';
    }
});
