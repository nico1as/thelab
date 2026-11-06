const vscode = require('vscode');
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
exports.run = async () => {
    const dir = process.env.THELAB_TEST_ARTIFACT;
    const base = process.env.THELAB_TEST_URL;
    async function until(fn) { for (let i=0;i<1800;i++) { const value = await fn(); if(value) return value; await new Promise(r=>setTimeout(r,100)); } throw new Error('Integration timed out'); }
    const req = async (route,body) => {
        const response = await fetch(base+route,body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
        assert(response.ok,await response.clone().text()); return response.json();
    };
    let panel, terminal;
    try {
        await vscode.workspace.getConfiguration('thelab').update('controllerUrl',base,vscode.ConfigurationTarget.Global);
        const ext = vscode.extensions.getExtension('thelab-local.thelab'); assert(ext);
        const native = await ext.activate();
        const p = (await req('/api/projects/' + process.env.THELAB_TEST_PROJECT)).project;
        await req('/api/projects/'+p.id+'/pause',{});
        const root = (await req('/api/projects/'+p.id)).project.path;
        await fs.writeFile(path.join(root,'hello.py'),'print("NATIVE_TERMINAL_OK")\n');
        await req('/api/projects/'+p.id+'/messages',{text:'Open [hello.py](hello.py) and try it in your local terminal.'});
        await native.folder(p.id);
        assert(vscode.workspace.workspaceFolders.some(f => f.uri.fsPath === root));
        panel = await native.openRoom(p.id);
        await native.openFile(p.id,'hello.py');
        assert.equal(vscode.window.activeTextEditor.document.uri.fsPath,path.join(root,'hello.py'));
        const editor = vscode.window.activeTextEditor;
        await editor.edit(builder => builder.insert(new vscode.Position(0,0),'# Saved from VS Code\n'));
        await editor.document.save();
        assert((await fs.readFile(path.join(root,'hello.py'),'utf8')).startsWith('# Saved from VS Code'));
        terminal = await native.terminal(p.id);
        assert(await terminal.processId);
        terminal.sendText('python3 hello.py > terminal-proof.txt');
        await until(async () => { try { return (await fs.readFile(path.join(root,'terminal-proof.txt'),'utf8')).includes('NATIVE_TERMINAL_OK'); } catch {return false;} });
        panel.reveal(vscode.ViewColumn.One);
        await fs.writeFile(path.join(dir,'ready.json'),JSON.stringify({project:p.id,root,native_editor:true,native_terminal:true}));
        await until(async () => { try { return await fs.readFile(path.join(dir,'ui-passed.json'),'utf8'); } catch { return false; } });
        assert(vscode.window.terminals.length >= 2,'UI Local terminal button should create a native terminal');
        await fs.writeFile(path.join(dir,'extension-passed.json'),JSON.stringify({passed:true,native_editor:true,native_terminal:true,shared_files:true,native_explorer:true}));
    } catch (error) {
        await fs.writeFile(path.join(dir,'extension-error.txt'),String(error.stack)); throw error;
    } finally {
        panel?.dispose();
        for (const term of vscode.window.terminals) if(term.name.startsWith('THELAB')) term.dispose();
    }
};
