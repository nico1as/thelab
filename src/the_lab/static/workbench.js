'use strict';
// Files, shared media and project history beside the conversation.
const labWorkbench = {
    mode: null,
    async show(mode = 'editor', load = true) {
        if (!state.pid) return toast('Select a project first.');
        if (!['editor', 'assets', 'history'].includes(mode)) return;
        this.mode = mode;
        $('.workspace').classList.add('workbench-open');
        $('#lab-workbench').classList.remove('hidden');
        $('#workbench-divider').classList.remove('hidden');
        for (const panel of ['editor', 'assets', 'history']) {
            const selector = panel === 'editor' ? '#file-workbench' : '#workbench-' + panel;
            $(selector).classList.toggle('hidden', panel !== mode);
        }
        for (const button of document.querySelectorAll('.workbench-header [data-workbench]')) {
            button.setAttribute('aria-pressed', String(button.dataset.workbench === mode));
        }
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
        if (load && mode === 'assets') await projectAssets.show();
        else if (load && mode === 'history') await projectHistory.show();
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
        this.hide();
        fileWorkbench.current = null; state.editor = null;
        fileWorkbench.editor?.setSession(fileWorkbench.emptySession);
        fileWorkbench.tabs();
        $('#file-path').textContent = ''; $('#file-details').innerHTML = '';
        $('#workbench-assets').replaceChildren();
        $('#workbench-history').replaceChildren();
        projectAssets.renderDrafts();
    },
    fit() {
        requestAnimationFrame(() => { if (fileWorkbench.visible) fileWorkbench.editor?.resize(); });
    },
    previewURL(value) {
        try {
            const url = new URL(value, location.origin);
            return ['http:', 'https:'].includes(url.protocol) && url.origin !== location.origin && (['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) || url.hostname.endsWith('.localhost')) ? url.href : '';
        } catch { return ''; }
    }
};
document.addEventListener('DOMContentLoaded', () => {
    const divider = $('#workbench-divider');
    const setWidth = width => {
        const bounded = Math.max(320, Math.min(window.innerWidth - 420, width));
        $('.workspace').style.setProperty('--workbench-width', bounded + 'px');
        localStorage.setItem('lab-workbench-width', String(bounded));
        labWorkbench.fit();
    };
    const stored = Number(localStorage.getItem('lab-workbench-width'));
    if (stored > 0) setWidth(stored);
    divider.onpointerdown = event => {
        divider.setPointerCapture(event.pointerId);
        divider.onpointermove = e => setWidth($('.workspace').getBoundingClientRect().right - e.clientX);
        divider.onpointerup = divider.onpointercancel = () => { divider.onpointermove = null; };
    };
    divider.onkeydown = event => {
        if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
        event.preventDefault();
        setWidth($('#lab-workbench').getBoundingClientRect().width + (event.key === 'ArrowLeft' ? 30 : -30));
    };
    new ResizeObserver(() => labWorkbench.fit()).observe($('#lab-workbench'));
    document.addEventListener('click', async event => {
        const button = event.target.closest('button[data-workbench]');
        if (!button) return;
        try {
            if (button.dataset.workbench === 'close') labWorkbench.hide();
            else {
                if (button.dataset.historyView) projectHistory.mode = button.dataset.historyView;
                await labWorkbench.show(button.dataset.workbench);
            }
        } catch (error) { toast(error.message); }
    });
});
