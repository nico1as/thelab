const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {controllerUrl,apiUrl,projectFile} = require('../transport');
test('Only configured loopback API routes are accepted', () => {
    const base = controllerUrl('http://127.0.0.1:8001');
    assert.equal(apiUrl(base,'/api/projects?limit=3').origin,base.origin);
    for (const value of ['https://example.com','http://user:secret@localhost','http://localhost/path']) assert.throws(() => controllerUrl(value));
    for (const route of ['//example.com/api/projects','/api/../../private','/api/\\example.com']) assert.throws(() => apiUrl(base,route));
});
test('Native file opens cannot escape through traversal or symlinks', async () => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(),'thelab-native-path-'));
    try {
        await fs.mkdir(path.join(root,'project'));
        await fs.writeFile(path.join(root,'outside.txt'),'outside');
        await fs.writeFile(path.join(root,'project','hello.py'),'print(42)');
        await fs.symlink(path.join(root,'outside.txt'),path.join(root,'project','linked.txt'));
        assert.equal(await projectFile(path.join(root,'project'),'hello.py'),path.join(root,'project','hello.py'));
        await assert.rejects(projectFile(path.join(root,'project'),'../outside.txt'));
        await assert.rejects(projectFile(path.join(root,'project'),'linked.txt'));
    } finally { await fs.rm(root,{recursive:true,force:true}); }
});
