/* Model files belong to the selected host engine, never an agent sandbox. */
(() => {
    const el = id => document.getElementById(id), dialog = el('local-library-dialog');
    let snapshot, onSelect, preferred, timer, busy = false, refreshing = false;
    const gb = bytes => (bytes / 1e9).toFixed(1) + ' GB';
    async function api(path = '', body) {
        const response = await fetch('/api/inference/library' + path, body === undefined ? {} : {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Local model operation failed.');
        return result;
    }
    function button(text, action, disabled = false) {
        const node = document.createElement('button'); node.type = 'button'; node.className = 'local-model-action'; node.textContent = text;
        node.disabled = disabled; node.onclick = action; return node;
    }
    function paragraph(text, cls = 'muted') {
        const p = document.createElement('p'); p.className = cls; p.textContent = text; return p;
    }
    function render() {
        const engine = el('library-engine').value, native = engine === 'managed';
        el('library-lmstudio').hidden = native;
        el('library-native').hidden = !native;
        el('library-native').textContent = snapshot.native.notice + ` Files: ${snapshot.native.location} · ${gb(snapshot.native.free_bytes)} free.`;
        el('library-engine-status').textContent = native ? '' : snapshot.lmstudio.error ||
            (snapshot.lmstudio.url ? 'Connected to ' + snapshot.lmstudio.url : 'Install LM Studio 0.4+ on the host, start its server, then connect below.');
        const unavailable = native ? !snapshot.native.supported : !snapshot.lmstudio.url || !!snapshot.lmstudio.error;
        const cards = snapshot.models.map(model => {
            const card = document.createElement('article'); card.className = 'local-model-card';
            if (model.id === preferred) card.classList.add('selected');
            const title = document.createElement('strong'); title.textContent = model.label;
            card.append(title, paragraph(model.description), paragraph(`${gb(model.size)} download · ≈ ${model.memory_gb} GB GPU/unified memory recommended · ${model.vision ? 'Text, tools & images' : 'Text & tools'}`));
            const controls = document.createElement('div'); controls.className = 'settings-actions';
            const ready = native && model.installed && (!model.vision || model.vision_installed);
            if (native && model.installed) card.append(paragraph(model.vision && !model.vision_installed ? 'Weights installed · image component missing' : 'Installed', 'local-install-label'));
            controls.append(button(ready ? 'Verify / repair' : native && model.installed ? 'Install image support' : 'Download',
                () => perform(async () => { await api('/download', {engine, model: model.id}); }, 'Starting download…'), busy || snapshot.busy || unavailable));
            if (native && model.installed) controls.append(button('Load & select', () => load(model.id), busy || snapshot.busy));
            const source = document.createElement('a'); source.href = 'https://huggingface.co/' + model.repository;
            source.target = '_blank'; source.rel = 'noopener noreferrer'; source.textContent = 'Model source'; controls.append(source);
            card.append(controls); return card;
        });
        el('library-catalog').replaceChildren(...cards);
        el('library-installed').replaceChildren();
        if (!native) for (const model of snapshot.lmstudio.models) {
            const card = document.createElement('article'); card.className = 'local-model-card';
            const title = document.createElement('strong'); title.textContent = model.display_name || model.key;
            card.append(title, paragraph(`${model.quantization?.name || model.format || ''} · ${gb(model.size_bytes || 0)} · ${model.loaded_instances?.length ? 'Loaded' : 'Downloaded'} · ${model.capabilities?.vision ? 'Images supported' : 'Text only'}`),
                button('Load & select', () => load(model.key), busy || snapshot.busy));
            el('library-installed').append(card);
        }
        el('library-installed-heading').hidden = native || !snapshot.lmstudio.models.length;
        const job = snapshot.job;
        el('library-progress').hidden = !job.status;
        if (job.status) {
            el('library-progress-label').textContent = `${job.model} · ${job.phase || job.status}${job.file ? ' · ' + job.file : ''}`;
            el('library-progress-bar').max = job.total || 1; el('library-progress-bar').value = job.downloaded || 0;
            el('library-progress-detail').textContent = (job.total ? `${gb(job.downloaded || 0)} / ${gb(job.total)}. ` : '') + (job.notice || '');
            el('library-pause').hidden = job.engine !== 'managed' || !snapshot.busy;
            el('library-resume').hidden = !['paused', 'failed'].includes(job.status);
            el('library-lm-pause').hidden = job.engine !== 'lmstudio' || !snapshot.busy;
        }
    }
    async function refresh() {
        if (refreshing || busy) return;
        refreshing = true;
        try { snapshot = await api(); render(); }
        catch (error) { el('library-result').textContent = error.message; }
        finally { refreshing = false; }
    }
    async function perform(work, notice) {
        if (busy) return;
        busy = true; el('library-result').textContent = notice; render();
        try { await work(); el('library-result').textContent = ''; }
        catch (error) { el('library-result').textContent = error.message; }
        finally { busy = false; await refresh(); }
    }
    async function load(model) {
        await perform(async () => {
            const result = await api('/load', {engine: el('library-engine').value, model, context: Number(el('library-context').value)});
            if (dialog.open && onSelect) await onSelect(result.settings, result.label);
            dialog.close();
        }, 'Loading weights into memory and preparing the model… This can take a few minutes.');
    }
    async function open(select, model) {
        onSelect = select; preferred = model; snapshot = await api();
        el('library-engine').value = snapshot.native.supported ? 'managed' : 'lmstudio';
        el('library-url').value = snapshot.lmstudio.url || (snapshot.native.containerized ? 'http://host.docker.internal:1234/v1' : 'http://127.0.0.1:1234/v1');
        el('library-token').value = ''; el('library-result').textContent = '';
        render(); dialog.showModal();
        clearInterval(timer); timer = setInterval(() => { if (dialog.open) refresh(); }, 2500);
        if (model) dialog.querySelector('.selected')?.scrollIntoView({block: 'nearest'});
    }
    el('library-engine').onchange = render;
    el('library-refresh').onclick = refresh;
    el('library-connect').onclick = () => perform(async () => {
        const body = {url: el('library-url').value.trim()};
        if (el('library-token').value) body.token = el('library-token').value;
        await api('/connect', body); el('library-token').value = '';
    }, 'Connecting to the host engine…');
    el('library-pause').onclick = () => perform(() => api('/pause'), 'Pausing download…');
    el('library-resume').onclick = () => perform(() => api('/download', {engine: snapshot.job.engine, model: snapshot.job.model}), 'Resuming download…');
    dialog.addEventListener('close', () => { clearInterval(timer); el('library-token').value = ''; });
    window.labLocalModels = {open};
})();
