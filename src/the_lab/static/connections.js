/* Credentials only live in this form until submission; never in browser storage. */
(() => {
    const el = id => document.getElementById(id);
    const dialog = el('connections-dialog');
    let snapshot, adc = null, busy = false;
    async function request(path, body) {
        const response = await fetch('/api/' + path, body === undefined ? {} : {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
        });
        const value = await response.json();
        if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : 'Unable to save connection.');
        return value;
    }
    function selectProvider() {
        const provider = el('connection-provider').value;
        const configured = snapshot.providers.find(p => p.id === provider)?.configured;
        el('connection-key-fields').hidden = ['gemini','anthropic_vertex','local'].includes(provider);
        el('connection-vertex-fields').hidden = !['gemini','anthropic_vertex'].includes(provider);
        el('connection-local-fields').hidden = provider !== 'local';
        el('connection-vision-field').hidden = provider !== 'local';
        el('connection-vision').checked = provider === snapshot.settings.provider && !!snapshot.settings.local_vision;
        el('connection-project').required = ['gemini','anthropic_vertex'].includes(provider);
        el('connection-region').required = ['gemini','anthropic_vertex'].includes(provider);
        el('connection-url').required = provider === 'local';
        el('connection-key').value = '';
        el('connection-key').placeholder = configured ? 'Already configured · leave empty to keep' : 'Paste your provider API key';
        el('connection-test').textContent = provider === 'local' ? 'Save & test' : 'Save & test · small API charge';
        el('connection-saved').textContent = configured ? 'Connection settings found. Use Test to check access.' : 'This provider has not been connected yet.';
        const models = snapshot.presets.filter(p => p.settings.provider === provider);
        el('connection-models').replaceChildren(...models.map(p => {
            const option = document.createElement('option');
            option.value = p.settings.model || p.settings.local_model;
            option.label = p.label;
            return option;
        }));
        const config = snapshot.settings;
        el('connection-model').value = provider === config.provider
            ? (provider === 'local' ? config.local_model : config.model)
            : (models[0]?.settings.model || models[0]?.settings.local_model || '');
        describe();
    }
    function describe() {
        const provider = el('connection-provider').value, model = el('connection-model').value;
        const preset = snapshot.presets.find(p => p.settings.provider === provider && (p.settings.model || p.settings.local_model) === model);
        el('connection-capabilities').textContent = preset?.description || 'Custom model. Review its capabilities, thinking support and prices before starting a project.';
    }
    async function open() {
        snapshot = await request('connections');
        adc = null;
        el('connections-form').reset();
        el('connection-project').value = snapshot.settings.google_project || '';
        el('connection-region').value = snapshot.settings.google_location || 'eu';
        el('connection-url').value = snapshot.settings.local_base_url;
        el('connection-provider').value = snapshot.setup_required && snapshot.active_provider === 'gemini'
            ? 'gemini_api' : snapshot.active_provider;
        el('connection-result').textContent = snapshot.setup_required ? 'One connection is enough to get started. No .env editing required.' : '';
        selectProvider();
        if (!dialog.open) dialog.showModal();
    }
    async function save(test = false) {
        if (busy || !el('connections-form').reportValidity()) return;
        busy = true;
        for (const input of dialog.querySelectorAll('button, input, select')) input.disabled = true;
        el('connection-result').textContent = 'Saving connection…';
        try {
            const provider = el('connection-provider').value;
            const body = {provider, model: el('connection-model').value.trim()};
            if (!['gemini','anthropic_vertex','local'].includes(provider) && el('connection-key').value.trim()) body.api_key = el('connection-key').value.trim();
            if (['gemini','anthropic_vertex'].includes(provider)) Object.assign(body, {
                google_project: el('connection-project').value.trim(), google_location: el('connection-region').value.trim(), adc
            });
            if (provider === 'local') Object.assign(body, {local_base_url: el('connection-url').value.trim(), local_vision: el('connection-vision').checked});
            const result = await request('connections', body);
            el('connection-key').value = '';
            el('connection-adc').value = '';
            adc = null;
            el('connection-result').textContent = result.notice;
            snapshot = await request('connections');
            el('connection-saved').textContent = 'Connection settings saved. Use Test to check access.';
            if (test) {
                el('connection-result').textContent = 'Saved. Testing the selected model…';
                const check = await request('inference/check', snapshot.settings);
                el('connection-result').textContent = check.ok ? `${check.model}: ${check.notice}` : `Saved, but the connection test failed: ${check.error}`;
            }
        } catch (error) {
            el('connection-result').textContent = error.message;
        } finally {
            busy = false;
            for (const input of dialog.querySelectorAll('button, input, select')) input.disabled = false;
        }
    }
    el('open-connections').addEventListener('click', () => open().catch(error => { el('toast').textContent = error.message; el('toast').classList.remove('hidden'); }));
    el('connection-provider').addEventListener('change', () => {
        adc = null;
        el('connection-adc').value = '';
        el('connection-result').textContent = '';
        selectProvider();
    });
    el('connection-model').addEventListener('input', () => { el('connection-vision').checked = !!snapshot.presets.find(p => p.settings.local_model === el('connection-model').value)?.settings.local_vision; describe(); });
    el('connection-local-library').onclick = () => window.labLocalModels.open(async (settings, label) => {
        snapshot = await request('connections');
        el('connection-model').value = settings.local_model;
        el('connection-url').value = settings.local_base_url;
        el('connection-vision').checked = settings.local_vision;
        describe();
        el('connection-result').textContent = label + ' ready. Save this connection to use it for new projects.';
    }, el('connection-model').value).catch(error => { el('connection-result').textContent = error.message; });
    el('connection-adc').addEventListener('change', async () => {
        adc = null;
        try {
            const file = el('connection-adc').files[0];
            if (!file) return;
            if (file.size > 900000) throw new Error('Choose an ADC JSON file smaller than 900 KB.');
            adc = JSON.parse(await file.text());
            if (!adc || typeof adc !== 'object' || Array.isArray(adc)) throw new Error('Choose a valid ADC JSON file.');
            if (!el('connection-project').value) el('connection-project').value = adc.project_id || adc.quota_project_id || '';
            el('connection-result').textContent = 'Credentials ready to save. Confirm the target project; an ADC quota project may differ.';
        } catch (_) {
            adc = null;
            el('connection-adc').value = '';
            el('connection-result').textContent = 'Unable to read this ADC file. Choose a valid JSON file smaller than 900 KB.';
        }
    });
    el('connections-form').addEventListener('submit', event => { event.preventDefault(); save(); });
    el('connection-test').addEventListener('click', () => save(true));
    dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
    dialog.addEventListener('close', () => { el('connection-key').value = ''; el('connection-adc').value = ''; adc = null; });
    window.labConnections = {open};
})();
