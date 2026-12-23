'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const components = require('./components');
const map = 'luci-app-tpac-floorplan';
const read = (...parts) => fs.readFileSync(path.join(...parts), 'utf8');
const root = path.join(components, map, map);
const ui = path.join(root, 'htdocs/luci-static/resources');
const view = read(ui, 'view/tpac/floorplan.js');
const page = read(root, 'root/usr/share/ucode/luci/template/tpac/floorplan.ut');
const menu = JSON.parse(read(root, 'root/usr/share/luci/menu.d', map+'.json'));
assert.deepEqual(menu['admin/services/tpac/floorplan'].action, {type:'template', path:'tpac/floorplan'});
assert.match(page, /data-tpac-owner=.*entityencode\(ctx\.authuser/);
assert.match(view, /dataset\.tpacOwner \|\| null/);
assert.doesNotMatch(page + view, /authsession|ubus_rpc_session|object:\s*['"]session['"]/);
const base = path.join(__dirname, '../luci-app-tpac');
const rpc = read(base, 'root/usr/libexec/rpcd/tpac');
const catalog = read(components, 'luci-i18n-tpac-zh-cn/po/zh_Hans/tpac.po');
const translations = new Map([...catalog.matchAll(/^msgid (".+")\nmsgstr (".+")$/gm)]
    .map(m=>[JSON.parse(m[1]), JSON.parse(m[2])]));
const acl = JSON.parse(read(root, 'root/usr/share/rpcd/acl.d', map+'.json'))[map];
const calls = [...view.matchAll(/endpoint\('([a-z_]+)'/g)].map(m=>m[1]).sort();
const readMethods = ['floorplans','floorplan_read','floorplan_preview'];
assert.deepEqual(calls, readMethods.concat('floorplan_update').sort());
assert.deepEqual([...acl.read.ubus.tpac].sort(), readMethods.concat('product_photo').sort());
assert.deepEqual(acl.write, {ubus:{tpac:['floorplan_update']}});
for (const name of calls) {
    assert.ok(rpc.includes('json_add_object '+name), name);
    assert.ok(rpc.includes(name+') http_call '), name);
}
const texts = new Set(['Wireless planning','Invalid wireless plan','AP settings changed. Refresh the wireless plan',
    'Wireless plan storage needs repair','Wireless plan changed. Reload it before continuing',
    'Wireless planning extension is unavailable','Choose values','Select at least one value']);
for (const name of fs.readdirSync(path.join(ui, 'tpac_floorplan')).filter(f=>f.endsWith('.js'))) {
    const code = read(ui, 'tpac_floorplan', name);
    for (const match of code.matchAll(/\bt\(\s*'([^']+)'(?:\s*\))/g)) texts.add(match[1]);
    assert.doesNotMatch(code, /\b(?:fetch|XMLHttpRequest|WebSocket|sendBeacon)\s*\(/, name);
}
for (const name of ['groups','jobs','tuning']) {
    const src = read(base, 'htdocs/luci-static/resources', {groups:'view/tpac/groups.js',jobs:'tpac_tasks.js',tuning:'tpac_tuning.js'}[name]);
    for (const m of src.matchAll(/_\('([^']+)'\)/g)) texts.add(m[1]);
}
const missing = [...texts].filter(text=>!translations.get(text));
assert.deepEqual(missing, []);
console.log(calls.length+' floor plan calls, ACL isolation and '+texts.size+' translated labels OK');
assert.equal(menu['admin/services/tpac/floorplan'].title,undefined);
