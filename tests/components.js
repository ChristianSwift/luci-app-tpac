// Standalone JS tests use the same pinned components as CI.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
let dir = process.env.TPAC_COMPONENTS;
if (!dir) {
    dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tpac-test-'));
    process.on('exit', () => fs.rmSync(dir, {recursive:true,force:true}));
    require('node:child_process').execFileSync('python3',
        ['-B','ci/components.py','prepare',dir], {cwd:path.join(__dirname,'..')});
}
module.exports = dir;
