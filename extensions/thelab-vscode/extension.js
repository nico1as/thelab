'use strict';
const vscode = require('vscode');
const fs = require('node:fs/promises');
const path = require('node:path');
const {controllerUrl, request, projectFile, subscribe} = require('./transport');

function activate(context) {
    const panels = new Set(); let selected;
    const base = () => controllerUrl(vscode.workspace.getConfiguration('thelab').get('controllerUrl'));
    const json = async (route, method, body) => (await request(base(),route,method,body)).json();
    async function project(pid) {
        if (!/^[a-f0-9]{16}$/.test(pid || '')) throw new Error('Select a THELAB project first.');
        const p = (await json('/api/projects/' + pid)).project;
        p.path = await fs.realpath(p.path); selected = p.id; return p;
    }
    async function choose() {
        const projects = await json('/api/projects');
        const item = await vscode.window.showQuickPick(projects.map(p => ({label:p.name,description:p.id,id:p.id})), {title:'THELAB · Choose a project',placeHolder:'The controller must already be running'});
        return item && project(item.id);
    }
    async function folder(pid) {
        const p = await project(pid);
        if (vscode.workspace.workspaceFolders?.some(f => f.uri.fsPath === p.path)) await vscode.commands.executeCommand('workbench.view.explorer');
        else {
            await context.globalState.update('pendingProject',{id:p.id,path:p.path});
            await vscode.commands.executeCommand('vscode.openFolder',vscode.Uri.file(p.path),{forceNewWindow:true});
        }
    }
    async function terminal(pid) {
        if (!vscode.workspace.isTrusted) throw new Error('Trust this workspace before opening its terminal.');
        const p = await project(pid);
        const term = vscode.window.createTerminal({name:'THELAB · ' + p.name,cwd:p.path});
        term.show(); return term; // Never inject or execute generated commands.
    }
    async function openFile(pid, relative) {
        const p = await project(pid), file = await projectFile(p.path,relative);
        await vscode.commands.executeCommand('vscode.open',vscode.Uri.file(file),{viewColumn:vscode.ViewColumn.Beside,preview:false});
    }
    async function openRoom(pid) {
        const p = pid ? await project(pid) : await choose(); if (!p) return;
        const panel = vscode.window.createWebviewPanel('thelab.room','THELAB · ' + p.name,vscode.ViewColumn.Active,{enableScripts:true,retainContextWhenHidden:true});
        panels.add(panel);
        const media = vscode.Uri.joinPath(context.extensionUri,'media','static');
        panel.webview.options = {enableScripts:true,localResourceRoots:[media]};
        const streams = new Map(), operations = new Set();
        const send = value => panel.webview.postMessage({source:'thelab-host',...value});
        panel.onDidDispose(() => { panels.delete(panel); streams.forEach(c => c.abort()); operations.forEach(c => c.abort()); });
        panel.webview.onDidReceiveMessage(async message => {
            if (!message || typeof message.id !== 'string') return;
            const {id,operation} = message;
            try {
                if (operation === 'unsubscribe') { streams.get(id)?.abort(); streams.delete(id); return; }
                if (operation === 'subscribe') {
                    streams.get(id)?.abort(); const control = new AbortController(); streams.set(id,control);
                    subscribe(base(),message.path,control.signal,(event,data) => send({id,event,data}))
                        .catch(() => send({id,event:'error'})).finally(() => { if (streams.get(id) === control) streams.delete(id); });
                    return;
                }
                let result;
                if (operation === 'api') {
                    const control = new AbortController(); operations.add(control);
                    try { result = await (await request(base(),message.path,message.method,message.body,AbortSignal.any([control.signal,AbortSignal.timeout(120000)]))).json(); }
                    finally { operations.delete(control); }
                } else if (operation === 'chooseProject') {
                    const chosen = await choose();
                    if (chosen) { result = {project:chosen.id}; panel.title = 'THELAB · ' + chosen.name; }
                } else if (operation === 'openFile') await openFile(message.pid,message.path);
                else if (operation === 'openFolder') await folder(message.pid);
                else if (operation === 'terminal') await terminal(message.pid);
                else if (operation === 'external') {
                    const url = new URL(message.url);
                    if (!['http:','https:'].includes(url.protocol)) throw new Error('Unsupported link.');
                    await vscode.env.openExternal(vscode.Uri.parse(url.href));
                } else if (operation === 'export') {
                    if (!/^\/api\/projects\/[a-f0-9]{16}\/conversation\/export\?/.test(message.path)) throw new Error('Invalid export.');
                    const response = await request(base(),message.path);
                    const save = await vscode.window.showSaveDialog({defaultUri:vscode.Uri.file(path.join(require('node:os').homedir(),'thelab-conversation.jsonl'))});
                    if (save) await vscode.workspace.fs.writeFile(save,new Uint8Array(await response.arrayBuffer()));
                } else throw new Error('Unknown native operation.');
                await send({id,result:result ?? null});
            } catch (error) { await send({id,error:error.message}); }
        });
        const root = panel.webview.asWebviewUri(media).toString();
        let html = await fs.readFile(vscode.Uri.joinPath(media,'index.html').fsPath,'utf8');
        html = html.replace('<html lang="en">',`<html lang="en" data-lab-project="${p.id}">`)
            .replaceAll('="/static/',`="${root}/`)
            .replace('<head>',`<head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src ${panel.webview.cspSource}; style-src ${panel.webview.cspSource} 'unsafe-inline'; font-src ${panel.webview.cspSource}; img-src ${panel.webview.cspSource} data:; connect-src 'none';">`)
            .replace('</head>',`<link rel="stylesheet" href="${root}/native.css"></head>`);
        panel.webview.html = html; return panel;
    }
    const guarded = action => async () => { try { return await action(); } catch (error) { vscode.window.showErrorMessage('THELAB: ' + error.message); } };
    context.subscriptions.push(
        vscode.commands.registerCommand('thelab.openRoom',guarded(() => openRoom())),
        vscode.commands.registerCommand('thelab.openProject',guarded(async () => { const p = selected ? await project(selected) : await choose(); if (p) await folder(p.id); })),
        vscode.commands.registerCommand('thelab.openTerminal',guarded(async () => { const p = selected ? await project(selected) : await choose(); if (p) await terminal(p.id); })),
        {dispose:() => panels.forEach(p => p.dispose())},
    );
    const pending = context.globalState.get('pendingProject');
    if (pending && vscode.workspace.workspaceFolders?.some(f => f.uri.fsPath === pending.path)) {
        context.globalState.update('pendingProject',undefined).then(() => openRoom(pending.id)).catch(e => vscode.window.showErrorMessage(e.message));
    }
    // Integration tests exercise the actual VS Code implementations.
    return {openRoom,openFile,terminal,folder};
}
module.exports = {activate};
