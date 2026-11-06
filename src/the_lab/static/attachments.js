'use strict';
// Files are project resources. A private message never makes its caption public.
const projectAssets = {
    drafts: new Map(), items: new Map(), limits: new Map(), pending: new Map(), warnings: new Map(),
    list(pid = state.pid) { return this.drafts.get(pid) || []; },
    async load(pid = state.pid) {
        const data = await api(`/projects/${pid}/assets`);
        this.items.set(pid, data.items || []);
        this.limits.set(pid, data.max_bytes || 100 * 1024 * 1024);
        return data;
    },
    url(value, pid = state.pid) {
        if (typeof value !== 'string') return '';
        try {
            const url = new URL(value, location.origin);
            return url.origin === location.origin && url.pathname.startsWith(`/api/projects/${pid}/assets/`) ? url.href : '';
        } catch { return ''; }
    },
    get(value, pid = state.pid) {
        return typeof value === 'object' && value ? value : (this.items.get(pid) || []).find(a => a.id === value);
    },
    view(asset) {
        const mime = asset.mime_type || '';
        if (['text/html','image/svg+xml'].includes(mime)) return 'html';
        if (/^image\/(png|jpeg|webp|gif|avif)$/.test(mime)) return 'image';
        if (mime.startsWith('audio/')) return 'audio';
        if (mime.startsWith('video/')) return 'video';
        if (mime === 'application/pdf') return 'pdf';
        if (/^(text\/|application\/(json|xml|javascript))/.test(mime)
            || fileWorkbench.language(asset.name || '') !== 'text') return 'code';
        return 'file';
    },
    card(value, compact = false, pid = state.pid) {
        const asset = this.get(value, pid);
        if (!asset) return '<span class="asset-unavailable">Attachment is no longer available.</span>';
        const url = this.url(asset.url, pid), download = this.url(asset.download_url || asset.url, pid);
        const title = esc(asset.name || 'Attachment'), view = this.view(asset);
        let media = '';
        if (url && view === 'image') media = `<button class="asset-image" data-asset-open="${esc(asset.id)}"><img src="${esc(url)}" alt="${title}" loading="lazy"></button>`;
        else if (url && view === 'audio') media = `<audio controls preload="metadata" src="${esc(url)}" aria-label="${title}"></audio>`;
        else if (url && view === 'video') media = `<video controls playsinline preload="metadata" src="${esc(url)}" aria-label="${title}"></video>`;
        else if (['html','pdf','code'].includes(view)) media = `<div class="asset-render" aria-label="${title}"><p class="asset-loading" role="status">${view === 'html' ? 'Loading interactive preview…' : view === 'pdf' ? 'Loading document…' : 'Loading source…'}</p></div>`;
        else media = `<button class="asset-document" data-asset-open="${esc(asset.id)}">FILE <span>${title}</span></button>`;
        return `<div class="asset-card asset-view-${view} ${compact ? 'asset-compact' : ''}" data-asset-id="${esc(asset.id)}" data-asset-project="${esc(pid)}" data-asset-view="${view}">${media}<div class="asset-caption"><span title="${title}">${title}</span><small>${bytes(asset.size || 0)}${asset.immutable || asset.snapshot ? ' · saved version' : ''}</small>${view === 'html' ? '<button class="quiet" data-asset-source aria-expanded="false">Source</button><button class="quiet" data-asset-retry title="Restart this preview">Replay</button>' : ''}${['html','pdf','image','video'].includes(view) ? '<button class="quiet" data-asset-expand>Expand</button>' : ''}${download ? `<a href="${esc(download)}" download="${title}">Download</a>` : ''}</div><div class="asset-feedback" role="status"></div>${asset.warning ? `<p class="notice">${esc(asset.warning)}</p>` : ''}</div>`;
    },
    message(message) {
        const assets = message.attachments || [];
        const warnings = message.attachment_warnings || this.warnings.get(message.id) || [];
        return assets.length ? `<div class="message-assets">${assets.map(a => this.card(a, true)).join('')}</div>${warnings.map(warning => `<p class="attachment-capability">${esc(name(warning.agent_id))}: ${esc(warning.notice)}</p>`).join('')}` : '';
    },
    // Reconcile by message identity. Replacing the entire chat on every status
    // event restarts animations, resets audio, and destroys text selection.
    rendered: new WeakMap(),
    renderConversation(container, html, {scroll = false} = {}) {
        if (this.rendered.get(container) === html) return;
        const template = document.createElement('template'); template.innerHTML = html;
        const key = node => node.dataset?.messageId || node.dataset?.progressStart;
        const existing = new Map([...container.children].filter(key).map(node => [key(node), node]));
        const wanted = new Set([...template.content.children].map(key).filter(Boolean));
        for (const node of [...container.children]) if (!key(node) || !wanted.has(key(node))) node.remove();
        let cursor = container.firstChild;
        for (const fresh of [...template.content.children]) {
            const signature = fresh.outerHTML;
            let node = existing.get(key(fresh));
            if (node) {
                if (this.rendered.get(node) !== signature) this.reconcile(node, fresh);
            } else node = fresh;
            if (node !== cursor) container.insertBefore(node, cursor);
            cursor = node.nextSibling;
            this.rendered.set(node, signature);
        }
        this.rendered.set(container, html);
        this.hydrate(container);
        if (scroll) container.scrollTop = container.scrollHeight;
    },
    reconcile(node, fresh) {
        // A code window is a hydrated version of this original Markdown block.
        if (node.nodeType === Node.ELEMENT_NODE && node.classList.contains('chat-code-window')
            && fresh.nodeName === 'PRE' && node.querySelector('code')?.textContent === fresh.textContent) return;
        if (node.nodeType !== fresh.nodeType || node.nodeName !== fresh.nodeName) {
            node.replaceWith(fresh); return;
        }
        if (node.nodeType === Node.TEXT_NODE) { if (node.data !== fresh.data) node.data = fresh.data; return; }
        if (node.nodeType !== Node.ELEMENT_NODE) return;
        if (node.dataset.assetId && node.dataset.assetId === fresh.dataset.assetId
            && node.dataset.assetProject === fresh.dataset.assetProject) return;
        for (const attr of [...node.attributes]) if (!fresh.hasAttribute(attr.name)) node.removeAttribute(attr.name);
        for (const attr of [...fresh.attributes]) if (node.getAttribute(attr.name) !== attr.value) node.setAttribute(attr.name, attr.value);
        const old = [...node.childNodes], incoming = [...fresh.childNodes];
        for (let i = 0; i < Math.max(old.length, incoming.length); i++) {
            if (!incoming[i]) old[i].remove();
            else if (!old[i]) node.append(incoming[i]);
            else this.reconcile(old[i], incoming[i]);
        }
    },
    hydrate(root = document) {
        for (const card of root.querySelectorAll('.asset-card:not([data-hydrated])')) {
            card.dataset.hydrated = 'true';
            const view = card.dataset.assetView;
            if (['html','pdf','code'].includes(view)) this.loadCard(card);
            else for (const media of card.querySelectorAll('img,audio,video')) media.addEventListener('error', () => {
                this.feedback(card, 'This browser could not display the file. You can download the original or retry.', true);
            });
        }
        for (const code of root.querySelectorAll('.message-text pre > code')) {
            if (code.closest('.chat-code-window')) continue;
            this.codeWindow(code.parentElement, code.textContent, (code.className.match(/language-([\w+-]+)/) || [])[1] || 'text');
        }
    },
    feedback(card, text, retry = false) {
        const feedback = card.querySelector('.asset-feedback');
        if (feedback) feedback.innerHTML = `${esc(text)}${retry ? ' <button class="quiet" data-asset-retry>Retry</button>' : ''}`;
    },
    async loadCard(card) {
        const pid = card.dataset.assetProject, id = card.dataset.assetId, epoch = crypto.randomUUID();
        card.dataset.loadEpoch = epoch;
        const valid = () => card.isConnected && card.dataset.loadEpoch === epoch;
        const view = card.dataset.assetView;
        try {
            let asset = this.get(id, pid);
            if (!asset) asset = await api(`/projects/${pid}/assets/${id}`);
            if (!valid()) return;
            const target = card.querySelector('.asset-render');
            if (view === 'html') {
                const preview = await api(`/projects/${pid}/assets/${id}/preview`, 'POST', {});
                if (!valid()) return;
                const url = labWorkbench.previewURL(preview.url);
                if (!url) throw new Error('The isolated preview URL is unavailable.');
                target.innerHTML = `<iframe class="asset-inline-page" sandbox="allow-scripts" referrerpolicy="no-referrer" title="${esc(asset.name)}" allow="autoplay; fullscreen" loading="lazy"></iframe>`;
                const frame = target.querySelector('iframe');
                frame.addEventListener('load', () => { if (valid()) this.feedback(card, [preview.notice || 'Interactive preview · saved version', ...(preview.warnings || [])].join(' ')); });
                frame.src = url;
                this.feedback(card, 'Loading interactive preview…');
            } else if (view === 'pdf') {
                target.innerHTML = `<iframe class="asset-inline-page asset-pdf" sandbox referrerpolicy="no-referrer" title="${esc(asset.name)}" src="${esc(this.url(asset.url, pid))}" loading="lazy"></iframe>`;
                this.feedback(card, 'PDF preview depends on your browser. Download the original if it cannot be displayed.');
            } else if (view === 'code') await this.loadSource(card, target, asset, valid);
            else {
                const media = card.querySelector('img,audio,video');
                this.feedback(card, '');
                if (media?.tagName === 'IMG') { const src = media.src; media.removeAttribute('src'); media.src = src; }
                else media?.load();
            }
        } catch (error) { if (valid()) { card.querySelector('.asset-loading')?.remove(); this.feedback(card, error.message || 'Could not display this file.', true); } }
    },
    async loadSource(card, target, asset, valid = () => card.isConnected) {
        // Keep the whole source accessible; do not silently crop a large file.
        if (asset.size > 512 * 1024) {
            target.innerHTML = '<p class="asset-loading">This source is too large for an inline code window. Download the complete saved version.</p>';
            return;
        }
        const response = await fetch(this.url(asset.url, card.dataset.assetProject));
        if (!response.ok) throw new Error(`Could not read the source (${response.status}).`);
        const text = await response.text();
        if (!valid()) return;
        target.replaceChildren();
        const pre = document.createElement('pre'); target.append(pre);
        this.codeWindow(pre, text, fileWorkbench.language(asset.name), asset.name);
        if (card.dataset.assetView === 'code') this.feedback(card, '');
    },
    async source(card) {
        let source = card.querySelector('.asset-source');
        const button = card.querySelector('[data-asset-source]');
        if (source) { source.hidden = !source.hidden; button.setAttribute('aria-expanded', String(!source.hidden)); return; }
        source = document.createElement('div'); source.className = 'asset-source'; card.append(source);
        button.setAttribute('aria-expanded', 'true');
        source.textContent = 'Loading source…';
        try {
            const asset = this.get(card.dataset.assetId, card.dataset.assetProject)
                || await api(`/projects/${card.dataset.assetProject}/assets/${card.dataset.assetId}`);
            await this.loadSource(card, source, asset);
        } catch (error) { source.textContent = error.message; }
    },
    codeWindow(pre, text, language, title = '') {
        const aliases = {py:'python',js:'javascript',ts:'typescript',bash:'sh',shell:'sh',cpp:'c_cpp',c:'c_cpp',go:'golang',md:'markdown'};
        const modes = new Set(['text','python','javascript','typescript','sh','c_cpp','golang','markdown','css','html','xml','json','yaml','toml','java','sql','rust','r','diff','dockerfile']);
        const mode = aliases[language] || language;
        const wrapper = document.createElement('div'); wrapper.className = 'chat-code-window';
        wrapper.innerHTML = `<div class="chat-code-heading"><span>${esc(title || language || 'Code')}</span><small>${text.split('\n').length} lines</small><button class="quiet" data-copy-code>Copy</button></div>`;
        pre.replaceWith(wrapper); wrapper.append(pre); pre.replaceChildren();
        const code = document.createElement('code'); code.textContent = text; pre.append(code);
        if (typeof ace === 'undefined' || !modes.has(mode) || mode === 'text' || text.length > 100000 || text.split('\n').length > 2000) return;
        ace.config.set('basePath', '/static/vendor/ace');
        ace.config.loadModule('ace/mode/' + mode, module => {
            if (!module?.Mode || !code.isConnected) return;
            try {
                const tokenizer = new module.Mode().getTokenizer(); let tokenState = 'start';
                code.innerHTML = text.split('\n').map(line => {
                    const result = tokenizer.getLineTokens(line, tokenState); tokenState = result.state;
                    return result.tokens.map(token => `<span class="${token.type.split('.').map(part => 'ace_' + part.replace(/[^a-z0-9_]/gi, '')).join(' ')}">${esc(token.value)}</span>`).join('');
                }).join('\n');
            } catch { code.textContent = text; }
        });
    },
    async add(files) {
        const pid = state.pid;
        if (!pid) return toast('Create or select a project before attaching files.');
        if (!this.limits.has(pid)) {
            try { await this.load(pid); } catch (error) { return toast(error.message); }
        }
        const list = this.list(pid);
        this.drafts.set(pid, list);
        for (const file of files) {
            if (file.size > this.limits.get(pid)) { toast(`${file.name}: the upload limit is ${bytes(this.limits.get(pid))}.`); continue; }
            const draft = {key: crypto.randomUUID(), name: file.name, size: file.size, progress: 0, status: 'uploading'};
            list.push(draft);
            this.upload(pid, draft, file);
        }
        this.renderDrafts();
    },
    upload(pid, draft, file) {
        const xhr = new XMLHttpRequest();
        this.pending.set(draft.key, xhr);
        xhr.open('POST', `/api/projects/${pid}/assets?${new URLSearchParams({filename:file.name})}`);
        xhr.setRequestHeader('Content-Type', 'application/octet-stream');
        xhr.upload.onprogress = event => {
            if (event.lengthComputable) draft.progress = Math.round(event.loaded / event.total * 100);
            this.renderDrafts();
        };
        xhr.onload = () => {
            this.pending.delete(draft.key);
            try {
                const result = JSON.parse(xhr.responseText);
                if (xhr.status < 200 || xhr.status >= 300) throw new Error(typeof result.detail === 'string' ? result.detail : `Upload failed (${xhr.status})`);
                draft.asset = result; draft.status = 'ready';
                const items = this.items.get(pid) || [];
                this.items.set(pid, [...items.filter(a => a.id !== result.id), result]);
            } catch (error) { draft.status = 'error'; draft.error = error.message; }
            this.renderDrafts();
        };
        xhr.onerror = () => { this.pending.delete(draft.key); draft.status = 'error'; draft.error = 'Upload failed. Check your connection and attach the file again.'; this.renderDrafts(); };
        xhr.onabort = () => { this.pending.delete(draft.key); };
        xhr.send(file);
    },
    remove(key, pid = state.pid) {
        this.pending.get(key)?.abort();
        this.drafts.set(pid, this.list(pid).filter(d => d.key !== key));
        this.renderDrafts();
    },
    ready(pid = state.pid) { return this.list(pid).filter(d => d.status === 'ready').map(d => d.asset.id); },
    busy(pid = state.pid) { return this.list(pid).some(d => d.status === 'uploading'); },
    sent(ids, pid) {
        this.drafts.set(pid, this.list(pid).filter(d => !ids.includes(d.asset?.id)));
        this.renderDrafts();
    },
    renderDrafts() {
        const element = $('#attachment-drafts');
        const drafts = this.list();
        element.classList.toggle('hidden', !drafts.length);
        element.innerHTML = drafts.map(d => `<div class="attachment-draft ${d.status}"><span>${esc(d.name)}<small>${d.status === 'uploading' ? `Uploading · ${d.progress}%` : d.status === 'error' ? esc(d.error) : `${bytes(d.size)} · ready`}</small></span>${d.status === 'uploading' ? `<progress max="100" value="${d.progress}"></progress>` : ''}<button type="button" data-remove-attachment="${d.key}" aria-label="${d.status === 'uploading' ? 'Cancel upload' : 'Remove attachment'} ${esc(d.name)}">×</button></div>`).join('') + (drafts.length ? '<p>Files are shared with the whole project team. A private message stays private.</p>' : '');
    },
    async show() {
        const pid = state.pid, element = $('#workbench-assets');
        element.innerHTML = '<p class="muted">Loading project attachments…</p>';
        const data = await this.load(pid);
        if (pid !== state.pid) return;
        element.innerHTML = `<div class="workbench-page-header"><h2>Files &amp; media</h2><button class="quiet" id="asset-upload-more">＋ Attach files</button></div><p class="muted">Original attachments are shared with your project team. Messages and captions retain their own visibility. Upload limit: ${bytes(data.max_bytes || this.limits.get(pid))} per file.</p><div class="asset-gallery">${data.items.map(a => this.card(a)).join('') || '<p class="muted">Attach a file to your next message, or drop it into the chat.</p>'}</div>`;
        $('#asset-upload-more').onclick = () => $('#attachment-input').click();
        this.hydrate(element);
    },
    async open(id) {
        const pid = state.pid;
        let asset = this.get(id);
        if (!asset) { await this.load(pid); asset = this.get(id); }
        if (!asset || state.pid !== pid) return toast('Attachment is unavailable.');
        await labWorkbench.show('assets', false);
        $('#workbench-assets').innerHTML = `<button class="quiet" data-workbench="assets">← All attachments</button>${this.card(asset)}`;
        this.hydrate($('#workbench-assets'));
    }
};
document.addEventListener('DOMContentLoaded', () => {
    $('#attach-file').onclick = () => { if (state.pid) $('#attachment-input').click(); else toast('Select a project first.'); };
    $('#attachment-input').onchange = event => { projectAssets.add([...event.target.files]); event.target.value = ''; };
    $('.conversation').addEventListener('dragover', event => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault(); $('.conversation').classList.add('file-drag-over');
    });
    $('.conversation').addEventListener('dragleave', event => { if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.classList.remove('file-drag-over'); });
    $('.conversation').addEventListener('drop', event => {
        $('.conversation').classList.remove('file-drag-over');
        if (!event.dataTransfer.files.length) return;
        event.preventDefault(); projectAssets.add([...event.dataTransfer.files]);
    });
    $('#message').addEventListener('paste', event => {
        const files = [...(event.clipboardData?.files || [])];
        if (files.length) { event.preventDefault(); projectAssets.add(files); }
    });
    document.addEventListener('click', event => {
        const remove = event.target.closest('[data-remove-attachment]'), open = event.target.closest('[data-asset-open]');
        if (remove) projectAssets.remove(remove.dataset.removeAttachment);
        const card = event.target.closest('.asset-card');
        if (card && event.target.closest('[data-asset-retry]')) projectAssets.loadCard(card);
        if (card && event.target.closest('[data-asset-source]')) projectAssets.source(card);
        if (card && event.target.closest('[data-asset-expand]')) {
            card.classList.toggle('asset-expanded');
            event.target.closest('[data-asset-expand]').textContent = card.classList.contains('asset-expanded') ? 'Reduce' : 'Expand';
        }
        const copy = event.target.closest('[data-copy-code]');
        if (copy) {
            const text = copy.closest('.chat-code-window').querySelector('code').textContent;
            navigator.clipboard.writeText(text).then(() => { copy.textContent = 'Copied'; setTimeout(() => { if (copy.isConnected) copy.textContent = 'Copy'; }, 1500); }).catch(() => toast('Copy was blocked by the browser. Select the source to copy it.'));
        }
        if (open) projectAssets.open(open.dataset.assetOpen).catch(error => toast(error.message));
        if (event.target.closest('[data-file-publish]')) {
            const doc = fileWorkbench.active;
            if (!doc) return;
            (async () => {
                if (fileWorkbench.dirty(doc)) { await fileWorkbench.save(); if (fileWorkbench.dirty(doc)) return; }
                const asset = await api(`/projects/${doc.pid}/assets/publish`, 'POST', {path:doc.path});
                await projectAssets.load(doc.pid);
                if (state.pid === doc.pid) await projectAssets.open(asset.id);
            })().catch(error => toast(error.message));
        }
    });
});
