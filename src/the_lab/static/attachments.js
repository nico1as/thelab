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
    card(value, compact = false, pid = state.pid) {
        const asset = this.get(value, pid);
        if (!asset) return '<span class="asset-unavailable">Attachment is no longer available.</span>';
        const url = this.url(asset.url, pid), download = this.url(asset.download_url || asset.url, pid);
        const mime = asset.mime_type || '', title = esc(asset.name || 'Attachment');
        let media = '';
        if (url && /^image\/(png|jpeg|webp|gif|avif)$/.test(mime)) media = `<button class="asset-image" data-asset-open="${esc(asset.id)}"><img src="${esc(url)}" alt="${title}" loading="lazy"></button>`;
        else if (url && mime.startsWith('audio/')) media = `<audio controls preload="metadata" src="${esc(url)}"></audio>`;
        else if (url && mime.startsWith('video/')) media = `<video controls preload="metadata" src="${esc(url)}" aria-label="${title}"></video>`;
        else media = `<button class="asset-document" data-asset-open="${esc(asset.id)}">${mime === 'application/pdf' ? 'PDF' : mime.includes('html') ? 'HTML' : 'FILE'} <span>${title}</span></button>`;
        return `<div class="asset-card ${compact ? 'asset-compact' : ''}">${media}<div class="asset-caption"><span title="${title}">${title}</span><small>${bytes(asset.size || 0)}${asset.immutable || asset.snapshot ? ' · saved version' : ''}</small>${download ? `<a href="${esc(download)}" download="${title}">Download</a>` : ''}</div>${asset.warning ? `<p class="notice">${esc(asset.warning)}</p>` : ''}</div>`;
    },
    message(message) {
        const assets = message.attachments || [];
        const warnings = message.attachment_warnings || this.warnings.get(message.id) || [];
        return assets.length ? `<div class="message-assets">${assets.map(a => this.card(a, true)).join('')}</div>${warnings.map(warning => `<p class="attachment-capability">${esc(name(warning.agent_id))}: ${esc(warning.notice)}</p>`).join('')}` : '';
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
    },
    async open(id) {
        const pid = state.pid;
        let asset = this.get(id);
        if (!asset) { await this.load(pid); asset = this.get(id); }
        if (!asset || state.pid !== pid) return toast('Attachment is unavailable.');
        await labWorkbench.show('assets', false);
        const mime = asset.mime_type || '', url = this.url(asset.url);
        let body = this.card(asset);
        if (['text/html','image/svg+xml'].includes(mime)) {
            const preview = await api(`/projects/${pid}/assets/${id}/preview`, 'POST', {});
            asset = {...asset, preview_url:preview.url};
            if (preview.notice) body += `<p class="notice">${esc(preview.notice)}</p>`;
        }
        if (asset.preview_url && labWorkbench.previewURL(asset.preview_url)) body += `<iframe class="asset-page" src="${esc(asset.preview_url)}" sandbox="allow-scripts allow-forms" referrerpolicy="no-referrer" title="${esc(asset.name)}"></iframe>`;
        else if (mime === 'application/pdf' && url) body += `<iframe class="asset-page" src="${esc(url)}" sandbox referrerpolicy="no-referrer" title="${esc(asset.name)}"></iframe>`;
        else if (/^(text\/|application\/(json|xml))/.test(mime) && url && asset.size <= 2e6) {
            const response = await fetch(url);
            if (!response.ok) throw new Error('Could not read this attachment.');
            body += `<pre class="asset-text">${esc(await response.text())}</pre>`;
        }
        if (pid === state.pid) $('#workbench-assets').innerHTML = `<button class="quiet" data-workbench="assets">← All attachments</button>${body}`;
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
