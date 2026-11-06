'use strict';
// Lazy directory pages; the existing controller journal supplies authorship.
const workspaceExplorer = {
    projects: new Set(),
    folders: new Set(),
    pages: new Map(),
    pending: new Map(),
    refreshing: new Set(),
    timer: null,
    key(pid, path) { return JSON.stringify([pid, path]); },
    opened(pid, path) { return path === '.' ? this.projects.has(pid) : this.folders.has(this.key(pid, path)); },
    visible(pid, path) {
        if (!this.projects.has(pid)) return false;
        if (path === '.') return true;
        const parts = path.split('/');
        return parts.every((_, i) => this.opened(pid, parts.slice(0, i + 1).join('/')));
    },
    async load(pid, path = '.', offset = 0) {
        const key = this.key(pid, path), request = JSON.stringify([pid, path, offset]);
        if (this.pending.has(request)) return this.pending.get(request);
        const work = (async () => {
            try {
                const page = await api(`/projects/${pid}/tree?${new URLSearchParams({path, offset})}`);
                const pages = this.pages.get(key) || new Map();
                pages.set(offset, page);
                for (const n of pages.keys()) if (n > 0 && n >= page.total) pages.delete(n);
                this.pages.set(key, pages);
            } catch (error) {
                this.pages.set(key, new Map([[0, {error: error.message, entries: []}]]));
            } finally {
                this.pending.delete(request);
                this.render();
            }
        })();
        this.pending.set(request, work);
        return work;
    },
    async refresh(pid = state.pid) {
        if (labHost) return; // VS Code owns the workspace explorer.
        if (!pid || this.refreshing.has(pid) || !this.projects.has(pid)) return;
        this.refreshing.add(pid);
        try {
            const paths = ['.', ...[...this.folders].map(k => JSON.parse(k))
                .filter(([project, path]) => project === pid && this.visible(pid, path)).map(([, path]) => path)];
            for (const path of paths) {
                if (!this.visible(pid, path)) continue;
                const offsets = [...(this.pages.get(this.key(pid, path))?.keys() || [0])];
                await Promise.all(offsets.map(offset => this.load(pid, path, offset)));
            }
        } finally { this.refreshing.delete(pid); }
    },
    schedule() {
        if (!this.timer) this.timer = setTimeout(() => {
            this.timer = null;
            this.refresh();
        }, 800);
    },
    fileKind(file) {
        if (file.type === 'directory') return ['folder', '▱'];
        const ext = file.name.split('.').at(-1).toLowerCase();
        if (['py', 'ipynb'].includes(ext)) return ['python', 'Py'];
        if (['js', 'jsx', 'ts', 'tsx', 'html', 'css'].includes(ext)) return ['web', ext === 'html' ? '◇' : '{}'];
        if (['json', 'yaml', 'yml', 'toml', 'ini'].includes(ext)) return ['config', '{}'];
        if (['csv', 'parquet', 'tsv', 'npy', 'npz'].includes(ext)) return ['data', '▦'];
        if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'pdf', 'mp4'].includes(ext)) return ['media', '▧'];
        return ['text', ext === 'md' ? 'M↓' : '≡'];
    },
    metadata(file) {
        const lines = [file.path];
        if (file.creator) lines.push(`Recorded creator: ${file.creator.name}`);
        if (file.last_editor) lines.push(`Last recorded edit: ${file.last_editor.name} · ${new Date(file.last_editor.at * 1000).toLocaleString()}`);
        if (!file.recorded_version_current && file.type === 'file') lines.push('Current version: author unconfirmed (shell/external or older untracked edit)');
        for (const a of file.activity || []) lines.push(`${a.kind === 'writing' ? 'Writing' : 'Work announced'}: ${a.name}${a.job_id ? ' · supervised command' : ''}`);
        return lines.join('\n');
    },
    badges(file) {
        const active = file.activity || [], author = file.last_editor || file.creator;
        const people = [...new Map(active.map(a => [a.id, a])).values()];
        if (people.length) return `<span class="file-people">${people.slice(0, 2).map(a => `<span class="file-author ${esc(a.color)} file-busy" title="${esc(`${a.kind === 'writing' ? 'Writing' : 'Work announced'} · ${a.name}`)}">${esc(a.name.slice(0, 1))}</span>`).join('')}${people.length > 2 ? `<small>+${people.length - 2}</small>` : ''}</span>`;
        return author ? `<span class="file-author ${esc(author.color)} ${file.recorded_version_current ? '' : 'file-author-unconfirmed'}" title="${esc(this.metadata(file))}">${esc(author.name.slice(0, 1))}</span>` : '';
    },
    directory(pid, path = '.', depth = 0) {
        const pages = this.pages.get(this.key(pid, path));
        if (!pages) return '<li class="explorer-notice">Loading…</li>';
        const ordered = [...pages].sort((a, b) => a[0] - b[0]).map(([, page]) => page);
        if (ordered[0]?.error) return `<li class="explorer-notice">${esc(ordered[0].error)} <button data-explorer-refresh="${esc(pid)}">Retry</button></li>`;
        const entries = [...new Map(ordered.flatMap(p => p.entries).map(f => [f.path, f])).values()];
        let html = entries.map(file => {
            const folder = file.type === 'directory', open = this.opened(pid, file.path), [kind, icon] = this.fileKind(file);
            const selected = state.editor?.pid === pid && state.editor?.path === file.path;
            return `<li class="explorer-node"><button class="explorer-row ${selected ? 'selected' : ''}" data-explorer-project="${esc(pid)}" ${folder ? `data-explorer-dir="${esc(file.path)}" aria-expanded="${open}"` : `data-explorer-file="${esc(file.path)}"`} title="${esc(this.metadata(file))}"><span class="file-chevron" aria-hidden="true">${folder ? open ? '⌄' : '›' : ''}</span><span class="file-icon file-${kind}" aria-hidden="true">${icon}</span><span class="file-name">${esc(file.name)}</span>${this.badges(file)}</button>${folder && open ? `<ul class="explorer-children" style="--file-indent:${depth < 5 ? 10 : 0}px">${this.directory(pid, file.path, depth + 1)}</ul>` : ''}</li>`;
        }).join('');
        if (!entries.length) html = '<li class="explorer-notice">Empty folder</li>';
        const last = ordered.at(-1);
        if (last?.next_offset != null) html += `<li><button class="explorer-more" data-explorer-project="${esc(pid)}" data-explorer-more="${esc(path)}" data-explorer-offset="${last.next_offset}">Show more · ${entries.length} / ${last.total}</button></li>`;
        return html;
    },
    tree(pid) {
        return `<ul class="explorer-tree" aria-label="Project files">${this.directory(pid)}</ul>`;
    },
    legend() {
        return '<p class="explorer-notice">File types are color coded. Agent initials show the last recorded editor; a dot marks announced work or a live file edit. Hover for details. Internal/dependency folders and symlinks are hidden.</p>';
    },
    details(pid, path) {
        const directory = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '.';
        const pages = this.pages.get(this.key(pid, directory));
        const file = pages && [...pages.values()].flatMap(p => p.entries).find(f => f.path === path);
        return file ? `<div class="file-provenance">${esc(this.metadata(file).split('\n').slice(1).join('\n'))}</div>` : '';
    },
    render() {
        if (!state.projects) return;
        $('#project-count').textContent = state.projects.length;
        const html = state.projects.map(p => `<section class="workspace-project"><div class="workspace-project-head ${state.pid === p.id ? 'selected' : ''}"><button class="project-expand" data-project-tree="${esc(p.id)}" aria-expanded="${this.projects.has(p.id)}" aria-label="${this.projects.has(p.id) ? 'Collapse' : 'Expand'} ${esc(p.name)} files">${this.projects.has(p.id) ? '⌄' : '›'}</button><button class="project-item" data-project="${esc(p.id)}"><span class="project-icon">▱</span><span>${esc(p.name)}</span></button><button class="explorer-refresh" data-explorer-refresh="${esc(p.id)}" title="Refresh files" aria-label="Refresh ${esc(p.name)} files">↻</button></div>${this.projects.has(p.id) ? `<div class="explorer-tools"><button data-explorer-quick="${esc(p.id)}" title="Find file · Ctrl / Cmd + P">⌕ Find</button><button data-explorer-create="create_file" data-explorer-pid="${esc(p.id)}">＋ File</button><button data-explorer-create="create_directory" data-explorer-pid="${esc(p.id)}">＋ Folder</button></div>${this.tree(p.id)}` : ''}</section>`).join('');
        updateCards($('#projects'), html);
        if (state.explorerOpen && $('#drawer').open) {
            const top = $('#drawer').scrollTop;
            updateCards($('#drawer-content'), this.legend() + this.tree(state.pid));
            $('#drawer').scrollTop = top;
        }
    },
    async handle(button) {
        const d = button.dataset, pid = d.explorerProject;
        if (d.projectTree) {
            if (this.projects.has(d.projectTree)) this.projects.delete(d.projectTree);
            else { this.projects.add(d.projectTree); this.load(d.projectTree); }
        } else if (d.explorerDir !== undefined) {
            const key = this.key(pid, d.explorerDir);
            if (this.folders.has(key)) this.folders.delete(key);
            else { this.folders.add(key); this.load(pid, d.explorerDir); }
        } else if (d.explorerFile !== undefined) {
            if (state.pid !== pid) await selectProject(pid);
            await openFile(d.explorerFile);
        } else if (d.explorerMore !== undefined) {
            await this.load(pid, d.explorerMore, Number(d.explorerOffset));
        } else if (d.explorerRefresh) {
            this.projects.add(d.explorerRefresh);
            await this.refresh(d.explorerRefresh);
        } else return false;
        this.render();
        return true;
    }
};
// Catch files made by arbitrary terminal commands too, without scanning closed folders.
setInterval(() => {
    if (!document.hidden && typeof state !== 'undefined' && state.pid) workspaceExplorer.refresh();
}, 8000);
