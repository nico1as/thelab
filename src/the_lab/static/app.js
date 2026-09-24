'use strict';
const $ = (s) => document.querySelector(s);
const state = {
    pid: null,
    data: null,
    projects: [],
    channel: 'room',
    kind: 'message',
    reply: null,
    stream: null,
    health: null,
    terminal: null,
    editor: null,
    archived: false,
    controlBusy: false,
    showIntentions: localStorage.getItem('lab-show-intentions') === 'true',
    intentionOverrides: new Map()
};
const labels = {
    working: 'Working',
    recovering: 'Gemini recovery',
    idle: 'Available',
    waiting_team: 'Waiting for team',
    waiting_human: 'Waiting for you',
    paused: 'Paused',
    failed: 'Interrupted',
    closed: 'Archived',
    starting: 'Starting',
    running: 'Running',
    completed: 'Completed',
    stopped: 'Stopped',
    interrupted: 'Interrupted',
    missing: 'Not found'
};
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
} [c]));
const fmt = n => Intl.NumberFormat('en-GB').format(n);
const bytes = n => n > 1e9 ? (n / 1e9).toFixed(2) + ' GB' : n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : fmt(n) + ' B';

function markdown(raw) {
    return esc(raw).split('```').map((part, i) => i % 2 ? '<pre><code>' + part.replace(/^\w+\n/, '') + '</code></pre>' : part.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\n/g, '<br>')).join('');
}

function toast(text) {
    $('#toast').textContent = text;
    $('#toast').classList.remove('hidden');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => $('#toast').classList.add('hidden'), 6500)
}
async function api(path, method = 'GET', body) {
    const r = await fetch('/api' + path, {
        method,
        headers: body ? {
            'Content-Type': 'application/json'
        } : {},
        body: body ? JSON.stringify(body) : undefined
    });
    if (!r.ok) {
        let msg;
        try {
            const e = await r.json();
            msg = typeof e.detail === 'string' ? e.detail : JSON.stringify(e.detail)
        } catch {
            msg = r.statusText
        }
        throw new Error(msg)
    }
    return r.json();
}

function agent(id) {
    return state.data?.agents.find(a => a.id === id)
}

function chatControl() {
    const p = state.data.project;
    const a = agent(state.channel === 'room' ? p.director : state.channel);
    if (p.paused) return {path: `/projects/${state.pid}/resume`, resume: true, title: 'Resume the whole team'};
    if (a && ['paused', 'failed'].includes(a.status)) return {path: `/agents/${a.id}/resume`, resume: true, title: 'Resume this agent and its subagents'};
    return {path: state.channel === 'room' ? `/projects/${state.pid}/pause` : `/agents/${state.channel}/pause`, resume: false, title: state.channel === 'room' ? 'Pause the whole team' : 'Pause this agent and its subagents'};
}

function name(id) {
    return id === 'human' ? 'You' : id === 'system' ? 'The project' : agent(id)?.name || 'Archived agent'
}

function color(id) {
    const n = state.data?.agents.findIndex(a => a.id === id) ?? 0;
    return 'c' + ((Math.max(0, n) % 5) + 1)
}

function avatar(id) {
    return `<span class="avatar ${id==='human'?'human-avatar':color(id)}">${esc(name(id).slice(0,1))}</span>`
}
async function projects() {
    state.projects = await api('/projects');
    renderProjects()
}

function renderProjects() {
    $('#project-count').textContent = state.projects.length;
    $('#projects').innerHTML = state.projects.map(p => `<button class="project-item ${state.pid===p.id?'selected':''}" data-project="${p.id}"><span class="project-icon">▱</span><span>${esc(p.name)}</span></button>`).join('');
}
async function selectProject(pid) {
    state.stream?.close();
    state.pid = pid;
    state.channel = 'room';
    state.reply = null;
    state.archived = false;
    localStorage.setItem('lab-project', pid);
    renderProjects();
    await refresh();
    state.stream = new EventSource(`/api/projects/${pid}/events`);
    state.stream.onopen = () => {
        $('#connection').textContent = 'Connected · live';
        $('#connection-dot').classList.add('online')
    };
    state.stream.onerror = () => {
        $('#connection').textContent = 'Reconnecting…';
        $('#connection-dot').classList.remove('online')
    };
    state.stream.onmessage = () => {
        clearTimeout(refresh.timer);
        refresh.timer = setTimeout(() => refresh().catch(e => toast(e.message)), 120)
    };
}
async function refresh() {
    if (!state.pid) return;
    const pid = state.pid;
    const data = await api('/projects/' + pid);
    if (pid !== state.pid) return;
    state.data = data;
    render();
}

function render() {
    const {
        project: p,
        agents,
        messages,
        jobs,
        questions
    } = state.data;
    $('#project-name').textContent = p.name;
    const direct = state.channel !== 'room';
    const colleague = direct ? agent(state.channel) : null;
    $('#channel-name').textContent = direct ? colleague?.name : 'Shared room';
    $('#room-eyebrow').textContent = direct ? 'DIRECT CONVERSATION' : 'YOUR SHARED SPACE FOR IDEAS';
    $('#room-title').textContent = direct ? `With ${colleague?.name}` : 'The room';
    $('#room-subtitle').textContent = direct ? 'Ask a question, share an idea or redirect their work.' : 'Share ideas. Compare approaches. Decide together.';
    $('#back-room').classList.toggle('hidden', !direct);
    const active = agents.filter(a => a.status === 'working').length;
    const recovering = agents.filter(a => a.status === 'recovering').length;
    $('#project-status').textContent = p.paused ? 'Project paused' : active ? `${active} agent${active>1?'s':''} working` : recovering ? `${recovering} agent${recovering>1?'s':''} recovering from a Gemini issue` : 'Ready when you are';
    $('#project-status').classList.toggle('paused', p.paused);
    $('#message').disabled = false;
    $('#send').disabled = false;
    const control = chatControl();
    $('#stop').disabled = state.controlBusy || colleague?.status === 'closed';
    $('#stop').title = control.title;
    $('#stop').textContent = control.resume ? '▶ Resume' : '■ Stop';
    $('#routing-hint').textContent = direct ? `Direct message to ${colleague?.name}` : 'Without an @mention, the director replies in the shared room.';
    $('#running-count').textContent = jobs.filter(j => ['starting', 'running'].includes(j.status)).length || '';
    $('#budget-label').textContent = `${bytes(p.disk_used)} / ${bytes(p.disk_bytes)} · ${p.cost===null?'Cost unavailable':'$'+p.cost.toFixed(2)} / $${p.budget_usd}`;
    const visible = messages.filter(m => m.channel === state.channel);
    const el = $('#messages');
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 100;
    const previous = el.dataset.channel;
    const html = groupMessages(visible).map(row => renderMessage(row.message, row.intentions, row.intentOnly)).join('');
    $('#toggle-intentions').textContent = state.showIntentions ? 'Hide intentions' : 'Show intentions';
    $('#toggle-intentions').setAttribute('aria-pressed', String(state.showIntentions));
    if (el.innerHTML !== html) {
        el.innerHTML = html;
        if (atBottom || previous !== state.channel) el.scrollTop = el.scrollHeight
    }
    el.dataset.channel = state.channel;
    $('#empty').classList.toggle('hidden', messages.length > 0);
    if (!messages.length) {
        $('#empty').innerHTML = '<div class="empty-mark">↗</div><div class="eyebrow">YOUR PROJECT IS OPEN</div><h2>The first idea<br>can come from you.</h2><p>Share your goal in the room.<br>Your director is ready to join you.</p>'
    }
    $('#team').innerHTML = agents.filter(a => a.status !== 'closed' || state.archived).map(renderAgent).join('') +
        (agents.some(a => a.status === 'closed') ? `<button class="archive-toggle" data-action="archives">${state.archived?'Hide':'Show'} archived agents</button>` : '');
    const open = questions.filter(q => q.status === 'open');
    $('#question-strip').innerHTML = open.map(q => `<div class="question-card"><strong>${esc(name(q.agent_id))} ${q.blocking?'is waiting for your decision':'has a question for you'}</strong><p>${esc(q.question)}</p><div class="question-options">${q.options.map((o,i)=>`<button data-answer="${q.id}" data-option="${i}">${esc(o)}</button>`).join('')}<button data-reply="${q.id}">Write an answer ↗</button></div></div>`).join('');
    const changes = agents.reduce((s, a) => s + (a.changes?.created.length || 0) + (a.changes?.modified.length || 0), 0);
    $('#project-pulse').innerHTML = `<div class="pulse-row"><span>Questions for you</span><strong>${open.length}</strong></div><div class="pulse-row"><span>Completed commands</span><strong>${jobs.filter(j=>j.status==='completed').length}</strong></div><div class="pulse-row"><span>Available agents</span><strong>${agents.filter(a=>a.status==='idle').length}</strong></div><div class="pulse-row"><span>Reported changes*</span><strong>${changes}</strong></div><small style="margin-top:10px;font-size:9px">* Work intervals may overlap.</small>`;
    renderReply();
}

function groupMessages(messages) {
    const rows = [];
    const pending = new Map();
    for (const m of messages) {
        // Do not associate an earlier intention with a reply to a new human message.
        if (m.sender === 'human') pending.clear();
        if (m.kind === 'update' && !['human', 'system'].includes(m.sender)) {
            let row = pending.get(m.sender);
            if (!row) {
                row = {message: m, intentions: [], intentOnly: true};
                rows.push(row);
                pending.set(m.sender, row);
            }
            row.intentions.push(m);
        } else {
            const previous = pending.get(m.sender);
            if (previous) previous.attached = true;
            rows.push({message: m, intentions: previous?.intentions || [], intentOnly: false});
            pending.delete(m.sender);
        }
    }
    return rows.filter(row => !row.attached);
}

function renderIntentions(intentions) {
    if (!intentions.length) return '';
    const key = intentions[0].id;
    const expanded = state.intentionOverrides.get(key) ?? state.showIntentions;
    const label = intentions.length > 1 ? `Intentions · ${intentions.length}` : 'Intention';
    return `<div class="intentions"><button type="button" class="intention-toggle" data-intention="${esc(key)}" aria-expanded="${expanded}" aria-controls="intentions-${esc(key)}" title="Public intentions stated by the agent"><span aria-hidden="true">${expanded?'⌄':'›'}</span> ${label}</button><div id="intentions-${esc(key)}" class="intention-content ${expanded?'':'hidden'}">${intentions.map(m => `<div class="message-text intention-text">${markdown(m.text)}</div>`).join('')}</div></div>`;
}

function renderMessage(m, intentions = [], intentOnly = false) {
    if (m.sender === 'system') return `<div class="system-message"><span>⌁</span><span>${esc(m.text)}</span></div>`;
    const human = m.sender === 'human';
    const a = agent(m.sender);
    const time = new Date(m.created * 1000).toLocaleTimeString('en-GB', {
        hour: '2-digit',
        minute: '2-digit'
    });
    const kinds = {
        decision: 'DECISION',
        idea: 'IDEA',
        assignment: 'TASK',
        result: 'SUMMARY',
        question: 'QUESTION',
        answer: 'ANSWER'
    };
    const changes = m.changes || (m.text === a?.summary ? a.changes : null);
    const validation = m.validation || a?.validation;
    const hasChanges = changes && (changes.created.length + changes.modified.length + changes.deleted.length > 0);
    let footer = '';
    if (m.kind === 'result' && changes && (hasChanges || validation === 'reported')) {
        footer = `<div class="result-footer"><span>${changes.created.length} created</span><span>${changes.modified.length} modified</span><span class="plus">+${changes.added_lines}</span><span class="minus">−${changes.removed_lines}</span><span>${validation === 'reported' ? 'Validation linked' : 'Validation not established'}</span></div>`;
    }
    const badge = m.kind === 'result' && !footer ? '' : kinds[m.kind];
    const compact = m.kind === 'result' && m.text.length <= 400 && !m.text.includes('```');
    return `<article class="message ${human ? 'human' : ''} kind-${esc(m.kind)} ${intentOnly?'intent-only':''} ${compact?'compact-result':''}" data-message-id="${esc(m.id)}">${avatar(m.sender)}<div class="message-body"><div class="message-meta"><strong>${esc(name(m.sender))}</strong>${badge ? `<span class="message-label">${badge}</span>` : ''}<time>${time}</time></div>${renderIntentions(intentions)}${intentOnly?'':`<div class="message-text">${markdown(m.text)}</div>${footer}`}</div></article>`;
}

// Existing controller labels are localized at display time; stored history stays intact.
const legacyControllerLabels = {
    "Disponible": "Available",
    "Consolidation du contexte": "Compacting context",
    "Lecture du projet et des messages": "Reading the project and messages",
    "Prépare la prochaine action": "Preparing the next action",
    "Intervention ou reprise nécessaire": "Intervention or resume required",
    "Stockage du projet atteint. Modifiez la limite puis reprenez.": "Project storage limit reached. Update the limit, then resume.",
    "Budget estimé atteint. Modifiez la limite puis reprenez.": "Estimated budget reached. Update the limit, then resume.",
    "Projet en pause": "Project paused",
    "Suit une commande": "Monitoring a command",
    "Inspecte les fichiers": "Inspecting files",
    "Recherche sur le web": "Searching the web",
    "Délègue une tâche": "Delegating a task",
    "Échange avec l’équipe": "Messaging the team",
    "Vous pose une question": "Asking you a question",
    "Attend votre réponse": "Waiting for your answer",
    "Attend l’équipe": "Waiting for the team",
    "Reprise demandée": "Resume requested",
    "Fermé": "Closed",
    "En pause à votre demande": "Paused at your request"
};
function controllerText(value) {
    const text = value || '';
    return legacyControllerLabels[text] ?? text
        .replace(/^Modifie /, 'Editing ')
        .replace(/^Gemini : réponse inexploitable /, 'Gemini: unusable response ')
        .replace(/nouvelle tentative /, 'retry ')
        .replace(/^Gemini : récupération automatique dans (\d+) s, travail conservé$/, 'Gemini: automatic recovery in $1s; work preserved')
        .replace(/^Gemini a bloqué la réponse ; demande à revoir$/, 'Gemini blocked the response; review the request');
}

function renderAgent(a) {
    const dot = a.status === 'working' ? 'working-dot' : a.status === 'failed' ? 'failed-dot' : a.status.startsWith('waiting') || a.status === 'recovering' ? 'waiting-dot' : '';
    return `<div class="agent-card ${state.channel===a.id?'selected':''}"><button class="agent-main" data-agent="${a.id}">${avatar(a.id)}<div><strong>${esc(a.name)}</strong><small>${labels[a.status]||a.status}${a.parent?' · with '+esc(name(a.parent)):''}</small></div><span class="dot ${dot}"></span></button><p class="agent-activity" title="${esc(controllerText(a.error||a.activity))}">${esc(controllerText(a.error||a.activity))}</p><div class="agent-actions"><button data-agent-info="${a.id}">Task</button><button data-rename="${a.id}">Rename</button>${a.status==='closed'?'':`<button data-agent-action="${state.data.project.paused || ['paused','failed'].includes(a.status)?'resume':'pause'}" data-id="${a.id}">${state.data.project.paused?'Resume project':['paused','failed'].includes(a.status)?'Resume':'Pause'}</button>${a.parent?`<button data-agent-action="close" data-id="${a.id}">Close</button>`:''}`}</div></div>`;
}

function renderReply() {
    const q = state.data?.questions.find(q => q.id === state.reply);
    $('#reply-banner').classList.toggle('hidden', !q);
    if (q) $('#reply-banner').innerHTML = `<span>Reply to ${esc(name(q.agent_id))} : ${esc(q.question)}</span><button type="button" data-action="cancel-reply">×</button>`;
}

function showDialog(id) {
    $(id).showModal()
}

function showDrawer(title, html) {
    state.terminal = null;
    $('#drawer-title').textContent = title;
    $('#drawer-content').innerHTML = html;
    if (!$('#drawer').open) showDialog('#drawer')
}
async function showFiles(memory = false) {
    if (!state.pid) return toast('Create a project first.');
    const list = await api(`/projects/${state.pid}/files`);
    const visible = memory ? list.filter(f => ['OBJECTIVE.md', 'STATE.md', 'DECISIONS.md'].includes(f.path) || f.path.startsWith('notes/')) : list;
    showDrawer(memory ? 'Project memory' : 'Files', `<p class="muted">${memory?'Readable, editable documents that agents revisit on every turn.':'Real files in the project folder. Click to read or edit.'}</p><div style="margin-top:18px">${visible.map(f=>`<button class="file-row" data-file="${esc(f.path)}"><span>▤ &nbsp; ${esc(f.path)}</span><small>${bytes(f.bytes)}</small></button>`).join('')||'<p class="muted">No files yet.</p>'}</div>`);
}
async function openFile(path) {
    const data = await api(`/projects/${state.pid}/file?path=${encodeURIComponent(path)}`);
    state.editor = data;
    showDrawer(path, `<div class="editor-bar"><button class="quiet" data-action="files">← All files</button><span class="muted">Editing with concurrent change detection</span></div><textarea id="file-editor" class="editor" spellcheck="false" aria-label="File contents">${esc(data.content)}</textarea><button class="primary" data-action="save-file">Save</button>`);
}

function showActivity() {
    if (!state.data) return toast('Create a project first.');
    showDrawer('Project activity', `<p class="muted" style="margin-bottom:18px">Real commands, output and exit codes. Open a terminal to follow execution.</p>${[...state.data.jobs].reverse().map(j=>`<div class="job-card"><div class="job-meta"><span>${esc(name(j.agent_id))}</span><span>${labels[j.status]||esc(j.status)}${j.exit_code!=null?' · exit '+j.exit_code:''}</span></div><pre>$ ${esc(j.command)}</pre>${j.error?`<p class="notice">${esc(j.error)}</p>`:''}<button data-terminal="${j.id}">Open terminal ↗</button></div>`).join('')||'<p class="muted">No commands have run yet. Room messages appear in the conversation.</p>'}`);
}
async function terminal(jid) {
    const j = state.data.jobs.find(j => j.id === jid);
    showDrawer('Terminal', `<div class="terminal-controls"><button class="quiet" data-action="activity">← Activity</button><span id="terminal-status" class="muted">${esc(labels[j.status])}</span><button class="danger-link" data-stop-job="${jid}">Stop</button></div><p class="muted" style="margin-bottom:14px">${esc(name(j.agent_id))} · $ ${esc(j.command)}</p><pre id="terminal" class="terminal" aria-live="off"></pre><form id="terminal-form" class="terminal-input"><input id="terminal-input" placeholder="Send input to this process…" aria-label="Terminal input"><button class="primary">Send</button></form>`);
    state.terminal = {
        id: jid,
        offset: 0
    };
    await pollTerminal();
}
async function pollTerminal() {
    const t = state.terminal;
    if (!t || !$('#drawer').open) return;
    try {
        const r = await api(`/jobs/${t.id}/output?offset=${t.offset}`);
        if (state.terminal !== t) return;
        t.offset = r.offset;
        const el = $('#terminal');
        if (!el) return;
        const near = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        el.textContent += r.text.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '').replace(/\r/g, '');
        if (el.textContent.length > 200000) el.textContent = el.textContent.slice(-200000);
        if (near) el.scrollTop = el.scrollHeight;
        $('#terminal-status').textContent = labels[r.status] || r.status;
    } catch (e) {
        toast(e.message)
    }
}
setInterval(() => {
    pollTerminal()
}, 1000);
async function settings() {
    if (!state.data) return toast('Create a project first.');
    const p = state.data.project;
    $('#budget-usd').value = p.budget_usd;
    $('#budget-disk').value = p.disk_bytes / 1e9;
    $('#budget-detail').textContent = `${bytes(p.disk_used)} used. Unlimited tokens. Limits are shared by all agents.`;
    $('#pricing-note').textContent = p.cost === null ? 'API pricing is not configured, so the cost limit cannot be enforced yet. Set your contract prices in .env.' : `Estimated cost: $${p.cost.toFixed(4)}. Requests in progress may slightly exceed the limit.`;
    $('#project-path').textContent = p.path;
    showDialog('#settings-dialog');
}
async function action(name) {
    if (name === 'new-project') {
        showDialog('#create-dialog');
        return
    }
    if (name === 'settings') {
        await settings();
        return
    }
    if (name === 'projects') {
        showDrawer('Your projects', '<button class="primary" data-action="new-project">＋ New project</button>' + state.projects.map(p => `<button class="file-row" data-project="${p.id}">${esc(p.name)}</button>`).join(''));
        return
    }
    if (name === 'team') {
        if (!state.data) return toast('Create a project first.');
        showDrawer('Your team', state.data.agents.filter(a => a.status !== 'closed').map(renderAgent).join('') + '<button class="primary" data-action="add-agent">＋ Invite an agent</button>');
        return
    }
    if (name === 'room') {
        state.channel = 'room';
        render();
        return
    }
    if (name === 'cancel-reply') {
        state.reply = null;
        renderReply();
        return
    }
    if (name === 'archives') {
        state.archived = !state.archived;
        render();
        return
    }
    if (!state.pid) return toast('Create a project first.');
    if (name === 'add-agent') showDialog('#agent-dialog');
    if (name === 'files' || name === 'memory') await showFiles(name === 'memory');
    if (name === 'activity') showActivity();
    if (name === 'save-file') {
        const text = $('#file-editor').value;
        await api(`/projects/${state.pid}/file`, 'PUT', {
            path: state.editor.path,
            previous: state.editor.content,
            content: text
        });
        state.editor.content = text;
        toast('File saved. Agents will read the updated version.');
    }
    if (name === 'pause-project' || name === 'resume-project') {
        await api(`/projects/${state.pid}/${name==='pause-project'?'pause':'resume'}`, 'POST');
        $('#settings-dialog').close();
        await refresh()
    }
    if (name === 'delete-project') {
        const typed = prompt(`Permanently delete this project and its files. Type “${state.data.project.name}” to confirm.`);
        if (typed === null) return;
        await api(`/projects/${state.pid}?confirm=${encodeURIComponent(typed)}`, 'DELETE');
        state.stream?.close();
        location.reload()
    }
}
document.addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b) return;
    try {
        if (b.dataset.intention) {
            state.intentionOverrides.set(b.dataset.intention, b.getAttribute('aria-expanded') !== 'true');
            render();
            document.querySelector(`[data-intention="${CSS.escape(b.dataset.intention)}"]`)?.focus({preventScroll: true});
            return;
        }
        if (b.hasAttribute('data-close')) {
            b.closest('dialog').close();
            state.terminal = null
        }
        if (b.dataset.action) await action(b.dataset.action);
        if (b.dataset.project) {
            if ($('#drawer').open) $('#drawer').close();
            await selectProject(b.dataset.project);
        }
        if (b.dataset.agent) {
            if ($('#drawer').open) $('#drawer').close();
            state.channel = b.dataset.agent;
            state.reply = null;
            render();
            $('#message').focus()
        }
        if (b.dataset.kind) {
            state.kind = b.dataset.kind;
            document.querySelectorAll('.kind').forEach(el => el.classList.toggle('active', el === b))
        }
        if (b.dataset.reply) {
            state.reply = b.dataset.reply;
            renderReply();
            $('#message').focus()
        }
        if (b.dataset.answer) {
            const q = state.data.questions.find(x => x.id === b.dataset.answer);
            await api(`/questions/${q.id}/answer`, 'POST', {
                text: q.options[Number(b.dataset.option)]
            });
            await refresh()
        }
        if (b.dataset.agentAction) {
            await api(`/agents/${b.dataset.id}/${b.dataset.agentAction}`, 'POST');
            await refresh()
        }
        if (b.dataset.rename) {
            const n = prompt('New name (no spaces)', name(b.dataset.rename));
            if (n) {
                await api('/agents/' + b.dataset.rename, 'PATCH', {
                    name: n
                });
                await refresh()
            }
        }
        if (b.dataset.agentInfo) {
            const a = agent(b.dataset.agentInfo);
            showDrawer(a.name, `<div class="eyebrow">TASK</div><p class="message-text" style="margin:12px 0 25px">${markdown(a.task)}</p><div class="eyebrow">LATEST SUMMARY</div><p class="message-text" style="margin:12px 0">${markdown(a.summary||'No summary yet.')}</p><div class="eyebrow" style="margin-top:25px">NEXT ACTION</div><p class="message-text">${markdown(a.next_action||'To be specified in the next summary.')}</p><p class="muted" style="margin-top:25px">${a.compactions} context compaction(s). Original histories are preserved.</p>`)
        }
        if (b.dataset.file) await openFile(b.dataset.file);
        if (b.dataset.terminal) await terminal(b.dataset.terminal);
        if (b.dataset.stopJob) {
            await api('/jobs/' + b.dataset.stopJob + '/stop', 'POST');
            toast('Stop requested for the process.')
        }
        if (b.dataset.mention) {
            $('#message').value = $('#message').value.replace(/@[\wÀ-ÿ-]*$/, '@' + b.dataset.mention + ' ');
            $('#mentions').classList.add('hidden');
            $('#message').focus()
        }
    } catch (err) {
        toast(err.message)
    }
});
$('#toggle-intentions').addEventListener('click', () => {
    state.showIntentions = !state.showIntentions;
    state.intentionOverrides.clear();
    localStorage.setItem('lab-show-intentions', String(state.showIntentions));
    if (state.data) render();
});
$('#stop').addEventListener('click', async () => {
    if (!state.pid || state.controlBusy) return;
    const control = chatControl();
    state.controlBusy = true;
    $('#stop').disabled = true;
    try {
        await api(control.path, 'POST');
        toast(control.resume ? 'Resume requested.' : 'Stop requested. Work preserved.');
        await refresh();
    } catch (err) {
        toast(err.message);
    } finally {
        state.controlBusy = false;
        $('#stop').disabled = false;
    }
});
$('#composer').addEventListener('submit', async e => {
    e.preventDefault();
    const text = $('#message').value.trim();
    if (!text || !state.pid) return;
    $('#send').disabled = true;
    try {
        if (state.reply) {
            await api(`/questions/${state.reply}/answer`, 'POST', {
                text
            });
            state.reply = null
        } else {
            await api(`/projects/${state.pid}/messages`, 'POST', {
                text,
                channel: state.channel,
                kind: state.kind,
                targets: state.channel === 'room' ? [] : [state.channel]
            })
        }
        $('#message').value = '';
        $('#message').style.height = 'auto';
        await refresh();
        $('#messages').scrollTop = $('#messages').scrollHeight;
    } catch (err) {
        toast(err.message)
    } finally {
        $('#send').disabled = false
    }
});
$('#message').addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        $('#composer').requestSubmit()
    }
});
$('#message').addEventListener('input', () => {
    const el = $('#message');
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 150) + 'px';
    const m = el.value.match(/@([\wÀ-ÿ-]*)$/);
    const options = m ? state.data.agents.filter(a => a.status !== 'closed' && a.name.toLowerCase().startsWith(m[1].toLowerCase())) : [];
    $('#mentions').classList.toggle('hidden', !options.length);
    $('#mentions').innerHTML = options.map(a => `<button type="button" data-mention="${esc(a.name)}">@${esc(a.name)} <small>${labels[a.status]}</small></button>`).join('');
});
$('#create-form').addEventListener('submit', async e => {
    e.preventDefault();
    const b = e.submitter;
    b.disabled = true;
    try {
        const data = Object.fromEntries(new FormData(e.target));
        const p = await api('/projects', 'POST', data);
        $('#create-dialog').close();
        e.target.reset();
        await projects();
        await selectProject(p.id)
    } catch (err) {
        toast(err.message)
    } finally {
        b.disabled = false
    }
});
$('#agent-form').addEventListener('submit', async e => {
    e.preventDefault();
    const b = e.submitter;
    b.disabled = true;
    try {
        await api(`/projects/${state.pid}/agents`, 'POST', Object.fromEntries(new FormData(e.target)));
        $('#agent-dialog').close();
        e.target.reset();
        await refresh()
    } catch (err) {
        toast(err.message)
    } finally {
        b.disabled = false
    }
});
$('#budget-form').addEventListener('submit', async e => {
    e.preventDefault();
    try {
        await api(`/projects/${state.pid}/budget`, 'PUT', {
            budget_usd: Number($('#budget-usd').value),
            disk_bytes: Math.round(Number($('#budget-disk').value) * 1e9)
        });
        await refresh();
        toast('Limits saved. You can resume the project.')
    } catch (err) {
        toast(err.message)
    }
});
$('#drawer').addEventListener('close', () => {
    state.terminal = null
});
document.addEventListener('submit', async e => {
    if (e.target.id !== 'terminal-form') return;
    e.preventDefault();
    try {
        await api(`/jobs/${state.terminal.id}/input`, 'POST', {
            text: $('#terminal-input').value + '\n'
        });
        $('#terminal-input').value = ''
    } catch (err) {
        toast(err.message)
    }
});
(async () => {
    try {
        state.health = await api('/health');
        $('#model-label').textContent = state.health.model;
        $('#connection').textContent = 'Connected';
        $('#connection-dot').classList.add('online');
        await projects();
        const previous = localStorage.getItem('lab-project');
        const p = state.projects.find(p => p.id === previous) || state.projects.at(-1);
        if (p) await selectProject(p.id)
    } catch (e) {
        $('#connection').textContent = 'Offline';
        toast(e.message)
    }
})();
