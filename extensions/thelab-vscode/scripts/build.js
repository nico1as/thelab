const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
const destination = path.join(root, 'media');
fs.mkdirSync(destination, {recursive:true});
fs.cpSync(path.resolve(root, '../../src/the_lab/static'), path.join(destination, 'static'), {recursive:true});
fs.copyFileSync(path.join(root, 'native.css'), path.join(destination, 'static', 'native.css'));
console.log('Bundled the existing THELAB interface.');
