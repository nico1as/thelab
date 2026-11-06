'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
function controllerUrl(value) {
    const url = new URL(value);
    if (url.protocol !== 'http:' || !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
        || url.username || url.password || url.pathname !== '/' || url.search || url.hash)
        throw new Error('Use a loopback HTTP controller URL, e.g. http://127.0.0.1:8001.');
    return url;
}
function apiUrl(base, route) {
    if (typeof route !== 'string' || !/^\/api\/[a-z]/.test(route) || /[\\\r\n#]/.test(route)) throw new Error('Invalid THELAB API path.');
    const url = new URL(route, base);
    if (url.origin !== base.origin || !url.pathname.startsWith('/api/')) throw new Error('Invalid API destination.');
    return url;
}
async function request(base, route, method = 'GET', body, signal) {
    if (!['GET','POST','PUT','DELETE','PATCH'].includes(method)) throw new Error('Unsupported HTTP method.');
    const response = await fetch(apiUrl(base, route), {method, redirect:'error', signal:signal || AbortSignal.timeout(120000),
        headers:body === undefined ? {} : {'Content-Type':'application/json'}, body:body === undefined ? undefined : JSON.stringify(body)});
    if (!response.ok) {
        const text = await response.text(); let detail;
        try { detail = JSON.parse(text).detail; } catch {}
        throw new Error(typeof detail === 'string' ? detail : `THELAB HTTP ${response.status}: ${text.slice(0,300)}`);
    }
    return response;
}
async function projectFile(root, relative) {
    if (typeof relative !== 'string' || !relative || path.isAbsolute(relative) || relative.includes('\0')) throw new Error('Use a relative project file path.');
    const base = await fs.realpath(root), file = await fs.realpath(path.resolve(base, relative));
    const inside = path.relative(base, file);
    if (inside === '..' || inside.startsWith('..' + path.sep) || path.isAbsolute(inside)) throw new Error('File is outside the project.');
    if (!(await fs.stat(file)).isFile()) throw new Error('Select a project file.');
    return file;
}
async function subscribe(base, route, signal, emit) {
    if (!/^\/api\/projects\/[a-f0-9]{16}\/events(?:\?after=\d+)?$/.test(route)) throw new Error('Invalid event subscription.');
    const url = apiUrl(base, route); let cursor = url.searchParams.get('after') || '0';
    while (!signal.aborted) {
        try {
            const response = await fetch(url, {signal, redirect:'error', headers:{'Last-Event-ID':cursor}});
            if (!response.ok || !response.body) throw new Error('Event stream unavailable.');
            emit('open'); const decoder = new TextDecoder(); let buffer = '';
            for await (const chunk of response.body) {
                buffer += decoder.decode(chunk, {stream:true}); let end;
                while ((end = buffer.indexOf('\n\n')) !== -1) {
                    const frame = buffer.slice(0,end); buffer = buffer.slice(end+2);
                    const data = frame.split('\n').filter(l => l.startsWith('data: ')).map(l => l.slice(6)).join('\n');
                    const id = frame.match(/^id: (\d+)$/m);
                    if (data) { emit('message',data); if (id) cursor = id[1]; }
                }
                if (buffer.length > 8_000_000) throw new Error('Event frame exceeds the transport limit.');
            }
        } catch { if (signal.aborted) return; }
        if (signal.aborted) return;
        emit('error');
        await new Promise(resolve => {
            const done = () => { clearTimeout(timer); signal.removeEventListener('abort',done); resolve(); };
            const timer = setTimeout(done,1500); signal.addEventListener('abort',done,{once:true});
        });
    }
}
module.exports = {controllerUrl, apiUrl, request, projectFile, subscribe};
