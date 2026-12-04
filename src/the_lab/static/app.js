'use strict';
const $ = (s) => document.querySelector(s);
const state = {
    pid: null,
    selectionEpoch: 0,
    sendDraft: null,
    modelAgent: null,
    data: null,
    projects: [],
    channel: 'room',
    privateAgent: null,
    kind: 'message',
    reply: null,
    messageReply: null,
    threadMessages: [],
    openThread: null,
    stream: null,
    health: null,
    terminal: null,
    activityOpen: false,
    teamOpen: false,
    connected: false,
    editor: null,
    explorerOpen: false,
    memoryQuery: '',
    memoryKind: 'note',
    memoryPerspective: '',
    memoryOffset: 0,
    quotaDrafts: {},
    archived: false,
    sleeping: false,
    collapsedTeams: new Set(),
    controlBusy: false,
    sending: false,
    showWorkingNotes: localStorage.getItem('lab-show-working-notes') === 'true',
    workingNotesOverrides: new Map(),
    conversationQuery: '',
    discussionFilter: 'open',
    discussionOffset: 0,
    discussionsOpen: null,
    resourcesOpen: false,
    resourceOffset: 0
};
const labels = {
    working: 'Working',
    recovering: 'Model recovery',
    idle: 'Idle',
    sleeping: 'Sleeping',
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

function channelParticipants(channel = state.channel) {
    return channel === 'room' ? [] : channel.startsWith('dm:') ? channel.split(':').slice(1) : ['human', channel];
}

function focusedAgent() {
    const ids = channelParticipants().filter(id => id !== 'human');
    return ids.includes(state.privateAgent) ? state.privateAgent : ids[0];
}

function chatControl() {
    const p = state.data.project;
    const a = agent(state.channel === 'room' ? p.director : focusedAgent());
    if (p.paused) return {path: `/projects/${state.pid}/resume`, resume: true, title: 'Resume the whole team'};
    if (a && ['paused', 'failed'].includes(a.status)) return {path: `/agents/${a.id}/resume`, resume: true, title: 'Resume this agent and its subagents'};
    return {path: state.channel === 'room' ? `/projects/${state.pid}/pause` : `/agents/${focusedAgent()}/pause`, resume: false, title: state.channel === 'room' ? 'Pause the whole team' : 'Pause this agent and its subagents'};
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
    workspaceExplorer.render();
}
async function selectProject(pid) {
    const selectionEpoch = ++state.selectionEpoch;
    fileWorkbench.hide();
    state.stream?.close();
    state.connected = false;
    state.activityOpen = false;
    state.pid = pid;
    labWorkbench.changeProject();
    projectAssets.load(pid).then(() => { if (state.pid === pid && state.data?.project.id === pid) render(); }).catch(error => toast(error.message));
    workspaceExplorer.projects.add(pid);
    workspaceExplorer.refresh(pid);
    state.channel = 'room';
    $('#mentions').classList.add('hidden');
    state.reply = null;
    state.messageReply = null;
    state.archived = false;
    state.memoryQuery = '';
    state.memoryKind = 'note';
    state.memoryOffset = 0;
    state.memoryPerspective = '';
    state.discussionFilter = 'open';
    state.discussionOffset = 0;
    state.resourcesOpen = false;
    state.resourceOffset = 0;
    localStorage.setItem('lab-project', pid);
    renderProjects();
    await refresh();
    if (selectionEpoch !== state.selectionEpoch || pid !== state.pid || state.data?.project.id !== pid) return;
    const eventPath = `/api/projects/${pid}/events?after=${state.data.event_cursor || 0}`;
    state.stream = new EventSource(eventPath);
    state.stream.onopen = () => {
        if (selectionEpoch !== state.selectionEpoch) return;
        state.connected = true;
        refresh().catch(e => toast(e.message));
        $('#connection').textContent = 'Connected · live';
        $('#connection-dot').classList.add('online')
    };
    state.stream.onerror = () => {
        if (selectionEpoch !== state.selectionEpoch) return;
        state.connected = false;
        renderWorkStatus();
        $('#connection').textContent = 'Reconnecting…';
        $('#connection-dot').classList.remove('online')
    };
    state.stream.onmessage = event => {
        if (selectionEpoch !== state.selectionEpoch) return;
        try {
            const kind = JSON.parse(event.data).kind;
            if (kind.startsWith('asset.')) projectAssets.load(pid).then(() => { if (state.pid === pid && state.data?.project.id === pid) render(); }).catch(error => toast(error.message));
            if (['file.changed','tool.started','tool.completed','resource.updated','job.updated'].includes(kind)) workspaceExplorer.schedule();
        } catch { /* A reconnect will refresh the snapshot. */ }
        // Throttle: a continuous event stream must never postpone rendering forever.
        if (!refresh.timer) refresh.timer = setTimeout(() => {
            refresh.timer = null;
            refresh().catch(e => toast(e.message));
        }, 120)
    };
}
async function refresh() {
    if (!state.pid) return;
    const pid = state.pid, channel = state.channel;
    if (refresh.pending?.pid === pid && refresh.pending.channel === channel) { refresh.pending.again = true; return refresh.pending.promise; }
    const promise = (async () => {
        const data = await api(`/projects/${pid}?${new URLSearchParams({channel})}`);
        if (pid !== state.pid || channel !== state.channel || refresh.pending?.promise !== promise) return;
        state.data = data;
        state.lastSnapshotAt = Date.now();
        render();
    })();
    refresh.pending = {pid, channel, promise};
    try { await promise; }
    finally {
        if (refresh.pending?.promise === promise) {
            const again = refresh.pending.again;
            refresh.pending = null;
            if (again && state.pid === pid && state.channel === channel) setTimeout(() => refresh().catch(e => toast(e.message)), 150);
        }
    }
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
    const colleague = direct ? agent(focusedAgent()) : null;
    const pair = state.channel.startsWith('dm:');
    const conversationName = channelParticipants().map(name).join(' ↔ ');
    $('#channel-name').textContent = direct ? conversationName : 'Shared room';
    $('#room-eyebrow').textContent = direct ? 'DIRECT CONVERSATION' : 'YOUR SHARED SPACE FOR IDEAS';
    $('#room-title').textContent = pair ? conversationName : direct ? `With ${colleague?.name}` : 'The room';
    $('#room-subtitle').textContent = pair ? `Read-only exchange between agents. Your messages go privately to ${colleague?.name} only.` : direct ? 'Ask a question, share an idea or redirect their work.' : 'Share ideas. Compare approaches. Decide together.';
    const chats = $('#private-chats');
    chats.classList.toggle('hidden', !direct);
    const conversations = (state.data.conversations || []).filter(c => c.participants.includes(colleague?.id));
    chats.innerHTML = direct ? conversations.map(c => `<button type="button" data-chat-channel="${esc(c.channel)}" aria-pressed="${c.channel === state.channel}">${esc(c.participants.map(name).join(' ↔ '))}</button>`).join('') : '';
    $('#back-room').classList.toggle('hidden', !direct);
    const active = agents.filter(a => a.status === 'working').length;
    const recovering = agents.filter(a => a.status === 'recovering').length;
    $('#project-status').textContent = p.paused ? 'Project paused' : active ? `${active} agent${active>1?'s':''} working` : recovering ? `${recovering} agent${recovering>1?'s':''} recovering from a model issue` : 'Ready when you are';
    $('#project-status').classList.toggle('paused', p.paused);
    const pauseNotice = $('#pause-notice');
    pauseNotice.classList.toggle('hidden', !p.paused || !(p.pause_cause === 'budget' || p.budget_reason));
    pauseNotice.innerHTML = p.paused && (p.pause_cause === 'budget' || p.budget_reason)
        ? `<span>${esc(p.budget_reason || 'Limits no longer block this project. Resume when ready.')}</span><button class="quiet" data-action="settings">Adjust limits</button>` : '';
    $('#message').disabled = false;
    $('#send').disabled = state.sending;
    const control = chatControl();
    $('#stop').disabled = state.controlBusy || ['closed','sleeping'].includes(colleague?.status);
    $('#stop').title = control.title;
    $('#stop').textContent = control.resume ? '▶ Resume' : '■ Stop';
    $('#routing-hint').textContent = direct ? `Private message to ${colleague?.name} only${colleague?.status==='sleeping'?' · wakes them for this request':''}` : 'Without an @mention, the director replies. Sleeping agents stay asleep.';
    $('#message').placeholder = direct ? `Message ${colleague?.name} privately…` : 'An idea, a question, a direction… @ to address an agent.';
    $('#running-count').textContent = jobs.filter(j => ['starting', 'running'].includes(j.status)).length || '';
    $('#budget-label').textContent = `${bytes(p.disk_used)} / ${bytes(p.disk_bytes)} · ${p.cost===null?'Cost unavailable':'$'+p.cost.toFixed(2)} / $${p.budget_usd}`;
    const visible = [...new Map(messages.filter(m => m.channel === state.channel && m.kind !== 'job'
        && (direct || !m.progress_ref)).map(m => [m.id, m])).values()]
        .sort((a, b) => a.created - b.created || a.id.localeCompare(b.id));
    const el = $('#messages');
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 100;
    const previous = el.dataset.channel;
    const html = conversationRows(visible).map(row => row.notes ? renderWorkingNotes(row.notes) : renderMessage(row.message)).join('');
    $('#toggle-working-notes').textContent = state.showWorkingNotes ? 'Hide progress details' : 'Show progress details';
    $('#toggle-working-notes').setAttribute('aria-pressed', String(state.showWorkingNotes));
    $('#toggle-working-notes').title = 'Expand earlier progress and observed actions; discussions always stay visible';
    projectAssets.renderConversation(el, html, {scroll: atBottom || previous !== state.channel});
    el.dataset.channel = state.channel;
    $('#empty').classList.toggle('hidden', visible.length > 0);
    if (!visible.length) {
        $('#empty').innerHTML = direct
            ? `<div class="empty-mark">↗</div><div class="eyebrow">DIRECT CONVERSATION</div><h2>Talk with ${esc(colleague?.name)}.</h2><p>This conversation is visible to you and this agent.<br>Ask a question or share a direction.</p>`
            : '<div class="empty-mark">↗</div><div class="eyebrow">YOUR PROJECT IS OPEN</div><h2>The first idea<br>can come from you.</h2><p>Share your goal in the room.<br>Your director is ready to join you.</p>'
    }
    updateCards($('#team'), renderTeamTree());
    const open = questions.filter(q => !pair && q.status === 'open' && ((q.channel || 'room') === state.channel
        || (q.channel || '').startsWith('dm:') && q.agent_id === state.channel));
    const questionStrip = $('#question-strip');
    const signature = JSON.stringify(open);
    if (questionStrip.dataset.signature !== signature) {
        const focused = document.activeElement?.dataset.quotaValue;
        questionStrip.innerHTML = open.map(renderQuestion).join('');
        questionStrip.dataset.signature = signature;
        if (focused) document.getElementById('quota-value-'+focused)?.focus();
    }

    const changes = agents.reduce((s, a) => s + changeCount(a.changes, 'created') + changeCount(a.changes, 'modified'), 0);
    $('#project-pulse').innerHTML = `<div class="pulse-row"><span>Questions for you</span><strong>${questions.filter(q => q.status === 'open').length}</strong></div><div class="pulse-row"><span>Completed commands</span><strong>${jobs.filter(j=>j.status==='completed').length}</strong></div><div class="pulse-row"><span>Available agents</span><strong>${agents.filter(a=>a.status==='idle').length}</strong></div><div class="pulse-row"><span>Reported changes*</span><strong>${changes}</strong></div><small style="margin-top:10px;font-size:9px">* Work intervals may overlap.</small>`;
    renderReply();
    renderModelSelection();
    projectAssets.renderDrafts();
    renderWorkStatus();
    fileWorkbench.syncBreadcrumb();
    if (state.activityOpen && $('#drawer').open) showActivity();
    if (state.teamOpen && $('#drawer').open) renderTeamDrawer();
    if (state.openThread && $('#drawer').open && !state.threadPending) {
        showThread(state.openThread.id, state.openThread.before, true, state.openThread.channel).catch(e=>toast(e.message));
    }
    if (state.discussionsOpen && $('#drawer').open && !state.discussionsPending) {
        showDiscussions(state.discussionOffset, true).catch(e=>toast(e.message));
    }
    if (state.resourcesOpen && $('#drawer').open && !state.resourcesPending) {
        showResources(state.resourceOffset, true).catch(e=>toast(e.message));
    }
}

function renderQuestion(q) {
    if (q.kind === 'context') {
        const usage = agent(q.agent_id)?.context_usage;
        const detail = usage ? `${fmt(usage.input_tokens)} input tokens · ${fmt(usage.input_limit)} usable · ${fmt(usage.output_reserve)} reserved for the response` : 'Working context is full.';
        return `<div class="question-card"><strong>${esc(name(q.agent_id))} needs context capacity</strong><p>${esc(detail)}</p><p>Original history is preserved. This is a context limit, not your spending budget. Review the settings, then retry this agent. Leaving this card open keeps it waiting.</p><div class="question-options"><button data-context-agent="${esc(q.agent_id)}">Review context settings</button><button data-agent-action="retry_context" data-id="${esc(q.agent_id)}">Retry agent</button></div></div>`;
    }
    if (q.kind !== 'quota') return `<div class="question-card"><strong>${esc(name(q.agent_id))} ${q.blocking?'is waiting for your decision':'has a question for you'}</strong><p>${esc(q.question)}</p><div class="question-options">${q.options.map((o,i)=>`<button data-answer="${q.id}" data-option="${i}">${esc(o)}</button>`).join('')}<button data-reply="${q.id}">Write an answer ↗</button></div></div>`;
    const step = ['max_agents','max_jobs'].includes(q.quota_key) ? 1 : .01;
    const max = q.quota_key === 'max_agents' ? 32 : q.quota_key === 'max_jobs' ? 64 : '';
    const canIncrease = !max || q.limit < max;
    const value = state.quotaDrafts[q.id] ?? q.proposed/q.scale;
    return `<div class="question-card quota-card" data-quota-card="${q.id}"><strong>${esc(name(q.agent_id))} needs your decision</strong><small class="muted">Automatic limit detection · no model call required</small><p>${esc(q.question)}</p>${canIncrease?`<label class="quota-limit">New limit ${esc(q.unit)}<input id="quota-value-${q.id}" data-quota-value="${q.id}" aria-label="New quota limit ${esc(q.unit)}" type="number" min="${step}" step="${step}" ${max?`max="${max}"`:''} value="${esc(String(value))}" required></label>`:'<p class="muted">The supported local capacity ceiling has been reached.</p>'}<div class="question-options">${canIncrease?`<button data-quota-decision="increase" data-quota-id="${q.id}">${q.blocking?'Increase & resume':'Increase limit'}</button>`:''}<button data-quota-decision="keep" data-quota-id="${q.id}">Keep current limit</button><button data-quota-decision="pause" data-quota-id="${q.id}">Pause project</button></div>${q.blocking?'<small class="muted">Resumes only when all budget limits allow it. A manual pause is preserved.</small>':''}</div>`;
}

function isWorkingNote(m) {
    // Classification comes from the publication path, never from interpreting prose.
    return !['human', 'system'].includes(m.sender) && (m.kind === 'update' || m.purpose === 'progress');
}

function conversationRows(messages) {
    const rows = [];
    for (const message of messages) {
        if (!isWorkingNote(message)) rows.push({message});
        else {
            const previous = rows.at(-1)?.notes;
            // Never move updates across a conversation or another agent's work.
            if (previous && previous[0].sender === message.sender && previous[0].channel === message.channel) previous.push(message);
            else rows.push({notes: [message]});
        }
    }
    return rows;
}

function renderObservedAction(m) {
    const action = m.observed_action;
    if (!action) return '';
    const job = action.job_id && state.data.jobs.find(j => j.id === action.job_id);
    const status = job?.status || action.job_status || action.status;
    const exit = job?.exit_code ?? action.exit_code;
    const caption = {returned: 'Tool returned', failed: 'Failed', running: 'Running', starting: 'Starting',
        completed: 'Command completed', stopped: 'Stopped', interrupted: 'Interrupted'}[status] || status;
    return `<div class="observed-action" data-action-call="${esc(action.call_id)}"><span class="message-label">Action</span><code>${esc(action.tool)}</code><span>${esc(caption)}${exit != null ? ` · exit ${esc(exit)}` : ''}</span>${action.job_id ? `<button class="quiet" data-terminal="${esc(action.job_id)}">Terminal ↗</button>` : ''}<small>Observed by the harness · execution status, not a correctness verdict</small></div>`;
}

function renderWorkingNotes(entries) {
    const first = entries[0], latest = entries.at(-1);
    const key = `${state.pid}:${state.channel}:${first.id}`;
    const expanded = state.workingNotesOverrides.get(key) ?? state.showWorkingNotes;
    const target = `working-notes-${first.id}`;
    const time = m => new Date(m.created * 1000).toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
    const hasDetails = entries.length > 1 || entries.some(m => m.observed_action);
    const earlier = expanded ? entries.slice(0, -1).map(m => `<div class="working-note" data-message-id="${esc(m.id)}"><time>${time(m)}</time><div class="message-text">${markdown(m.text)}</div>${renderObservedAction(m)}</div>`).join('') : '';
    return `<article class="message working-notes" data-notes-agent="${esc(first.sender)}" data-progress-start="${esc(first.id)}">${avatar(first.sender)}<div class="message-body"><div class="message-meta"><strong>${esc(first.sender_name || name(first.sender))}</strong><span class="message-label">Progress</span><time>${time(latest)}</time></div><div class="progress-latest" data-message-id="${esc(latest.id)}"><div class="message-text">${markdown(latest.text)}</div></div>${hasDetails ? `<button class="working-notes-toggle quiet" data-working-notes="${esc(key)}" aria-expanded="${expanded}" aria-controls="${target}" title="Agent-written updates and available execution receipts"><span aria-hidden="true">${expanded ? '⌄' : '›'}</span>${entries.length > 1 ? `${entries.length} updates · ` : ''}Details</button>` : ''}<div id="${target}" class="working-notes-content ${expanded && hasDetails ? '' : 'hidden'}">${earlier}${expanded ? renderObservedAction(latest) : ''}</div></div></article>`;
}

function renderTeamDrawer() {
    const container = $('#drawer-content');
    const top = $('#drawer').scrollTop;
    updateCards(container, renderTeamTree('drawer') + '<button class="primary" data-action="add-agent">＋ Invite an agent</button>');
    $('#drawer').scrollTop = top;
}

function renderTeamTree(surface = 'sidebar') {
    const agents = state.data.agents;
    const byId = new Map(agents.map(a => [a.id, a]));
    const visible = new Set(agents.filter(a =>
        a.status === 'sleeping' ? state.sleeping : a.status === 'closed' ? state.archived : true
    ).map(a => a.id));
    // Preserve ancestry when a visible descendant has a hidden sleeping/archived parent.
    for (const id of [...visible]) {
        const visited = new Set([id]);
        let parent = byId.get(id)?.parent;
        while (byId.has(parent) && !visited.has(parent)) {
            visited.add(parent);
            visible.add(parent);
            parent = byId.get(parent).parent;
        }
    }
    const children = new Map();
    for (const a of agents) {
        if (!children.has(a.parent)) children.set(a.parent, []);
        children.get(a.parent).push(a);
    }
    const rendered = new Set();
    const renderNode = (a, depth = 0) => {
        if (!visible.has(a.id) || rendered.has(a.id)) return '';
        rendered.add(a.id);
        const descendants = (children.get(a.id) || []).filter(c => visible.has(c.id) && !rendered.has(c.id));
        const key = `${state.pid}:${a.id}`;
        const collapsed = state.collapsedTeams.has(key);
        const branchId = `team-${surface}-${a.id}`;
        // Render descendants even when folded: status updates do not lose the branch state.
        const branch = descendants.map(c => renderNode(c, depth + 1)).join('');
        const toggle = branch ? `<button class="team-branch-toggle" data-team-branch="${esc(a.id)}" aria-expanded="${!collapsed}" aria-controls="${esc(branchId)}" aria-label="${collapsed?'Expand':'Collapse'} ${esc(a.name)}'s subagents"><span aria-hidden="true">${collapsed?'›':'⌄'}</span> ${descendants.length} subagent${descendants.length===1?'':'s'}</button>` : '';
        return `<li class="team-node" data-team-node="${esc(a.id)}" data-team-parent="${esc(a.parent || '')}">${renderAgent(a)}${toggle}${branch ? `<ul id="${esc(branchId)}" class="team-children ${collapsed?'hidden':''}" style="--team-indent:${depth < 3 ? 10 : 0}px" aria-label="${esc(a.name)}'s subagents">${branch}</ul>` : ''}</li>`;
    };
    let tree = agents.filter(a => !a.parent || !byId.has(a.parent)).map(a => renderNode(a)).join('');
    // Keep malformed legacy links visible without recursing forever.
    tree += agents.filter(a => visible.has(a.id) && !rendered.has(a.id)).map(a => renderNode(a)).join('');
    const sleeping = agents.filter(a=>a.status==='sleeping').length;
    const archived = agents.filter(a=>a.status==='closed').length;
    return `<ul class="team-tree" aria-label="Team hierarchy">${tree}</ul><div class="team-filters">${sleeping ? `<button class="archive-toggle" data-action="sleepers" aria-expanded="${state.sleeping}">Sleeping agents · ${sleeping} ${state.sleeping?'⌄':'›'}</button>` : ''}${archived ? `<button class="archive-toggle" data-action="archives" aria-expanded="${state.archived}">${state.archived?'Hide':'Show'} archived agents · ${archived}</button>` : ''}</div>`;
}

function updateCards(container, html) {
    if (container.innerHTML === html) return;
    container.innerHTML = html;
}

function messagePreview(text) {
    const node = document.createElement('div');
    node.innerHTML = markdown(text);
    node.querySelectorAll('.katex-mathml').forEach(el => el.remove());
    return node.textContent.replace(/\s+/g, ' ').trim();
}

function renderMessage(m) {
    if (m.sender === 'system') return `<div class="system-message"><span>⌁</span><span>${esc(m.text)}</span></div>`;
    const human = m.sender === 'human';
    const a = agent(m.sender);
    const time = new Date(m.created * 1000).toLocaleTimeString('en-GB', {
        hour: '2-digit',
        minute: '2-digit'
    });
    const kinds = {
        result: 'Summary',
        decision: 'DECISION',
        idea: 'IDEA',
        assignment: 'TASK',
        question: 'QUESTION',
        answer: 'ANSWER'
    };
    const changes = m.changes || (m.text === a?.summary ? a.changes : null);
    const validation = m.validation;
    const hasChanges = changes && ['created', 'modified', 'deleted'].some(kind => changeCount(changes, kind) > 0);
    let footer = '';
    if (m.kind === 'result' && changes && (hasChanges || validation === 'reported')) {
        footer = `<div class="result-footer"><span>${changeCount(changes, 'created')} created</span><span>${changeCount(changes, 'modified')} modified</span><span>${changeCount(changes, 'deleted')} deleted</span><span class="plus">+${changes.added_lines || 0}</span><span class="minus">−${changes.removed_lines || 0}</span><span>${validation === 'reported' ? 'Checks passed at report time' : 'Validation not established'}</span>${changes.line_counts_partial ? '<span>Line counts exclude large files</span>' : ''}${hasChanges && changes.source ? `<button class="quiet" data-changes="${esc(changes.source)}">View files ↗</button>` : ''}</div>`;
    }
    if (m.kind === 'result') footer += (m.evidence_jobs || []).map(id => {
        const receipt = m.evidence_receipts?.find(r => r.job_id === id);
        return `<button class="check-link" data-terminal="${esc(id)}" title="${esc(receipt?.claim || 'Inspect the actual command and output')}">↗ ${esc(receipt ? checkLabels[receipt.state] : 'Command receipt')}${receipt?.paths.length ? ` · ${receipt.paths.length} files` : ''}</button>`;
    }).join('');
    const thread = m.kind === 'message' && m.reply_to ? `<button class="quiet" data-thread="${esc(m.id)}">↳ In discussion</button>` : '';
    const recipients = (m.targets || []).map(id => name(id)).join(', ');
    const routing = recipients && m.channel === 'room' && m.kind !== 'result'
        ? `<span class="message-routing">To ${esc(recipients)}</span>` : '';
    const discussion = `<div class="discussion-actions">${m.channel.startsWith('dm:') ? '' : `<button class="quiet" data-message-reply="${esc(m.id)}">Reply</button>`}<button class="quiet" data-thread="${esc(m.id)}">Discussion</button></div>`;
    const conversational = m.purpose !== 'progress' && ['message', 'idea', 'decision', 'question', 'answer'].includes(m.kind);
    const badge = m.purpose === 'progress' ? 'Progress' : m.kind === 'update' ? 'Progress' : kinds[m.kind] || (conversational ? 'Chat' : '');
    const compact = m.kind === 'result' && m.text.length <= 400 && !m.text.includes('```');
    return `<article class="message ${human ? 'human' : ''} kind-${esc(m.kind)} ${conversational ? 'conversation-message' : ''} ${compact?'compact-result':''}" data-message-id="${esc(m.id)}">${avatar(m.sender)}<div class="message-body"><div class="message-meta"><strong>${esc(m.sender_name === 'human' ? 'You' : m.sender_name || name(m.sender))}</strong>${badge ? `<span class="message-label">${badge}</span>` : ''}<time>${time}</time></div>${routing}${thread}<div class="message-text">${markdown(m.text)}</div>${projectAssets.message(m)}${footer}${discussion}</div></article>`;
}

function changeCount(changes, operation) {
    return changes?.[operation + '_files'] ?? changes?.[operation]?.length ?? 0;
}

async function showChanges(source, offset = 0) {
    const pid = state.pid;
    const data = await api(`/projects/${pid}/changes?${new URLSearchParams({source, offset})}`);
    if (pid !== state.pid) return;
    const summary = data.summary;
    showDrawer('File changes', `<p class="muted">${esc(summary.scope || 'Changes observed during this work interval.')} These are observed changes, not proof that this agent authored every file.</p>
        <p>${changeCount(summary, 'created')} created · ${changeCount(summary, 'modified')} modified · ${changeCount(summary, 'deleted')} deleted</p>
        <a class="quiet" href="/api/projects/${pid}/changes/export?${new URLSearchParams({source})}" download>Download complete inventory · JSON</a>
        <div class="check-files">${data.entries.map(entry => entry.operation === 'deleted'
            ? `<div><small>deleted</small> <code>${esc(entry.path)}</code></div>`
            : `<button class="quiet" data-file="${esc(entry.path)}"><small>${esc(entry.operation)}</small> ${esc(entry.path)}</button>`).join('') || '<p class="muted">No files in this interval.</p>'}</div>
        <div class="editor-bar">${offset ? `<button class="quiet" data-changes="${esc(source)}" data-changes-offset="${Math.max(0, offset - 200)}">← Previous files</button>` : ''}<span>${data.total ? offset + 1 : 0}–${offset + data.entries.length} of ${data.total}</span>${data.next_offset !== null ? `<button class="quiet" data-changes="${esc(source)}" data-changes-offset="${data.next_offset}">More files →</button>` : ''}</div>`);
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

function agentStatus(a) {
    if (a.status === 'idle' && (a.last_turn_ended_at || a.summary)) return 'Turn ended';
    return labels[a.status] || a.status;
}
function elapsed(started) {
    const seconds = Math.max(0, Math.floor(Date.now()/1000 - Number(started)));
    return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds/60)}m ${seconds%60}s`;
}
function agentProgress(a) {
    const jobs = (state.data?.jobs || []).filter(j => j.agent_id === a.id && ['running','starting'].includes(j.status));
    const queued = state.data?.conversation_queue?.[a.id] || 0;
    const parts = [];
    if (jobs.length) parts.push(`<span class="agent-background">${jobs.length} command${jobs.length > 1 ? 's' : ''} running</span>`);
    if (a.status === 'sleeping') parts.push('Memory preserved · explicit wake only');
    else if (a.model_request && a.status === 'working') parts.push(`<span class="request-spinner" aria-hidden="true"></span>${esc(controllerText(a.activity))} · <time data-elapsed="${Number(a.model_request.started)}" aria-live="off">${elapsed(a.model_request.started)}</time>`);
    else if (a.waiting_for && ['waiting_team','waiting_human'].includes(a.status)) parts.push(`Waiting: ${esc(a.waiting_for.reason)} · ${a.waiting_for.listen_room===false?'quiet wait':'listening to the room'}`);
    else if (a.status === 'idle') parts.push(`${agentStatus(a)} · no model request running`);
    else parts.push(esc(controllerText(a.error || a.activity || agentStatus(a))));
    if (queued) parts.push(`<span class="agent-queued">${queued} message${queued > 1 ? 's' : ''} queued${state.data?.project.paused || ['paused','sleeping','closed'].includes(a.status) ? ' · awaiting resume' : ' · next work boundary'}</span>`);
    return parts.join(' · ');
}
function renderWorkStatus() {
    if (!state.data) return;
    const {project, agents, jobs} = state.data;
    const selected = agent(state.channel === 'room' ? project.director : focusedAgent());
    const rows = agents.filter(a => ['working','recovering','failed'].includes(a.status));
    if (selected && !rows.includes(selected)) rows.push(selected);
    const running = jobs.filter(j => ['starting','running'].includes(j.status)).length;
    const el = $('#work-status');
    el.classList.remove('hidden');
    el.innerHTML = `${!state.connected?'<div class="muted">Reconnecting — activity may be out of date.</div>':''}${rows.map(a=>`<div class="work-status-row"><span><strong>${esc(a.name)}</strong> <span>${agentProgress(a)}</span></span>${['idle','failed'].includes(a.status)&&!project.paused?`<button class="quiet" data-agent-action="resume" data-id="${a.id}" ${!state.connected?'disabled':''}>Continue ↗</button>`:''}</div>`).join('')}${running?`<button class="quiet" data-action="activity">${running} command${running>1?'s':''} running · Open activity ↗</button>`:''}`;
}

function renderAgent(a) {
    const dot = a.status === 'working' ? 'working-dot' : a.status === 'failed' ? 'failed-dot' : a.status.startsWith('waiting') || a.status === 'recovering' ? 'waiting-dot' : '';
    const repeated = state.data.command_failures?.[a.id]?.find(f => f.attempts >= 2);
    const recovery = repeated ? `<button class="agent-recovery" data-terminal="${esc(repeated.id)}">Same command failed ${repeated.attempts} times · inspect attempts ↗</button>` : '';
    const busy = ['working','recovering'].includes(a.status) || state.data.jobs.some(j=>j.agent_id===a.id && ['running','starting'].includes(j.status));
    const controls = a.status==='closed' ? '' : a.status==='sleeping'
        ? `<button data-agent-action="wake" data-id="${a.id}">Wake</button><button data-agent-action="archive" data-id="${a.id}">Archive</button>`
        : `<button data-agent-action="${state.data.project.paused || ['idle','paused','failed'].includes(a.status)?'resume':'pause'}" data-id="${a.id}">${state.data.project.paused?'Resume project':a.status==='idle'?'Continue':['paused','failed'].includes(a.status)?'Resume':'Pause'}</button>${a.parent?`<button data-agent-action="sleep" data-id="${a.id}" ${busy?'disabled title="Wait for the handoff and active commands to finish"':''}>Sleep</button><button data-agent-action="archive" data-id="${a.id}" ${busy?'disabled':''}>Archive</button>`:''}`;
    const lifecycle = a.lifecycle ? `<small class="muted">Last ${esc(a.lifecycle.action)} · ${esc(a.lifecycle.actor==='human'?'You':name(a.lifecycle.actor))} · ${new Date(a.lifecycle.at*1000).toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit'})}</small>` : '';
    return `<div class="agent-card ${state.channel===a.id?'selected':''}" data-agent-card="${esc(a.id)}"><button class="agent-main" data-agent="${a.id}">${avatar(a.id)}<div><strong>${esc(a.name)}</strong><small>${esc(agentStatus(a))}${a.parent?' · parent: '+esc(name(a.parent)):''}</small></div><span class="dot ${dot}"></span></button><div class="agent-current"><span class="card-section-label">Current activity</span><div class="agent-activity">${agentProgress(a)}</div>${lifecycle}</div>${recovery}<button class="agent-model-button" data-agent-model="${esc(a.id)}">${esc(agentModelLabel(a))} ▾</button>${a.inference_error ? `<small class="agent-model-error">Model change: ${esc(a.inference_error)}</small>` : ''}<div class="agent-actions"><button data-agent-info="${a.id}">Task</button><button data-notebook="${a.id}">Notes</button><button data-rename="${a.id}">Rename</button>${controls}</div></div>`;
}

function renderReply() {
    const q = state.data?.questions.find(q => q.id === state.reply);
    $('#reply-banner').classList.toggle('hidden', !q && !state.messageReply);
    if (q) $('#reply-banner').innerHTML = `<span>Reply to ${esc(name(q.agent_id))} : ${esc(q.question)}</span><button type="button" data-action="cancel-reply">×</button>`;
    else if (state.messageReply) $('#reply-banner').innerHTML = `<span>Reply to ${esc(state.messageReply.sender_name)} · ${esc(state.messageReply.text.slice(0,120))}</span><button type="button" data-action="cancel-reply">×</button>`;
}

async function showThread(id, before = null, live = false, channel = state.channel) {
    if (!state.health?.collaboration_events) return toast('Restart the controller to activate discussion threads.');
    const previous = state.openThread;
    const pid = state.pid;
    const params = new URLSearchParams({channel, thread: id, limit: 30});
    if (before) params.set('before', before);
    state.threadPending = true;
    const request = Symbol();
    state.threadRequest = request;
    try {
    const page = await api(`/projects/${pid}/conversation?${params}`);
    if (pid !== state.pid || state.threadRequest !== request) return;
    if (live && (!$('#drawer').open || state.openThread !== previous)) return;
    const first = page.messages[0];
    const trackable = first && !['question', 'answer', 'update', 'job', 'event', 'memory', 'control'].includes(first.kind) && first.purpose !== 'progress';
    const tracked = trackable ? (await api(`/projects/${pid}/discussions?${new URLSearchParams({channel, thread: id, status: 'all'})}`)).items[0] : null;
    if (pid !== state.pid || state.threadRequest !== request || live && (!$('#drawer').open || state.openThread !== previous)) return;
    state.threadMessages = page.messages;
    const top = $('#drawer').scrollTop;
    showDrawer('Discussion', `<div class="editor-bar"><button class="quiet" data-action="discussions">← Discussions</button>${tracked ? discussionState(tracked) : ''}</div><p class="muted">${esc(channelLabel(channel))}</p>${tracked?.pending.length ? `<div class="pending-replies">${tracked.pending.map(p=>`<button class="quiet" data-source="message:${esc(p.message)}">Reply awaited · ${esc(name(p.target))}</button>`).join('')}</div>` : ''}${tracked?.message.discussion ? `<p class="muted">${tracked.state==='resolved'?'Closed':'Reopened'} by ${esc(name(tracked.message.discussion.by))} · ${new Date(tracked.message.discussion.at*1000).toLocaleString()}${tracked.message.discussion.message ? ` · <button class="quiet" data-source="message:${esc(tracked.message.discussion.message)}">Closing exchange</button>` : ''}</p>` : ''}${page.next_before?`<button class="quiet" data-thread="${esc(page.thread)}" data-thread-channel="${esc(channel)}" data-thread-before="${esc(page.next_before)}">← Earlier replies</button>`:''}${page.messages.map(m=>renderMessage(m)).join('')}`);
    state.openThread = {id, before, channel};
    if (live) $('#drawer').scrollTop = top;
    } finally { if (state.threadRequest === request) state.threadPending = false; }
}

function showDialog(id) {
    $(id).showModal()
}

function showDrawer(title, html) {
    state.explorerOpen = false;
    state.resourcesOpen = false;
    state.teamOpen = false;
    state.openThread = null;
    state.discussionsOpen = null;
    state.terminal = null;
    state.activityOpen = false;
    $('#drawer-title').textContent = title;
    $('#drawer-content').innerHTML = html;
    projectAssets.hydrate($('#drawer-content'));
    if (!$('#drawer').open) showDialog('#drawer')
}

function channelLabel(channel) {
    if (channel === 'room') return 'Shared room';
    if (channel.startsWith('dm:')) return 'Private · ' + channelParticipants(channel).map(name).join(' ↔ ') + ' · visible to you';
    return `Visible to you and ${name(channel)}`;
}

function discussionState(d) {
    return `<span class="discussion-status">${d.state==='resolved'?'Closed':d.pending_count ? `Awaiting ${d.pending_count} linked ${d.pending_count===1?'reply':'replies'}` : d.requests_count ? 'Replies received · still open' : 'Open discussion'}</span><button class="quiet" data-discussion-state="${d.state==='resolved'?'open':'resolved'}" data-discussion-id="${esc(d.root)}">${d.state==='resolved'?'Reopen':'Close discussion'}</button>`;
}
async function showDiscussions(offset = 0, live = false, channel = state.discussionsOpen?.channel || state.openThread?.channel || state.channel) {
    if (!state.pid) return toast('Create a project first.');
    const previous = state.discussionsOpen, pid = state.pid;
    const filter = state.discussionFilter;
    state.discussionsPending = true;
    let data;
    try { data = await api(`/projects/${pid}/discussions?${new URLSearchParams({channel, status: filter, offset, limit: 30})}`); }
    finally { state.discussionsPending = false; }
    if (pid !== state.pid || filter !== state.discussionFilter || live && (!$('#drawer').open || previous !== state.discussionsOpen)) return;
    const top = $('#drawer').scrollTop;
    const questions = state.data.questions.filter(q=>q.status==='open' && (q.channel || 'room')===channel);
    showDrawer('Discussions', `<p class="muted">${esc(channelLabel(channel))} · Original requests, replies and explicit decisions. A reply received does not mean the issue is resolved.</p>
        ${questions.length ? `<section class="human-decisions"><h3>Needs your input</h3>${questions.map(q=>`<button class="memory-result" data-open-question="${esc(q.id)}"><strong>${esc(name(q.agent_id))}</strong><span>${esc(q.question)}</span></button>`).join('')}</section>` : ''}
        <nav class="discussion-filters" aria-label="Discussion filter">${[['open','Open'],['pending','Awaiting replies'],['decisions','Decisions'],['resolved','Closed'],['all','All']].map(([v,l])=>`<button data-discussion-filter="${v}" aria-pressed="${v===filter}">${l}</button>`).join('')}</nav>
        <div class="discussion-list">${data.items.map(d=>`<article class="discussion-card"><small>${esc(d.message.sender_name || name(d.message.sender))} · ${new Date(d.updated*1000).toLocaleString()} · ${d.message_count} ${d.message_count===1?'message':'messages'}</small><button class="discussion-title" data-thread="${esc(d.root)}" data-thread-channel="${esc(channel)}">${esc(messagePreview(d.message.text))}</button><div class="editor-bar">${discussionState(d)}</div>${d.decisions.length ? `<div class="source-links">${d.decisions.map(id=>`<button class="quiet" data-source="message:${esc(id)}">Decision ↗</button>`).join('')}</div>` : ''}</article>`).join('') || '<p class="muted">No matching discussions.</p>'}</div>
        <div class="editor-bar"><button class="quiet" data-discussion-page="${Math.max(0,offset-30)}" ${offset===0?'disabled':''}>← Previous</button><button class="quiet" data-discussion-page="${offset+30}" ${!data.has_more?'disabled':''}>Next →</button></div>
        <p class="muted">Tracking uses explicit recipients and reply links. Unlinked answers remain in Conversation history. Closing a discussion does not stop an agent or change its mission.</p>`);
    state.discussionOffset = offset;
    state.discussionsOpen = {channel};
    if (live) $('#drawer').scrollTop = top;
}
async function showConversation(before = null) {
    const pid = state.pid, channel = state.channel;
    const params = new URLSearchParams({channel, query: state.conversationQuery, limit: 30});
    if (before) params.set('before', before);
    const page = await api(`/projects/${pid}/conversation?${params}`);
    if (pid !== state.pid || channel !== state.channel) return;
    showDrawer('Conversation history', `<p class="muted">Original exchanges, with authors and timestamps. Message text is complete. Search covers the entire conversation.</p>
        <form id="conversation-search" class="memory-search"><input id="conversation-query" aria-label="Search conversation" placeholder="Find an idea, a disagreement, a result…" value="${esc(state.conversationQuery)}"><button class="primary">Search</button></form>
        <div class="editor-bar"><button class="quiet" data-conversation-latest>Latest</button><a class="quiet" href="/api/projects/${pid}/conversation/export?${new URLSearchParams({channel})}" download>Download raw record · JSONL</a></div>
        ${page.next_before ? `<button class="quiet" data-conversation-before="${esc(page.next_before)}">← Older messages</button>` : '<p class="muted">Beginning of matching history</p>'}
        ${page.messages.map(m => `<article class="memory-exchange"><small>${esc(m.sender_name === 'human' ? 'You' : m.sender_name)} · ${new Date(m.created * 1000).toLocaleString()} · ${esc(m.kind)}</small>${m.kind === 'message' && m.reply_to ? `<button class="quiet" data-source="message:${esc(m.reply_to)}">↳ Source message</button>` : ''}<div class="message-text">${markdown(m.text)}</div></article>`).join('') || '<p class="muted">No messages found.</p>'}`);
}

async function showFiles(memory = false) {
    if (!state.pid) return toast('Create a project first.');
    if (memory) return showMemory();
    workspaceExplorer.projects.add(state.pid);
    showDrawer('Workspace', workspaceExplorer.legend() + workspaceExplorer.tree(state.pid));
    state.explorerOpen = true;
    await workspaceExplorer.refresh();
}
function noteLabel(path) {
    const parts = path.split('/');
    if (parts[0] === 'notes' && parts[1] === 'agents') return `${name(parts[2])} / ${parts.slice(3).join('/')}`;
    return path;
}
async function showMemory(offset = state.memoryOffset) {
    if (!state.pid) return toast('Create a project first.');
    state.memoryOffset = offset;
    const pid = state.pid;
    const params = new URLSearchParams({query: state.memoryQuery, kind: state.memoryKind, perspective: state.memoryPerspective, offset, limit: 30});
    const results = await api(`/projects/${pid}/memory?${params}`);
    if (pid !== state.pid) return;
    showDrawer('Living memory', `<p class="muted">Working context keeps current evidence. Episodes preserve original exchanges and results. The library holds lasting knowledge and reusable procedures. All notes remain free-form and editable.</p>
        <div class="editor-bar"><button class="quiet" data-file="notes/procedures.md">Procedures</button><button class="quiet" data-file="STATE.md">Project knowledge</button></div>
        <details><summary>Agents’ working memory</summary>${state.data.agents.filter(a => !state.memoryPerspective || state.memoryPerspective === a.id).map(a => {
            const c = a.context_usage;
            return `<div class="memory-exchange"><strong>${esc(a.name)}</strong><p class="muted">${c ? `${Number(c.input_tokens).toLocaleString()} input tokens / ${Number(c.input_limit).toLocaleString()} available · ${Number(c.output_reserve).toLocaleString()} reserved for output · ${esc(c.counting)}` : 'Context not measured yet'} · ${a.compactions || 0} compactions</p><button class="quiet" data-source="working:${esc(a.id)}">Inspect working history</button><button class="quiet" data-file="notes/agents/${esc(a.id)}/working.md">Working notes</button></div>`;
        }).join('')}</details>
        <form id="memory-search" class="memory-search"><input id="memory-query" aria-label="Search memory" placeholder="Find an idea, a discussion, a file…" value="${esc(state.memoryQuery)}"><select id="memory-kind" aria-label="Memory sources">${[['','All sources'],['note','Notebooks & library'],['message','Conversations'],['archive','Archived work'],['tool','Original tool results']].map(([v,l])=>`<option value="${v}" ${state.memoryKind===v?'selected':''}>${l}</option>`).join('')}</select><select id="memory-perspective" aria-label="Memory visible to">${[['','Everything you can inspect'],['room','Shared sources only'],...state.data.agents.map(a=>[a.id,`Visible to ${a.name}`])].map(([v,l])=>`<option value="${esc(v)}" ${state.memoryPerspective===v?'selected':''}>${esc(l)}</option>`).join('')}</select><button class="primary">Search</button></form>
        <div class="editor-bar"><span class="muted">${state.memoryQuery?'Matches':'Browse'} · ${results.length ? offset+1 : 0}–${offset+results.length}</span><button class="quiet" data-action="new-note">＋ New note</button></div>
        <div class="memory-results">${results.map(r=>`<button class="memory-result" data-source="${esc(r.source)}"><small>${esc(r.kind==='note'?'NOTE':r.kind==='archive'?'WORK ARCHIVE':r.kind==='tool'?'TOOL RESULT':channelLabel(r.channel))}</small><strong>${esc(r.kind==='note'?noteLabel(r.title):r.kind==='message'?`${r.author_name || name(r.author)} · ${new Date(r.created*1000).toLocaleString()}`:r.title)}</strong><span>${esc(r.excerpt)}</span></button>`).join('')||'<p class="muted">No matching sources. Try fewer words or another source type.</p>'}</div>
        <div class="editor-bar"><button class="quiet" data-memory-page="${Math.max(0,offset-30)}" ${offset===0?'disabled':''}>← Previous</button><button class="quiet" data-memory-page="${offset+30}" ${results.length<30?'disabled':''}>Next →</button></div>
        <p class="muted">Search matches all entered words; it does not infer synonyms. A source visible to an agent is not necessarily in its current context. Notebooks are shared project files, not private diaries. Working notes are explicit explanations, not hidden model reasoning.</p>`);
}
async function openSource(source, offset = 0) {
    if (source.startsWith('file:')) return openFile(source.slice(5));
    const pid = state.pid;
    const data = await api(`/projects/${pid}/memory/read?${new URLSearchParams({source,offset})}`);
    if (pid !== state.pid) return;
    const evidence = sourceLinks(data.links);
    const conversation = data.conversation?.map(m=>`<article class="memory-exchange ${source==='message:'+m.id?'selected':''}"><small>${esc(name(m.sender))} · ${new Date(m.created*1000).toLocaleString()}</small><div class="message-text">${markdown(m.text)}</div><button class="quiet" data-source="message:${esc(m.id)}">Open full message ↗</button></article>`).join('');
    showDrawer(data.kind==='message'?'Conversation source':data.title, `<div class="editor-bar"><button class="quiet" data-action="memory">← Memory</button><code>${esc(source)}</code></div><p class="muted">${esc(channelLabel(data.channel))}${data.created ? ` · ${esc(data.author_name || name(data.author))} · ${new Date(data.created*1000).toLocaleString()}` : ''}</p><div class="source-actions">${askSourceButton(source, data.ask_agent)}${data.kind==='message' ? `<button class="quiet" data-thread="${esc(source.slice(8))}" data-thread-channel="${esc(data.channel)}">Open discussion ↗</button>` : ''}</div><div class="memory-source message-text">${markdown(data.content)}</div><div class="editor-bar">${evidence}</div><div class="editor-bar"><button class="quiet" data-source="${esc(source)}" data-source-offset="${Math.max(0,offset-16000)}" ${offset===0?'disabled':''}>← Previous</button><span class="muted">${offset}–${offset+data.content.length} / ${data.total_chars} characters</span><button class="quiet" data-source="${esc(source)}" data-source-offset="${data.next_offset ?? offset+data.content.length}" ${data.next_offset == null?'disabled':''}>Next →</button></div>${conversation?`<h3>Surrounding conversation</h3>${conversation}`:''}`);
}
function sourceLinks(links = []) {
    return links.map(l=>l.kind==='job' ? `<button class="quiet" data-terminal="${esc(l.source.slice(4))}">Command · ${esc(l.source.slice(4))}</button>` : `<button class="quiet" data-source="${esc(l.source)}">${esc(l.kind==='file' ? noteLabel(l.source.slice(5)) : l.source)} ↗</button>`).join('');
}
function askSourceButton(source, aid) {
    return aid ? `<button class="quiet" data-ask-source="${esc(source)}" data-ask-agent="${esc(aid)}">Ask ${esc(name(aid))} about this ↗</button>` : '';
}
async function askAboutSource(source, aid) {
    if ($('#message').value.trim()) return toast('Send or clear your current draft first.');
    if (!agent(aid) || agent(aid).status === 'closed') return toast('This agent is archived. Its sources remain available.');
    fileWorkbench.hide();
    state.channel = aid;
    state.privateAgent = aid;
    state.reply = null;
    state.messageReply = null;
    state.kind = 'message';
    $('#drawer').close();
    $('#mentions').classList.add('hidden');
    $('#message').value = `About ${source}: what do you know, which evidence supports it, and what is still uncertain?`;
    await refresh();
    $('#message').focus();
    $('#message').select();
}
async function openFile(path, proposed) {
    return fileWorkbench.open(path, proposed);
}
async function showVersions(path) {
    const versions = await api(`/projects/${state.pid}/memory/versions?${new URLSearchParams({path})}`);
    showDrawer('Previous versions', `<button class="quiet" data-file="${esc(path)}">← ${esc(noteLabel(path))}</button><p class="muted">Snapshots are captured when notes are read by memory or saved through THE LAB. Unobserved intermediate terminal edits are not recoverable.</p>${versions.map(v=>`<button class="file-row" data-version="${esc(v.revision)}" data-version-path="${esc(path)}"><span>${new Date(v.observed*1000).toLocaleString()}</span><small>${v.chars} characters · ${v.revision.slice(0,8)}</small></button>`).join('')}`);
}

function showActivity() {
    if (!state.data) return toast('Create a project first.');
    showDrawer('Project activity', `<div class="activity-agents">${state.data.agents.filter(a=>a.status!=='closed').map(a=>`<div class="activity-agent"><strong>${esc(a.name)}</strong><span>${agentProgress(a)}</span></div>`).join('')}</div><p class="muted" style="margin-bottom:18px">Real commands, output and exit codes. Open a terminal to follow execution.</p>${[...state.data.jobs].reverse().map(j=>`<div class="job-card"><div class="job-meta"><span>${esc(name(j.agent_id))}</span><span>${labels[j.status]||esc(j.status)}${j.exit_code!=null?' · exit '+j.exit_code:''}</span></div>${j.purpose?`<p class="muted">${esc(j.purpose)}</p>`:''}<pre>$ ${esc(j.command)}</pre>${j.error?`<p class="notice">${esc(j.error)}</p>`:''}<button data-terminal="${j.id}">Open terminal ↗</button></div>`).join('')||'<p class="muted">No commands have run yet. Room messages appear in the conversation.</p>'}`);
    state.activityOpen = true;
}

const resourceLabels = {in_use: 'Work announced', missing: 'Path missing', published: 'Published for reuse', unverified: 'Present · not published'};
function resourceCards(data) {
    return data.items.map(r=>`<article class="resource-card"><div class="resource-heading"><strong>${esc(r.label)}</strong><span class="resource-status">${esc(resourceLabels[r.status])}</span></div><code>${esc(r.path)}</code>
        ${r.active_claim ? `<p class="resource-owner">${esc(name(r.active_claim.owner))} · ${esc(agent(r.active_claim.owner)?.status || 'Human')}${r.active_claim.job_id ? ' · linked to a supervised command' : ''}</p>` : ''}
        ${r.note ? `<div class="message-text">${markdown(r.note)}</div>` : ''}${r.source ? `<p class="muted">Source: <code>${esc(r.source)}</code></p>` : ''}
        <p class="muted">${r.observed.exists ? `${esc(r.observed.type)}${r.observed.bytes!=null ? ` · ${bytes(r.observed.bytes)}` : ''} · observed on refresh` : esc(r.observed.error || 'No file or directory exists here yet.')}${r.published ? ` · publication declared by ${esc(name(r.published_by))}` : ''}</p>
        <div class="editor-bar">${r.job ? `<button class="quiet" data-terminal="${esc(r.job.id)}">Command · ${esc(labels[r.job.status] || r.job.status)}${r.job.exit_code!=null ? ` · exit ${r.job.exit_code}` : ''} ↗</button>` : ''}${r.observed.type==='file' && !r.path.startsWith('.thelab/') ? `<button class="quiet" data-file="${esc(r.path)}">Open file</button>` : ''}${r.active_claim?.owner && r.active_claim.owner!=='human' ? `<button class="quiet" data-agent="${esc(r.active_claim.owner)}">Talk to ${esc(name(r.active_claim.owner))}</button>` : ''}<button class="quiet" data-resource-edit="${esc(r.id)}">Edit announcement</button>${r.active_claim ? `<button class="quiet" data-resource-release="${esc(r.id)}" ${r.active_claim.job_id ? 'disabled title="Wait for or stop the linked command first"' : ''}>Release announcement</button>` : ''}</div></article>`).join('') || '<p class="muted">No shared resources have been announced yet. Existing files and commands remain visible below.</p>';
}
async function showResources(offset = 0, live = false) {
    if (!state.pid) return toast('Create a project first.');
    const pid = state.pid;
    const request = Symbol();
    state.resourcesRequest = request;
    state.resourcesPending = true;
    try {
        const data = await api(`/projects/${pid}/resources?${new URLSearchParams({offset,limit:30})}`);
        if (pid !== state.pid || state.resourcesRequest !== request || live && (!state.resourcesOpen || !$('#drawer').open)) return;
        const contents = `<section class="resource-section"><h3>Shared Python environments</h3>${data.environments.map(e=>`<div class="resource-environment"><div><strong>${e.shared_default?'Default shared environment':'Python environment'}</strong><code>/project/${esc(e.path)}</code></div>${e.not_created ? '<small>Created on first sandbox execution</small>' : `<button class="quiet" data-resource-packages="${esc(e.path)}">Venv-local packages ↗</button>`}</div>`).join('')}<p class="muted">Agents share the default Python environment. Install commands can use the shared installation lock.</p></section>
            <section class="resource-section"><div class="resource-heading"><h3>Announced resources · ${data.total}</h3><button class="quiet" data-resource-new>＋ Announce a resource</button></div>${resourceCards(data)}</section>
            <section class="resource-section"><h3>Active supervised commands · ${data.jobs.length}</h3>${data.jobs.map(j=>`<div class="resource-job"><strong>${esc(name(j.agent_id))}</strong><p>${esc(j.purpose || j.command)}</p>${j.environment_change ? '<small>Uses the shared installation lock · timeout includes waiting</small>' : ''}<button class="quiet" data-terminal="${esc(j.id)}">Inspect terminal ↗</button></div>`).join('') || '<p class="muted">No active supervised commands.</p>'}</section>
            <section class="resource-section"><h3>Workspace · ${data.workspace_total} root entries</h3><p class="muted">File presence does not establish that a download is complete. Hidden internal folders are excluded; environments are listed above.</p><div class="workspace-entries">${data.workspace_entries.map(e=>e.type==='file' ? `<button class="quiet" data-file="${esc(e.path)}">${esc(e.path)}</button>` : `<code>${esc(e.path)}/</code>`).join('')}</div></section>
            <div class="editor-bar"><button class="quiet" data-resource-page="${Math.max(0,offset-30)}" ${offset===0?'disabled':''}>← Previous</button><button class="quiet" data-resource-page="${offset+30}" ${!data.has_more && !data.workspace_has_more?'disabled':''}>Next →</button></div>`;
        if (live) {
            const scroll = $('#drawer').scrollTop;
            if ($('#resource-overview').innerHTML !== contents) $('#resource-overview').innerHTML = contents;
            $('#drawer').scrollTop = scroll;
        } else {
            showDrawer('Shared resources', `<p class="muted">See existing inputs and work before starting another download, installation or overlapping change. Announcements coordinate the team; they do not lock files.</p><div id="resource-overview">${contents}</div>`);
        }
        state.resourceData = data;
        state.resourcesOpen = true;
        state.resourceOffset = offset;
    } finally { if (state.resourcesRequest === request) state.resourcesPending = false; }
}
function editResource(record = null) {
    showDrawer(record ? 'Edit shared resource' : 'Announce a shared resource', `<p class="muted">Public to the whole team. Published means you declare this path ready for reuse; the harness checks presence, not correctness.</p><form id="resource-form" class="resource-form" data-revision="${record?.revision || ''}"><label>Project path<input name="path" required maxlength="1000" value="${esc(record?.path || '')}" ${record ? 'readonly' : ''} placeholder="data/training or .thelab/venv"></label><label>Label<input name="label" maxlength="120" value="${esc(record?.label || '')}" placeholder="Training dataset"></label><label>Source URL or identifier<input name="source" maxlength="2000" value="${esc(record?.source || '')}"></label><label>What is available, or what are you doing?<textarea name="note" required maxlength="4000" rows="4">${esc(record?.note || '')}</textarea></label><label>Action<select name="operation"><option value="publish">Publish a present resource for reuse</option><option value="claim">Announce work I will do</option></select></label><div class="editor-bar"><button class="primary" type="submit">Save announcement</button><button class="quiet" type="button" data-action="resources">Cancel</button></div><p id="resource-form-result" class="muted" role="status"></p></form>`);
}
async function showPackages(path, offset = 0) {
    const pid = state.pid;
    const data = await api(`/projects/${pid}/resources/packages?${new URLSearchParams({path,offset})}`);
    if (pid !== state.pid) return;
    showDrawer('Venv-local Python packages', `<button class="quiet" data-action="resources">← Resources</button><p class="muted">/project/${esc(data.path)} · ${data.total} distributions · ${new Date(data.observed_at*1000).toLocaleString()}</p><p class="muted">${esc(data.notice)}</p><div class="resource-packages">${data.packages.map(p=>`<div><strong>${esc(p.name)}</strong><code>${esc(p.version)}</code></div>`).join('') || '<p class="muted">No distribution metadata found.</p>'}</div><div class="editor-bar"><button class="quiet" data-resource-packages="${esc(path)}" data-package-offset="${Math.max(0,offset-100)}" ${offset===0?'disabled':''}>← Previous</button><button class="quiet" data-resource-packages="${esc(path)}" data-package-offset="${offset+100}" ${!data.has_more?'disabled':''}>Next →</button></div>`);
}
const checkLabels = {
    passed: 'Declared check passed', failed: 'Check failed', stale: 'Files changed since check',
    changed_during_check: 'Files changed during check', untracked: 'File scope not established',
    undeclared: 'Ordinary command · no check declared', running: 'Check running'
};
function renderJobEvidence(j) {
    const r = j.receipt;
    const previous = j.attempts?.recent || [];
    return `<section class="verification-panel"><strong>${esc(checkLabels[r.state] || r.state)}</strong>${r.claim ? `<p>${esc(r.claim)}</p>` : ''}${r.checked_at ? `<small>Executed ${new Date(r.checked_at * 1000).toLocaleString()} · exit ${esc(r.exit_code)}</small>` : ''}${r.paths.length ? `<p class="muted">Declared source and test files · SHA-256 receipts</p><div class="check-files">${r.paths.map(path => `<button class="quiet" data-file="${esc(path)}" title="${esc(r.revisions[path]?.sha256 || r.revisions[path]?.error || '')}">${esc(path)}</button>`).join('')}</div>` : ''}<small>${esc(r.scope_notice)}</small></section>${previous.length ? `<section class="verification-panel"><strong>${j.attempts.attempts} failed execution(s) of this command</strong><p class="muted">Recent attempts, with full output. Inspect what changed before retrying.</p>${previous.map(attempt => `<button class="check-link" data-terminal="${esc(attempt.id)}">${new Date(attempt.created * 1000).toLocaleTimeString()} · exit ${esc(attempt.exit_code)} · ${esc(attempt.id)}</button>`).join('')}</section>` : ''}`;
}
async function terminal(jid) {
    const pid = state.pid;
    const j = await api(`/jobs/${jid}`);
    if (state.pid !== pid || j.project_id !== pid) return;
    showDrawer('Command & evidence', `<div class="terminal-controls"><button class="quiet" data-action="activity">← Activity</button><span id="terminal-status" class="muted">${esc(labels[j.status])}</span><button class="danger-link" data-stop-job="${jid}">Stop</button></div><p class="muted" style="margin-bottom:14px">${esc(name(j.agent_id))} · $ ${esc(j.command)}</p><div id="job-evidence">${renderJobEvidence(j)}</div><pre id="terminal" class="terminal" aria-live="off"></pre><form id="terminal-form" class="terminal-input"><input id="terminal-input" placeholder="Send input to this process…" aria-label="Terminal input"><button class="primary">Send</button></form>`);
    state.terminal = {id: jid, offset: 0, evidenceFinal: !['starting', 'running'].includes(j.status)};
    await pollTerminal();
}
async function pollTerminal() {
    const t = state.terminal;
    if (!t || !$('#drawer').open || t.pending) return;
    t.pending = true;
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
        if (!t.evidenceFinal && !['starting', 'running'].includes(r.status)) {
            const job = await api(`/jobs/${t.id}`);
            if (state.terminal !== t) return;
            $('#job-evidence').innerHTML = renderJobEvidence(job);
            t.evidenceFinal = true;
        }
    } catch (e) {
        toast(e.message)
    } finally {
        t.pending = false;
    }
}
setInterval(() => {
    pollTerminal();
    document.querySelectorAll('[data-elapsed]').forEach(el => { el.textContent = elapsed(el.dataset.elapsed); });
}, 1000);
const thinkingLabels = {auto: 'Auto', low: 'Low · faster', medium: 'Medium · balanced', high: 'High · deeper', on: 'On', off: 'Off'};
function agentModelLabel(a) {
    const config = a?.inference;
    if (!config) return 'Choose model';
    const model = config.provider === 'local' ? config.local_model : config.model;
    const preset = state.modelCatalog?.presets.find(p => p.settings.provider === config.provider &&
        (p.settings.model || p.settings.local_model) === model);
    const thinking = config.provider === 'local' ? (config.local_thinking ? 'on' : 'off') : config.thinking_level || 'auto';
    return `${preset?.label || model} · ${thinkingLabels[thinking]?.split(' · ')[0] || thinking}${a.inference_pending ? ' · change pending' : ''}`;
}
function selectedModelAgent() { return agent(state.channel === 'room' ? state.data?.project.director : focusedAgent()); }
function renderModelSelection() {
    if (!state.health) return;
    const a = selectedModelAgent(), h = state.health;
    $('#model-label').textContent = a ? `${a.name} · ${agentModelLabel(a)}` : `${h.model} · default for new projects`;
    const change = a?.inference_pending || (!a && h.model_switch);
    $('#cancel-model-switch').classList.toggle('hidden', !change);
    $('#model-switch-status').textContent = change ? `Change pending · current actions finish first` : a?.inference_error ? `Model change failed: ${a.inference_error}` : '';
}
async function modelPicker(aid = selectedModelAgent()?.id) {
    state.modelAgent = aid || null;
    const [config, catalog] = await Promise.all([api(aid ? `/agents/${aid}/inference` : '/inference'), api('/inference/catalog')]);
    state.modelCatalog = catalog;
    state.modelConfig = config;
    $('#quick-model').innerHTML = catalog.presets.map(p => `<option value="${esc(p.id)}" >${esc(p.label)}${p.installed===false?' · download…':''}</option>`).join('') + '<option value="custom">Custom model / new release…</option>';
    const active = catalog.presets.find(p => p.settings.provider === config.provider && (config.provider === 'local' ? p.settings.local_model === config.local_model : p.settings.model === config.model));
    $('#quick-model').value = active?.id || 'custom';
    $('#quick-model-scope').textContent = aid ? `Applies to ${name(aid)} only. New children inherit this model; existing teammates keep theirs. You control model changes. One local model can be shared by this team alongside cloud models.` : 'Default for newly created projects. Existing agents keep their model.';
    $('#quick-model-result').textContent = config.pending ? 'A change is already waiting for the current action to finish.' : '';
    renderCustomModel(config);
    populateThinking(active ? (config.provider === 'local' ? (config.local_thinking ? 'on' : 'off') : config.thinking_level || 'auto') : undefined);
    showDialog('#model-dialog');
}
function renderCustomModel(config) {
    const fields = [
        ['model','Cloud model','text'],['google_project','Vertex project','text'],['google_location','Vertex region','text'],
        ['local_model','Local model alias','text'],['local_base_url','Local server URL','url'],
        ['context_window_tokens','Cloud context budget · tokens','number'],['local_context_tokens','Local context · tokens','number'],
        ['local_output_tokens','Local response limit · tokens','number'],['model_output_tokens','Cloud response limit · tokens','number'],
        ['input_usd_per_million','Cloud input · USD / million tokens','number'],['output_usd_per_million','Cloud output · USD / million tokens','number']
    ];
    $('#quick-custom-fields').innerHTML = `<label>Provider<select id="custom-provider"><option value="gemini_api">Gemini · API key</option><option value="openai">OpenAI</option><option value="anthropic">Claude · Anthropic</option><option value="anthropic_vertex">Claude · Vertex AI</option><option value="gemini">Gemini · Vertex AI</option><option value="local">Local · compatible server</option></select></label>` + fields.map(([key,label,type]) => `<label>${label}<input data-custom-model="${key}" type="${type}" ${type === 'number' ? 'min="0" step="any"' : ''} value="${esc(config[key] ?? '')}"></label>`).join('') + `<label><input id="custom-vision" type="checkbox" ${config.local_vision ? 'checked' : ''}> Image input enabled on the local engine</label>` + '<p class="muted">The selected provider must support this model and context capacity. There is no automatic fallback.</p>';
    $('#custom-provider').value = config.provider;
    $('#custom-provider').onchange = () => populateThinking();
}
function populateThinking(selected) {
    const preset = state.modelCatalog.presets.find(p => p.id === $('#quick-model').value);
    const choices = preset?.thinking || ($('#custom-provider').value === 'local' ? ['off','on'] : ['auto','low','medium','high']);
    const control = $('#quick-thinking');
    control.innerHTML = choices.map(value => `<option value="${value}">${thinkingLabels[value]}</option>`).join('');
    control.value = choices.includes(selected) ? selected : preset?.settings.local_thinking ? 'on' : choices[0];
    control.disabled = choices.length === 1;
    $('#quick-model-description').textContent = preset ? preset.description + (choices.length === 1 ? ' · This model has no adjustable thinking mode.' : '') : 'Enter the provider configuration below.';
    $('#quick-custom').open = !preset;
}
$('#quick-model').addEventListener('change', async () => {
    const preset = state.modelCatalog.presets.find(item => item.id === $('#quick-model').value);
    renderCustomModel({...state.modelConfig, ...(preset?.settings || {})});
    populateThinking();
    if (preset?.installed === false) await openLocalLibrary(preset.id);
});
$('#cancel-model-switch').addEventListener('click', async () => {
    try {
        const aid = selectedModelAgent()?.id;
        await api(aid ? `/agents/${aid}/inference/select` : '/inference/select', 'DELETE');
        if (aid) await refresh(); else state.health = await api('/health');
        renderModelSelection();
    } catch (err) { toast(err.message); }
});
async function openLocalLibrary(preferred) {
    try {
        await window.labLocalModels.open(async config => {
            state.modelCatalog = await api('/inference/catalog');
            state.modelConfig = {...state.modelConfig, ...config};
            $('#quick-model').value = 'custom';
            renderCustomModel(state.modelConfig);
            populateThinking(config.local_thinking ? 'on' : 'off');
            $('#quick-model-result').textContent = 'Local model ready. Apply to use it for this agent or as the default.';
        }, preferred);
    } catch (error) { $('#quick-model-result').textContent = error.message; }
}
$('#quick-local-library').onclick = () => openLocalLibrary($('#quick-model').value);
$('#quick-model-form').addEventListener('submit', async e => {
    e.preventDefault();
    const button = $('#quick-model-apply'); button.disabled = true;
    try {
        const aid = state.modelAgent, base = aid ? `/agents/${aid}/inference` : '/inference';
        let result;
        if ($('#quick-model').value === 'custom' || $('#quick-custom').open) {
            const config = {};
            for (const input of document.querySelectorAll('[data-custom-model]')) config[input.dataset.customModel] = input.type === 'number' ? Number(input.value) : input.value;
            config.provider = $('#custom-provider').value;
            config.local_vision = config.provider === 'local' && $('#custom-vision').checked;
            if (config.provider === 'local') config.local_thinking = $('#quick-thinking').value === 'on';
            else config.thinking_level = $('#quick-thinking').value;
            result = await api(base, 'PUT', aid ? config : {...state.modelConfig,...config});
        } else result = await api(base + '/select', 'POST', {preset: $('#quick-model').value, thinking: $('#quick-thinking').value});
        $('#quick-model-result').textContent = result.notice || 'Model selection saved.';
        state.health = await api('/health');
        if (state.pid) await refresh();
        renderModelSelection(); $('#model-dialog').close();
    } catch (err) { $('#quick-model-result').textContent = err.message; }
    finally { button.disabled = false; }
});
// Reconcile after reconnect or a model change from another tab, without a chat message.
setInterval(async () => {
    if (document.hidden || !state.health || state.healthPolling) return;
    state.healthPolling = true;
    try {
        state.health = await api('/health');
        renderModelSelection();
        if (state.pid && Date.now() - (state.lastSnapshotAt || 0) > 10000) await refresh();
    } catch (_) { /* EventSource owns the connection indicator. */ }
    finally { state.healthPolling = false; }
}, 5000);

async function settings() {
    if (!state.data) return window.labConnections.open();
    const p = state.data.project;
    loadSandboxResources(state.pid);
    $('#budget-usd').value = p.budget_usd;
    $('#budget-disk').value = p.disk_bytes / 1e9;
    $('#budget-agents').value = p.max_agents;
    $('#budget-jobs').value = p.max_jobs;
    $('#budget-detail').textContent = `${bytes(p.disk_used)} used. Unlimited tokens. Limits are shared by all agents.`;
    $('#pricing-note').textContent = p.cost === null ? 'API pricing is not configured, so the cost limit cannot be enforced yet. Set your contract prices below.' : `Estimated cost: $${p.cost.toFixed(4)}. Requests in progress may slightly exceed the limit.`;
    $('#project-path').textContent = p.host_path || p.path;
    $('#project-path').title = p.host_path
        ? 'Shared with your computer in both directions. Relative paths start at your THELAB checkout. The agents keep their Linux environment in Docker.'
        : 'Project workspace on the controller machine';
    const [config, catalog] = await Promise.all([api('/inference'), api('/inference/catalog').catch(() => ({presets: [], local_server: {running: false, models: []}, requires_restart: true}))]);
    state.modelCatalog = catalog;
    for (const id of ['local-start', 'local-stop', 'inference-check']) $('#'+id).disabled = !!catalog.requires_restart;
    const form = $('#inference-form');
    for (const [key, value] of Object.entries(config)) {
        if (form.elements.namedItem(key)) form.elements.namedItem(key).value = value;
    }
    form.elements.namedItem('job_output_mb').value = config.job_output_bytes / 1e6;
    $('#inference-result').textContent = '';
    const active = catalog.presets.find(p => p.settings.provider === config.provider &&
        (config.provider === 'local' ? p.settings.local_model === config.local_model : p.settings.model === config.model));
    $('#model-preset').innerHTML = catalog.presets.map(p => `<option value="${esc(p.id)}" >${esc(p.label)}${p.installed===false?' · download…':''}</option>`).join('') + '<option value="custom">Custom model / future release…</option>';
    $('#model-preset').value = active?.id || 'custom';
    $('#model-preset-description').textContent = active?.description || 'Enter any supported model ID, region or local endpoint below.';
    renderLocalStatus(catalog.local_server);
    if (catalog.requires_restart) $('#local-server-status').textContent = 'New model presets become available after the controller update. Existing settings remain usable.';
    showDialog('#settings-dialog');
}
async function action(name) {
    if (name === 'sleepers') {
        state.sleeping = !state.sleeping;
        render();
        return;
    }
    if (name === 'context-settings') {
        await settings();
        $('.inference-settings').open = true;
        $('#inference-advanced').open = true;
        const config = await api('/inference');
        const input = document.querySelector(`[name="${config.provider === 'local' ? 'local_context_tokens' : 'context_window_tokens'}"]`);
        input.scrollIntoView({block:'center'});
        input.focus();
        return;
    }
    if (name === 'new-project') {
        showDialog('#create-dialog');
        return
    }
    if (name === 'models') { await modelPicker(); return; }
    if (name === 'advanced-models') {
        $('#model-dialog').close();
        await settings();
        $('.inference-settings').open = true;
        $('#model-preset').scrollIntoView({block: 'center'});
        return;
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
        showDrawer('Your team', '');
        state.teamOpen = true;
        renderTeamDrawer();
        return
    }
    if (name === 'room') {
        fileWorkbench.hide();
        state.channel = 'room';
        state.reply = null;
        state.messageReply = null;
        $('#mentions').classList.add('hidden');
        render();
        await refresh();
        return
    }
    if (name === 'cancel-reply') {
        state.reply = null;
        state.messageReply = null;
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
    if (name === 'conversation') await showConversation();
    if (name === 'discussions') await showDiscussions();
    if (name === 'files' || name === 'memory') await showFiles(name === 'memory');
    if (name === 'activity') showActivity();
    if (name === 'resources') await showResources();
    if (name === 'new-note') {
        const entered = prompt('Note path within notes/ (for example exploration.md):');
        if (!entered) return;
        const path = entered.startsWith('notes/') ? entered : 'notes/' + entered;
        if (!path.endsWith('.md') || path.split('/').some(p=>p==='..' || p==='')) return toast('Use a Markdown path inside notes/.');
        await api(`/projects/${state.pid}/file`, 'PUT', {path, previous:'', content:'# '+entered.replace(/\.md$/, '')+'\n\n'});
        await openFile(path);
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
    state.connected = false;
    state.activityOpen = false;
        location.reload()
    }
}
document.addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b) return;
    try {
        if (await fileWorkbench.handle(b)) return;
        if (await workspaceExplorer.handle(b)) return;
        if (b.dataset.workingNotes) {
            state.workingNotesOverrides.set(b.dataset.workingNotes, b.getAttribute('aria-expanded') !== 'true');
            render();
            document.querySelector(`#messages [data-working-notes="${CSS.escape(b.dataset.workingNotes)}"]`)?.focus({preventScroll: true});
            return;
        }
        if (b.hasAttribute('data-close')) {
            b.closest('dialog').close();
            state.terminal = null
        }
        if (b.dataset.source) await openSource(b.dataset.source, Number(b.dataset.sourceOffset||0));
        if (b.dataset.thread) await showThread(b.dataset.thread, b.dataset.threadBefore, false, b.dataset.threadChannel || state.openThread?.channel || state.channel);
        if (b.dataset.discussionFilter) { state.discussionFilter = b.dataset.discussionFilter; await showDiscussions(); }
        if (b.dataset.discussionPage !== undefined) await showDiscussions(Number(b.dataset.discussionPage));
        if (b.dataset.discussionState) {
            b.disabled = true;
            try {
                await api(`/projects/${state.pid}/discussions/${b.dataset.discussionId}`, 'POST', {status: b.dataset.discussionState});
                if (state.openThread) await showThread(state.openThread.id, state.openThread.before, false, state.openThread.channel);
                else await showDiscussions(state.discussionOffset);
            } finally { b.disabled = false; }
        }
        if (b.dataset.openQuestion) {
            const q = state.data.questions.find(q=>q.id===b.dataset.openQuestion);
            if (q) {
                $('#drawer').close();
                state.channel = q.channel?.startsWith('dm:') ? q.agent_id : q.channel || 'room';
                state.privateAgent = q.agent_id;
                state.messageReply = null;
                state.reply = ['quota','context'].includes(q.kind) ? null : q.id;
                await refresh();
                $('#question-strip').scrollIntoView({block:'center'});
                if (state.reply) $('#message').focus();
            }
        }
        if (b.dataset.askSource) await askAboutSource(b.dataset.askSource, b.dataset.askAgent);
        if (b.dataset.messageReply) {
            const m = [...state.data.messages, ...state.threadMessages].find(m=>m.id===b.dataset.messageReply);
            if (m && !m.channel.startsWith('dm:')) {
                state.messageReply = m;
                state.reply = null;
                state.channel = m.channel;
                state.kind = 'message';
                $('#drawer').close();
                render();
                $('#message').focus();
            }
        }
        if (b.dataset.conversationBefore) await showConversation(b.dataset.conversationBefore);
        if (b.dataset.conversationLatest !== undefined) await showConversation();
        if (b.dataset.memoryPage !== undefined) await showMemory(Number(b.dataset.memoryPage));
        if (b.dataset.notebook) await openFile(`notes/agents/${b.dataset.notebook}/perspective.md`);
        if (b.dataset.versions) await showVersions(b.dataset.versions);
        if (b.dataset.version) {
            const data = await api(`/projects/${state.pid}/memory/version?${new URLSearchParams({path:b.dataset.versionPath, revision:b.dataset.version})}`);
            await openFile(data.path, data.content);
        }
        if (b.dataset.agentModel) await modelPicker(b.dataset.agentModel);
        if (b.dataset.contextAgent) {
            await modelPicker(b.dataset.contextAgent);
            $('#quick-custom').open = true;
            const key = state.modelConfig.provider === 'local' ? 'local_context_tokens' : 'context_window_tokens';
            document.querySelector(`[data-custom-model="${key}"]`).focus();
        }
        if (b.dataset.action) await action(b.dataset.action);
        if (b.dataset.teamBranch) {
            const key = `${state.pid}:${b.dataset.teamBranch}`;
            const surface = b.closest('#drawer') ? '#drawer' : '#team';
            if (state.collapsedTeams.has(key)) state.collapsedTeams.delete(key);
            else state.collapsedTeams.add(key);
            render();
            document.querySelector(`${surface} [data-team-branch="${CSS.escape(b.dataset.teamBranch)}"]`)?.focus({preventScroll: true});
        }
        if (b.dataset.project) {
            if ($('#drawer').open) $('#drawer').close();
            await selectProject(b.dataset.project);
        }
        if (b.dataset.agent) {
            fileWorkbench.hide();
            if ($('#drawer').open) $('#drawer').close();
            state.channel = b.dataset.agent;
            state.privateAgent = b.dataset.agent;
            state.reply = null;
            state.messageReply = null;
            $('#mentions').classList.add('hidden');
            render();
            $('#message').focus();
            await refresh();
        }
        if (b.dataset.chatChannel) {
            state.privateAgent = focusedAgent();
            state.channel = b.dataset.chatChannel;
            state.reply = null;
            state.messageReply = null;
            $('#mentions').classList.add('hidden');
            render();
            await refresh();
        }
        if (b.dataset.kind) {
            state.kind = b.dataset.kind;
            document.querySelectorAll('.kind').forEach(el => el.classList.toggle('active', el === b))
        }
        if (b.dataset.reply) {
            state.reply = b.dataset.reply;
            state.messageReply = null;
            renderReply();
            $('#message').focus()
        }
        if (b.dataset.quotaDecision) {
            const q = state.data.questions.find(q=>q.id===b.dataset.quotaId);
            const input = document.getElementById('quota-value-'+q.id);
            if (b.dataset.quotaDecision==='increase' && !input.reportValidity()) return;
            b.disabled = true;
            try {
                const result = await api(`/questions/${q.id}/quota`, 'POST', {
                    decision: b.dataset.quotaDecision,
                    value: b.dataset.quotaDecision==='increase' ? (q.quota_key==='disk_bytes' ? Math.round(Number(input.value)*q.scale) : Number(input.value)) : null
                });
                delete state.quotaDrafts[q.id];
                await refresh();
                toast(result.paused ? 'Decision saved. The project remains paused.' : 'Decision saved. The team can continue.');
            } finally { b.disabled = false; }
        }
        if (b.dataset.answer) {
            const q = state.data.questions.find(x => x.id === b.dataset.answer);
            await api(`/questions/${q.id}/answer`, 'POST', {
                text: q.options[Number(b.dataset.option)]
            });
            await refresh()
        }
        if (b.dataset.agentAction) {
            let body;
            if (b.dataset.agentAction === 'wake') {
                const instruction = prompt(`Wake ${name(b.dataset.id)} — what should they do?`);
                if (instruction === null) return;
                body = {instruction};
            }
            await api(`/agents/${b.dataset.id}/${b.dataset.agentAction}`, 'POST', body);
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
        if (b.dataset.changes) await showChanges(b.dataset.changes, Number(b.dataset.changesOffset || 0));
        if (b.dataset.file) await openFile(b.dataset.file);
        if (b.hasAttribute('data-resource-new')) editResource();
        if (b.dataset.resourceEdit) editResource(state.resourceData.items.find(r=>r.id===b.dataset.resourceEdit));
        if (b.dataset.resourcePage !== undefined) await showResources(Number(b.dataset.resourcePage));
        if (b.dataset.resourcePackages) await showPackages(b.dataset.resourcePackages, Number(b.dataset.packageOffset || 0));
        if (b.dataset.resourceRelease) {
            const r = state.resourceData.items.find(r=>r.id===b.dataset.resourceRelease);
            await api(`/projects/${state.pid}/resources`, 'POST', {operation:'release', path:r.path, revision:r.revision});
            await showResources(state.resourceOffset);
        }
        if (b.dataset.terminal) await terminal(b.dataset.terminal);
        if (b.dataset.stopJob) {
            await api('/jobs/' + b.dataset.stopJob + '/stop', 'POST');
            toast('Stop requested for the process.')
        }
        if (b.dataset.mention) {
            insertMention(b.dataset.mention);
        }
    } catch (err) {
        toast(err.message)
    }
});
$('#toggle-working-notes').addEventListener('click', () => {
    state.showWorkingNotes = !state.showWorkingNotes;
    state.workingNotesOverrides.clear();
    localStorage.setItem('lab-show-working-notes', String(state.showWorkingNotes));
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
    const draft = $('#message').value;
    const text = draft.trim();
    const attachments = projectAssets.ready();
    if ((!text && !attachments.length) || !state.pid || state.sending) return;
    if (projectAssets.busy()) return toast('Wait for your uploads to finish before sending.');
    if (state.reply && attachments.length) return toast('Send attachments in a message, then answer the question.');
    const pid = state.pid, viewedChannel = state.channel;
    // Reading a colleague exchange never changes the human's private recipient.
    const channel = viewedChannel === 'room' ? 'room' : focusedAgent();
    const reply = state.reply, messageReply = state.messageReply;
    const signature = JSON.stringify({pid, channel, text, attachments, kind:state.kind, reply, messageReply:messageReply?.id});
    if (state.sendDraft?.signature !== signature) state.sendDraft = {signature, id:crypto.randomUUID()};
    const requestId = state.sendDraft.id;
    state.sending = true;
    $('#send').disabled = true;
    try {
        if (reply) {
            await api(`/questions/${reply}/answer`, 'POST', {
                text
            });
        } else {
            const sent = await api(`/projects/${pid}/messages`, 'POST', {
                text,
                channel,
                kind: state.kind,
                reply_to: messageReply?.channel === channel ? messageReply.id : null,
                targets: [], attachments, request_id:requestId
            });
            if (sent.attachment_warnings?.length) {
                projectAssets.warnings.set(sent.id,sent.attachment_warnings);
                toast(sent.attachment_warnings.map(w => `${name(w.agent_id)}: ${w.notice}`).join(' '));
            }
        }
        projectAssets.sent(attachments, pid);
        if (state.sendDraft?.id === requestId) state.sendDraft = null;
        if (pid === state.pid && viewedChannel === state.channel) {
            // A live refresh or a slow request must not erase the next draft.
            if ($('#message').value === draft) {
                $('#message').value = '';
                $('#message').style.height = 'auto';
                $('#mentions').classList.add('hidden');
            }
            if (state.reply === reply) state.reply = null;
            if (state.messageReply === messageReply) state.messageReply = null;
            state.channel = channel;
            await refresh();
            $('#messages').scrollTop = $('#messages').scrollHeight;
        }
    } catch (err) {
        toast(err.message)
    } finally {
        state.sending = false;
        $('#send').disabled = false
    }
});
function mentionAtCursor() {
    const el = $('#message');
    if (state.channel !== 'room' || el.selectionStart !== el.selectionEnd) return null;
    return el.value.slice(0, el.selectionStart).match(/(?:^|[^\wÀ-ÿ-])@([\wÀ-ÿ-]*)$/);
}
function insertMention(value) {
    const el = $('#message'), match = mentionAtCursor();
    if (!match) return;
    const end = el.selectionStart, start = end - match[1].length - 1;
    const separator = /\s/.test(el.value[end] || '') ? '' : ' ';
    el.setRangeText('@' + value + separator, start, end, 'end');
    $('#mentions').classList.add('hidden');
    el.focus();
}
$('#message').addEventListener('keydown', e => {
    const options = [...$('#mentions').querySelectorAll('button')];
    if (!$('#mentions').classList.contains('hidden') && options.length && !e.isComposing) {
        const selected = options.findIndex(b => b.getAttribute('aria-selected') === 'true');
        if (['ArrowDown', 'ArrowUp'].includes(e.key)) {
            e.preventDefault();
            const next = (selected + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
            options.forEach((b, i) => b.setAttribute('aria-selected', String(i === next)));
            return;
        }
        if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
            e.preventDefault();
            insertMention(options[Math.max(0, selected)].dataset.mention);
            return;
        }
        if (e.key === 'Escape') { e.preventDefault(); $('#mentions').classList.add('hidden'); return; }
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        $('#composer').requestSubmit()
    }
});
$('#message').addEventListener('input', () => {
    const el = $('#message');
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 150) + 'px';
    const m = mentionAtCursor();
    const candidates = [...(state.data?.agents || []).filter(a => a.status !== 'closed'), {name: 'all', status: 'Everyone in the room'}];
    const options = m ? candidates.filter(a => a.name.toLowerCase().startsWith(m[1].toLowerCase())) : [];
    $('#mentions').classList.toggle('hidden', !options.length);
    $('#mentions').setAttribute('role', 'listbox');
    $('#mentions').setAttribute('aria-label', 'Mention an agent');
    $('#mentions').innerHTML = options.map((a, i) => `<button type="button" role="option" data-mention="${esc(a.name)}" aria-selected="${i === 0}">@${esc(a.name)} <small>${esc(labels[a.status] || a.status)}</small></button>`).join('');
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
function renderSandboxResources(data) {
    const effective = data.effective || data.configured;
    $('#sandbox-cpus').value = effective.cpus ?? data.configured.cpus;
    $('#sandbox-memory').value = (effective.memory_mb ?? data.configured.memory_mb) / 1024;
    $('#sandbox-gpu').value = effective.gpu;
    $('#sandbox-cpus').max = data.capacity.cpus;
    $('#sandbox-memory').max = data.capacity.memory_mb / 1024;
    $('#sandbox-capacity').textContent = `${data.engine} · ${data.capacity.cpus} logical CPUs · ${(data.capacity.memory_mb / 1024).toFixed(1)} GiB available to the engine (total capacity, not free memory). Container: ${data.container_status}.`;
    $('#sandbox-save').disabled = false;
}
async function loadSandboxResources(pid) {
    $('#sandbox-form').dataset.pid = pid;
    $('#sandbox-save').disabled = true;
    $('#sandbox-result').textContent = '';
    try {
        const data = await api(`/projects/${pid}/sandbox`);
        if (state.pid === pid) renderSandboxResources(data);
    } catch (err) {
        if (state.pid === pid) $('#sandbox-result').textContent = err.message;
    }
}
$('#sandbox-form').addEventListener('submit', async e => {
    e.preventDefault();
    const pid = e.currentTarget.dataset.pid;
    if (pid !== state.pid) return;
    $('#sandbox-save').disabled = true;
    $('#sandbox-result').textContent = 'Applying container resources…';
    try {
        const data = await api(`/projects/${pid}/sandbox`, 'PUT', {
            cpus: Number($('#sandbox-cpus').value),
            memory_mb: Math.round(Number($('#sandbox-memory').value) * 1024),
            gpu: $('#sandbox-gpu').value
        });
        if (state.pid !== pid) return;
        renderSandboxResources(data);
        $('#sandbox-result').textContent = 'Applied. All project agents share these resources. ' + (data.configured.gpu === 'nvidia' ? 'GPU access enabled; install CUDA-compatible libraries in the project environment.' : 'GPU access is off.');
    } catch (err) {
        if (state.pid === pid) $('#sandbox-result').textContent = err.message;
    } finally {
        if (state.pid === pid) $('#sandbox-save').disabled = false;
    }
});
$('#budget-form').addEventListener('submit', async e => {
    e.preventDefault();
    try {
        await api(`/projects/${state.pid}/budget`, 'PUT', {
            budget_usd: Number($('#budget-usd').value),
            disk_bytes: Math.round(Number($('#budget-disk').value) * 1e9),
            max_agents: Number($('#budget-agents').value),
            max_jobs: Number($('#budget-jobs').value)
        });
        await refresh();
        toast('Limits saved. You can resume the project.')
    } catch (err) {
        toast(err.message)
    }
});
function renderLocalStatus(status) {
    $('#local-stop').disabled = !!state.modelCatalog?.requires_restart || (status.running && status.owned === false);
    $('#local-server-status').textContent = status.running
        ? (status.owned === false ? 'External local server · ' : 'Local server running · ') + (status.models.map(m => `${m.id}: ${m.status.value || 'available'}`).join(' · ') || 'ready')
        : 'Local server stopped. Installed presets start automatically on save.';
}
$('#model-preset').addEventListener('change', async e => {
    const preset = state.modelCatalog.presets.find(p => p.id === e.target.value);
    $('#model-preset-description').textContent = preset?.description || 'Enter any supported model ID, region or local endpoint below. For a custom model, also set its current contract prices.';
    if (!preset) { $('#inference-advanced').open = true; return; }
    for (const [key, value] of Object.entries(preset.settings)) {
        const field = $('#inference-form').elements.namedItem(key);
        if (field) field.value = String(value);
    }
    if (preset.installed === false) {
        try { await window.labLocalModels.open(config => {
            for (const [key, value] of Object.entries(config)) {
                const field = $('#inference-form').elements.namedItem(key); if (field) field.value = String(value);
            }
            $('#inference-result').textContent = 'Local model ready. Save these settings to use it.';
        }, preset.id); } catch (error) { $('#inference-result').textContent = error.message; }
    }
    $('#inference-result').textContent = 'Preset selected. Review and save the default for new projects. Existing agents keep their models.';
});
for (const operation of ['start', 'stop']) {
    $(`#local-${operation}`).addEventListener('click', async e => {
        e.target.disabled = true;
        $('#local-server-status').textContent = operation === 'start' ? 'Starting local server…' : 'Releasing local server…';
        try { renderLocalStatus(await api(`/inference/local/${operation}`, 'POST')); }
        catch (err) { $('#local-server-status').textContent = err.message; }
        finally { e.target.disabled = false; }
    });
}
function inferenceDraft() {
    const config = Object.fromEntries(new FormData($('#inference-form')));
    for (const key of ['local_context_tokens', 'context_window_tokens', 'local_output_tokens', 'model_output_tokens', 'input_usd_per_million', 'output_usd_per_million']) config[key] = Number(config[key]);
    config.local_thinking = config.local_thinking === 'true';
    config.local_vision = config.local_vision === 'true';
    config.job_output_bytes = Math.round(Number(config.job_output_mb) * 1e6);
    delete config.job_output_mb;
    return config;
}
$('#inference-check').addEventListener('click', async e => {
    e.target.disabled = true;
    $('#inference-result').textContent = 'Testing the model… first local load can take a minute. Current selection stays unchanged.';
    try {
        const result = await api('/inference/check', 'POST', inferenceDraft());
        $('#inference-result').textContent = result.ok ? `${result.model}: ${result.notice}` : `${result.model}: ${result.error}`;
        renderLocalStatus((await api('/inference/catalog')).local_server);
    } catch (err) { $('#inference-result').textContent = err.message; }
    finally { e.target.disabled = false; }
});
$('#inference-form').addEventListener('submit', async e => {
    e.preventDefault();
    const button = e.target.querySelector('button[type=submit]');
    button.disabled = true;
    try {
        const config = inferenceDraft();
        $('#inference-result').textContent = 'Applying settings… local server startup may take a moment.';
        const result = await api('/inference', 'PUT', config);
        const catalog = await api('/inference/catalog');
        renderLocalStatus(catalog.local_server);
        $('#inference-result').textContent = result.notice;
        state.health = await api('/health');
        renderModelSelection();
        await refresh();
    } catch (err) {
        $('#inference-result').textContent = err.message;
    } finally {
        button.disabled = false;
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
        renderModelSelection();
        $('#connection').textContent = 'Connected';
        $('#connection-dot').classList.add('online');
        await projects();
        const previous = localStorage.getItem('lab-project');
        const p = state.projects.find(p => p.id === previous) || state.projects.at(-1);
        if (p) await selectProject(p.id);
        if (state.health.setup_required) await window.labConnections.open();
    } catch (e) {
        $('#connection').textContent = 'Offline';
        toast(e.message)
    }
})();

document.addEventListener('submit', async e => {
    if (e.target.id !== 'memory-search') return;
    e.preventDefault();
    state.memoryQuery = $('#memory-query').value;
    state.memoryKind = $('#memory-kind').value;
    state.memoryPerspective = $('#memory-perspective').value;
    try { await showMemory(0); } catch (error) { toast(error.message); }
});

document.addEventListener('input', e => {
    if (e.target.dataset.quotaValue) state.quotaDrafts[e.target.dataset.quotaValue] = e.target.value;
});

document.addEventListener('submit', async e => {
    if (e.target.id !== 'conversation-search') return;
    e.preventDefault();
    state.conversationQuery = $('#conversation-query').value;
    try { await showConversation(); } catch (error) { toast(error.message); }
});

// The resource editor is a separate view, so live events cannot erase an operator draft.
document.addEventListener('submit', async e => {
    if (e.target.id !== 'resource-form') return;
    e.preventDefault();
    const form = e.target, values = Object.fromEntries(new FormData(form));
    if (form.dataset.revision) values.revision = Number(form.dataset.revision);
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
        const result = await api(`/projects/${state.pid}/resources`, 'POST', values);
        if (values.operation === 'claim' && !result.acquired) {
            $('#resource-form-result').textContent = 'Already announced by ' + result.conflicts.map(r=>name(r.active_claim.owner) + ' · ' + r.path).join(', ') + '. Coordinate before proceeding.';
        } else await showResources();
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; }
});

$('#advanced-local-library').onclick = async () => {
    try { await window.labLocalModels.open(config => {
        for (const [key, value] of Object.entries(config)) {
            const field = $('#inference-form').elements.namedItem(key); if (field) field.value = String(value);
        }
        $('#model-preset').value = 'custom';
        $('#inference-result').textContent = 'Local model ready. Save to use it for new projects.';
    }); } catch (error) { $('#inference-result').textContent = error.message; }
};
