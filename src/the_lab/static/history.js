'use strict';
// This is an evidence browser, not a replay engine or a reconstructed reasoning trace.
const projectHistory = {
    pid: null, nodes: [], edges: [], next: null, selected: null, mode: 'graph',
    agent: '', kind: '', request: 0, zoom: 1, fitGraph: true,
    async show(append = false) {
        const pid = state.pid, request = ++this.request;
        if (this.pid !== pid) { this.pid = pid; this.nodes = []; this.edges = []; this.agent = ''; this.kind = ''; this.selected = null; this.fitGraph = true; }
        const params = new URLSearchParams({agent:this.agent, kind:this.kind});
        if (append && this.next != null) params.set('before', this.next);
        if (!append) $('#workbench-history').innerHTML = '<p class="muted">Loading recorded history…</p>';
        const data = await api(`/projects/${pid}/history?${params}`);
        if (pid !== state.pid || request !== this.request) return;
        this.nodes = [...new Map([...(append ? this.nodes : []), ...data.nodes].map(n => [n.id,n])).values()];
        this.edges = [...new Map([...(append ? this.edges : []), ...(data.edges || [])].map(e => [JSON.stringify(e),e])).values()];
        this.next = data.next_before ?? null; this.notice = data.notice;
        this.render();
    },
    render() {
        const types = ['message','agent','call','job','question','asset','workbench_run','workbench_approval','workbench_entrypoint','file','model_change','budget'];
        const element = $('#workbench-history');
        element.innerHTML = `<div class="workbench-page-header"><h2>Decision graph &amp; history</h2><button class="quiet" data-history-refresh>↻ Refresh</button></div>
            <p class="muted">Follow the project through recorded requests, exchanges, actions and results. Connections are recorded relationships, not a reconstructed chain of thought. Select an item to inspect its evidence and related events.</p>
            <div class="history-controls"><label><span class="sr-only">Filter by agent</span><select id="history-agent"><option value="">Everyone</option><option value="human">You</option>${state.data.agents.map(a => `<option value="${esc(a.id)}" ${a.id === this.agent ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}</select></label><label><span class="sr-only">Filter by event type</span><select id="history-kind"><option value="">All events</option>${types.map(kind => `<option value="${kind}" ${kind === this.kind ? 'selected' : ''}>${esc(kind.replaceAll('_',' '))}</option>`).join('')}</select></label><button data-history-mode="timeline" aria-pressed="${this.mode === 'timeline'}">Timeline</button><button data-history-mode="graph" aria-pressed="${this.mode === 'graph'}">Decision graph</button></div>
            ${this.notice ? `<p class="notice">${esc(this.notice)}</p>` : ''}<div id="history-overview"></div><div id="history-detail" class="history-detail" aria-live="polite"></div>
            <div class="history-footer"><span>${this.nodes.length} recorded items loaded</span>${this.next != null ? '<button class="quiet" data-history-more>Load earlier events</button>' : ''}</div>`;
        $('#history-agent').value = this.agent;
        $('#history-agent').onchange = event => { this.agent = event.target.value; this.show().catch(error => toast(error.message)); };
        $('#history-kind').onchange = event => { this.kind = event.target.value; this.show().catch(error => toast(error.message)); };
        this.overview();
        if (this.selected) this.inspect(this.selected).catch(error => toast(error.message));
    },
    overview() {
        const element = $('#history-overview');
        if (!this.nodes.length) { element.innerHTML = '<p class="muted">No recorded items match these filters.</p>'; return; }
        if (this.mode === 'graph') { this.graph(); return; }
        const nodes = [...this.nodes].sort((a,b) => b.created-a.created || a.id.localeCompare(b.id));
        element.innerHTML = `<ol class="history-timeline">${nodes.map(node => `<li><button data-history-node="${esc(node.id)}" class="${node.id === this.selected ? 'selected' : ''}"><span class="history-dot kind-${esc(node.kind)}"></span><span class="history-node-meta">${esc(node.kind.replaceAll('_',' '))} · ${esc(node.actor_name || name(node.actor || 'system'))}<time>${new Date(node.created * 1000).toLocaleString()}</time></span><strong>${esc(node.label || node.id)}</strong>${node.inferred ? '<small>Reconstructed explanation</small>' : ''}</button></li>`).join('')}</ol>`;
    },
    graph() {
        const list = [...this.nodes].sort((a,b) => a.created-b.created || a.id.localeCompare(b.id));
        const actors = [...new Set(list.map(n => n.actor || 'system'))];
        const lanes = Math.max(1, Math.min(actors.length, 4)), width = lanes * 220 + 40, height = list.length * 62 + 60;
        if (this.fitGraph) this.zoom = Math.max(.3, Math.min(1, ($('#history-overview').clientWidth - 4) / width));
        const positions = new Map(list.map((node,index) => [node.id, {x:20 + (actors.indexOf(node.actor || 'system') % lanes) * 220,y:42 + index * 62}]));
        const edges = this.edges.filter(edge => positions.has(edge.source) && positions.has(edge.target));
        const path = edges.map(edge => {
            const a = positions.get(edge.source), b = positions.get(edge.target);
            return `<path d="M ${a.x+100} ${a.y+38} C ${a.x+100} ${a.y+59} ${b.x+100} ${b.y-20} ${b.x+100} ${b.y}" class="${edge.inferred ? 'inferred' : ''}" marker-end="url(#history-arrow)"><title>${esc(edge.relation || 'Recorded relationship')}${edge.inferred ? ' · inferred' : ''}</title></path>`;
        }).join('');
        const nodes = list.map(node => {
            const position = positions.get(node.id), label = node.label || node.id;
            return `<g data-history-node="${esc(node.id)}" tabindex="0" role="button" aria-label="${esc(label)}" transform="translate(${position.x},${position.y})" class="history-graph-node ${node.id === this.selected ? 'selected' : ''}"><title>${esc(label)}</title><rect width="200" height="40" rx="7"></rect><text x="10" y="15" class="graph-kind">${esc(node.kind)} · ${esc((node.actor_name || name(node.actor || 'system')).slice(0,22))}</text><text x="10" y="30">${esc(label.length > 29 ? label.slice(0,28)+'…' : label)}</text></g>`;
        }).join('');
        $('#history-overview').innerHTML = `<div class="graph-tools"><button class="quiet" data-graph-zoom="out" aria-label="Zoom out">−</button><span>${Math.round(this.zoom*100)}%</span><button class="quiet" data-graph-zoom="in" aria-label="Zoom in">＋</button><button class="quiet" data-graph-fit>Fit</button><small>${edges.length} links within this loaded selection. Select an item for all recorded links.</small></div><div class="history-graph-scroll"><svg class="history-graph" width="${width*this.zoom}" height="${height*this.zoom}" viewBox="0 0 ${width} ${height}" aria-label="Recorded project relationships"><defs><marker id="history-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z"></path></marker></defs><g class="history-edges">${path}</g>${nodes}</svg></div>`;
    },
    async inspect(id) {
        this.selected = id;
        const pid = state.pid;
        const data = await api(`/projects/${pid}/history/${encodeURIComponent(id)}`);
        if (pid !== state.pid || this.selected !== id) return;
        if (!this.nodes.some(node => node.id === id)) this.nodes.push(data);
        const detail = data.detail || {}, links = data.edges || [];
        this.edges = [...new Map([...this.edges, ...links].map(edge => [JSON.stringify(edge),edge])).values()];
        const text = detail.text || detail.question || detail.summary || detail.task || '';
        const command = detail.command || detail.arguments?.command;
        const linked = links.map(edge => {
            const target = edge.source === id ? edge.target : edge.source;
            const known = this.nodes.find(node => node.id === target);
            return `<button class="history-link" data-history-node="${esc(target)}"><small>${edge.source === id ? '→' : '←'} ${esc(edge.relation || 'Related item')}${edge.inferred ? ' · inferred' : ''}</small><span>${esc(known?.label || target)}</span></button>`;
        }).join('');
        const artifact = data.kind === 'asset' || detail.mime_type ? projectAssets.card(detail) : '';
        const job = data.kind === 'job' ? `<button class="quiet" data-terminal="${esc(detail.id || id.replace(/^[^:]+:/,''))}">Inspect command output ↗</button>` : '';
        $('#history-detail').innerHTML = `<div class="workbench-page-header"><h3>${esc(data.label || id)}</h3><button class="quiet" data-history-close aria-label="Close history detail">×</button></div><p class="muted">${esc(data.kind || '')} · ${esc(data.actor_name || name(data.actor || 'system'))} · ${new Date(data.created * 1000).toLocaleString()}<br><code>${esc(id)}</code></p>${data.inferred ? '<p class="notice">This explanation was reconstructed. Inspect the recorded sources below.</p>' : ''}${text ? `<div class="message-text">${markdown(text)}</div>` : ''}${command ? `<pre class="history-command">$ ${esc(command)}</pre>` : ''}${detail.status ? `<p>Status: ${esc(detail.status)}${detail.exit_code != null ? ' · exit '+esc(detail.exit_code) : ''}</p>` : ''}${artifact}${job}<div class="history-links">${linked || '<p class="muted">No recorded links for this item.</p>'}</div><details><summary>Original record</summary><pre class="history-record">${esc(JSON.stringify(detail,null,2))}</pre></details>`;
        projectAssets.hydrate($('#history-detail'));
        this.overview();
        $('#history-detail').scrollIntoView({block:'nearest'});
    }
};
document.addEventListener('DOMContentLoaded', () => {
    document.addEventListener('click', async event => {
        const item = event.target.closest('[data-history-node]'), button = event.target.closest('button');
        try {
            if (item) await projectHistory.inspect(item.dataset.historyNode);
            if (!button) return;
            if (button.dataset.historyMode) { projectHistory.mode = button.dataset.historyMode; projectHistory.render(); }
            if (button.hasAttribute('data-history-refresh')) await projectHistory.show();
            if (button.hasAttribute('data-history-more')) await projectHistory.show(true);
            if (button.hasAttribute('data-history-close')) { projectHistory.selected = null; $('#history-detail').innerHTML = ''; projectHistory.overview(); }
            if (button.hasAttribute('data-graph-fit')) { projectHistory.fitGraph = true; projectHistory.graph(); }
            if (button.dataset.graphZoom) { projectHistory.fitGraph = false; projectHistory.zoom = Math.max(.2,Math.min(2,projectHistory.zoom+(button.dataset.graphZoom === 'in' ? .2 : -.2))); projectHistory.graph(); }
        } catch (error) { toast(error.message); }
    });
    document.addEventListener('keydown', event => {
        const node = event.target.closest('g[data-history-node]');
        if (node && ['Enter',' '].includes(event.key)) { event.preventDefault(); projectHistory.inspect(node.dataset.historyNode).catch(error => toast(error.message)); }
    });
});
