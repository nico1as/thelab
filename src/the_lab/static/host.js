'use strict';
// Optional native host. Ordinary browser execution keeps its HTTP/SSE transport.
const labHost = typeof acquireVsCodeApi === 'function' ? (() => {
    const vscode = acquireVsCodeApi(), pending = new Map(), streams = new Map();
    let sequence = 0;
    const request = (operation, args = {}) => new Promise((resolve, reject) => {
        const id = String(++sequence);
        const timer = setTimeout(() => { pending.delete(id); reject(new Error('THELAB host request timed out.')); }, 120000);
        pending.set(id, {resolve, reject, timer});
        vscode.postMessage({id, operation, ...args});
    });
    window.addEventListener('message', ({data}) => {
        if (!data || data.source !== 'thelab-host') return;
        if (data.event) {
            const stream = streams.get(data.id);
            if (stream) stream['on' + data.event]?.({data: data.data});
            return;
        }
        const call = pending.get(data.id);
        if (!call) return;
        clearTimeout(call.timer); pending.delete(data.id);
        if (data.error) call.reject(new Error(data.error)); else call.resolve(data.result);
    });
    const events = path => {
        const id = String(++sequence);
        const stream = {close() { streams.delete(id); vscode.postMessage({operation: 'unsubscribe', id}); }};
        streams.set(id, stream);
        vscode.postMessage({operation: 'subscribe', id, path});
        return stream;
    };
    document.addEventListener('DOMContentLoaded', () => {
        document.body.classList.add('native-host');
        const tools = document.querySelector('.toolbar');
        tools.insertAdjacentHTML('afterbegin', '<button data-native="chooseProject">Project…</button><button data-native="terminal">Local terminal</button>');
        document.addEventListener('click', async event => {
            const native = event.target.closest('button[data-native]');
            const link = event.target.closest('a[href]');
            if (!native && !link) return;
            event.preventDefault();
            try {
                if (native) {
                    const result = await request(native.dataset.native, {pid: state.pid});
                    if (result?.project) { await projects(); await selectProject(result.project); }
                } else {
                    const href = link.getAttribute('href');
                    if (href.startsWith('/api/')) await request('export', {path: href});
                    else if (/^https?:\/\//i.test(href)) await request('external', {url: href});
                    else if (href !== '/' && !href.startsWith('#')) await request('openFile', {pid: state.pid, path: decodeURIComponent(href)});
                }
            } catch (error) { toast(error.message); }
        });
    });
    return {request, events, initialProject: document.documentElement.dataset.labProject};
})() : null;
