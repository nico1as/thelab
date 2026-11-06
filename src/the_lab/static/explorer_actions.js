'use strict';
const explorerActions = {
    context: null, searchRequest: 0,
    async quickOpen() {
        if (!state.pid) return toast('Select a project first.');
        let dialog = $('#quick-open');
        if (!dialog) {
            dialog = document.createElement('dialog'); dialog.id = 'quick-open'; dialog.className = 'quick-open';
            dialog.innerHTML = '<label class="sr-only" for="quick-open-query">Find a project file</label><input id="quick-open-query" placeholder="Find a file by name or path…" autocomplete="off" spellcheck="false"><div id="quick-open-results" class="quick-open-results"></div>';
            document.body.append(dialog);
            let timer;
            $('#quick-open-query').oninput = () => { clearTimeout(timer); timer = setTimeout(() => this.search(), 180); };
            $('#quick-open-query').onkeydown = event => {
                if (event.key === 'ArrowDown') { event.preventDefault(); $('#quick-open-results button')?.focus(); }
                if (event.key === 'Enter') { event.preventDefault(); $('#quick-open-results button')?.click(); }
            };
            dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
        }
        dialog.showModal(); $('#quick-open-query').focus(); await this.search();
    },
    async search() {
        const pid = state.pid, request = ++this.searchRequest;
        try {
            const data = await api(`/projects/${pid}/files/search?${new URLSearchParams({q:$('#quick-open-query').value,limit:100})}`);
            if (pid !== state.pid || request !== this.searchRequest) return;
            $('#quick-open-results').innerHTML = data.items.map(item => `<button data-quick-file="${esc(item.path)}">${esc(item.path)}</button>`).join('') + (data.has_more ? '<p>More matches exist. Type a more specific name.</p>' : data.items.length ? '' : '<p>No matching files.</p>');
        } catch (error) { $('#quick-open-results').textContent = error.message; }
    },
    menu(pid, path, directory, x, y) {
        this.closeMenu(); this.context = {pid, path, directory};
        const element = document.createElement('div'); element.className = 'explorer-context'; element.id = 'explorer-context'; element.setAttribute('role','menu');
        element.innerHTML = `${directory ? '<button data-file-operation="create_file" role="menuitem">New file…</button><button data-file-operation="create_directory" role="menuitem">New folder…</button>' : '<button data-file-operation="open" role="menuitem">Open</button>'}${path !== '.' ? '<button data-file-operation="move" role="menuitem">Rename or move…</button><button data-file-operation="copy_path" role="menuitem">Copy relative path</button><button data-file-operation="delete" role="menuitem">Delete…</button>' : ''}`;
        ($('#drawer').open ? $('#drawer') : document.body).append(element);
        element.style.left = Math.max(8,Math.min(innerWidth-195,x))+'px';
        element.style.top = Math.max(8,Math.min(innerHeight-element.offsetHeight-8,y))+'px';
        element.querySelector('button').focus();
    },
    closeMenu() { $('#explorer-context')?.remove(); },
    async operate(operation, context = this.context) {
        this.closeMenu(); if (!context) return;
        const {pid,path,directory} = context;
        if (operation === 'copy_path') { await navigator.clipboard.writeText(path); return toast('Relative path copied.'); }
        if (operation === 'open') { if (pid !== state.pid) await selectProject(pid); return fileWorkbench.open(path); }
        const data = {operation,path};
        if (operation === 'create_file' || operation === 'create_directory') {
            const entered = prompt(operation === 'create_file' ? 'New file path' : 'New folder path', path === '.' ? '' : path+'/');
            if (!entered?.trim()) return; data.path = entered.trim();
        }
        const documents = [...fileWorkbench.documents.values()].filter(doc => doc.pid === pid && (doc.path === path || directory && doc.path.startsWith(path+'/')));
        if (operation === 'move') {
            const destination = prompt('New project-relative path', path);
            if (!destination?.trim() || destination.trim() === path) return;
            data.destination = destination.trim();
        }
        if (operation === 'delete') {
            const drafts = documents.some(doc => fileWorkbench.dirty(doc)) ? ' Unsaved editor drafts for this item will also be discarded.' : '';
            if (!confirm(`Permanently delete ${directory ? 'folder and its contents' : 'file'} “${path}” from this project?${drafts}`)) return;
            data.recursive = directory;
        }
        if (!directory && ['move','delete'].includes(operation)) {
            const current = await api(`/projects/${pid}/file?path=${encodeURIComponent(path)}`);
            if (current.sha256 || current.hash) data.previous_hash = current.sha256 || current.hash;
        }
        await api(`/projects/${pid}/files/operation`, 'POST', data);
        for (const doc of documents) {
            fileWorkbench.documents.delete(doc.key);
            if (operation === 'move') {
                const oldKey = doc.key;
                doc.path = data.destination + doc.path.slice(path.length); doc.key = fileWorkbench.key(pid,doc.path);
                doc.mode = fileWorkbench.language(doc.path); doc.session?.setMode('ace/mode/'+doc.mode);
                fileWorkbench.documents.set(doc.key,doc);
                if (fileWorkbench.current === oldKey) { fileWorkbench.current = doc.key; fileWorkbench.show(doc); }
            } else if (operation === 'delete') {
                if (fileWorkbench.current === doc.key) { fileWorkbench.current = null; state.editor = null; fileWorkbench.editor?.setSession(fileWorkbench.emptySession); }
                doc.session?.destroy();
            }
        }
        if (operation === 'delete' && !fileWorkbench.current) labWorkbench.hide();
        if (directory && ['move','delete'].includes(operation)) {
            for (const key of [...workspaceExplorer.folders]) {
                const [project,folder] = JSON.parse(key);
                if (project !== pid || !(folder === path || folder.startsWith(path+'/'))) continue;
                workspaceExplorer.folders.delete(key);
                if (operation === 'move') workspaceExplorer.folders.add(workspaceExplorer.key(pid,data.destination+folder.slice(path.length)));
            }
        }
        fileWorkbench.tabs();
        await workspaceExplorer.refresh(pid);
        if (operation === 'create_file') { if (pid !== state.pid) await selectProject(pid); await fileWorkbench.open(data.path); }
        toast(operation === 'delete' ? 'Deleted from disk.' : operation === 'move' ? 'Path updated.' : 'Created.');
    }
};
document.addEventListener('DOMContentLoaded', () => {
    document.addEventListener('contextmenu', event => {
        const row = event.target.closest('[data-explorer-file],[data-explorer-dir]');
        if (!row) return;
        event.preventDefault(); explorerActions.menu(row.dataset.explorerProject,row.dataset.explorerFile || row.dataset.explorerDir,row.hasAttribute('data-explorer-dir'),event.clientX,event.clientY);
    });
    document.addEventListener('keydown', event => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'p' && state.pid) { event.preventDefault(); explorerActions.quickOpen().catch(error => toast(error.message)); }
        if (event.key === 'Escape') explorerActions.closeMenu();
        if (event.shiftKey && event.key === 'F10') {
            const row = event.target.closest('[data-explorer-file],[data-explorer-dir]');
            if (row) { event.preventDefault(); const rect = row.getBoundingClientRect(); explorerActions.menu(row.dataset.explorerProject,row.dataset.explorerFile || row.dataset.explorerDir,row.hasAttribute('data-explorer-dir'),rect.left+30,rect.bottom); }
        }
    });
    document.addEventListener('pointerdown', event => { if (!event.target.closest('#explorer-context')) explorerActions.closeMenu(); });
    document.addEventListener('click', async event => {
        const button = event.target.closest('button'); if (!button) return;
        try {
            if (button.dataset.quickFile) { $('#quick-open').close(); await fileWorkbench.open(button.dataset.quickFile); }
            if (button.dataset.explorerQuick) { if (state.pid !== button.dataset.explorerQuick) await selectProject(button.dataset.explorerQuick); await explorerActions.quickOpen(); }
            if (button.dataset.explorerCreate) await explorerActions.operate(button.dataset.explorerCreate,{pid:button.dataset.explorerPid,path:'.',directory:true});
            if (button.dataset.fileOperation) await explorerActions.operate(button.dataset.fileOperation);
        } catch (error) { toast(error.message); }
    });
});
