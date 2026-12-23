'use strict';
// Exercise the drawer's actual confirmation, permission and refresh handling.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = name => fs.readFileSync(__dirname+'/../luci-app-tpac/htdocs/luci-static/resources/'+name, 'utf8');
const tr = new Function('baseclass','_',source('tpac_i18n.js'))({extend:o=>o},s=>s);
const calls = [], confirmations = [];
let writable = false, consent = false, refreshes = 0, resolve;
const rpc = {declare:spec=>(...args)=>{
    calls.push([spec.method, ...args]);
    return new Promise(r=>{resolve=r;});
}};
const window = {confirm:label=>{confirmations.push(label);return consent;}};
const cards = {box:(kind, children)=>({kind, children, style:{}})};
const E = (tag,attrs,children) => ({tag, ...attrs, children, isConnected:true});
const _ = text => ({format:(...args)=>text.replace(/%s/g,()=>args.shift())});
const panel = new Function('rpc','cards','E','_','window','L','tr',
    source('view/tpac/clients.js').split('return view.extend(')[0]+'return disconnectPanel;')(
        rpc, cards, E, _, window, {hasViewPermission:()=>writable}, tr);

async function test() {
    const live = {refresh:()=>{refreshes++;}};
    const row = {mac:'02:00:00:00:00:11', ap:'ap1', ap_alias:'Office', ssid:'Team', online:true,
        session:'original', disconnect_available:true};
    const menu = panel(row,row,live);
    const [button,status] = menu.children;
    assert.equal(button.hidden,true);
    button.click();
    assert.equal(confirmations.length,0);
    writable = true;
    for (const sample of [null, {...row,online:false}, {...row,disconnect_available:false}, {...row,mac:'other'}]) {
        live.syncDisconnect(sample);
        assert.equal(button.disabled,true);
        assert.equal(menu.style.display,'none');
    }
    live.syncDisconnect(row);
    assert.equal(button.hidden,false);
    button.click(); // user cancels
    assert.equal(calls.length,0);
    for (const text of [row.mac,row.ssid,row.ap_alias,row.ap]) assert.ok(confirmations[0].includes(text));
    consent = true;
    const sending = button.click();
    button.click(); // double-click
    assert.deepEqual(calls,[['client_disconnect',row.mac,row.ap,row.session]]);
    resolve({ok:true,disconnect:{state:'queued'}});
    await sending;
    assert.equal(button.disabled,true);
    assert.equal(refreshes,1);
    assert.match(status.textContent,/queued/);
    live.syncDisconnect({...row,disconnect_available:false,disconnect:{state:'accepted'}});
    assert.match(status.textContent,/Waiting/);
    assert.equal(button.hidden,true);
    live.syncDisconnect({...row,session:'subsequent',disconnect:{state:'reconnected'}});
    assert.match(status.textContent,/reconnected/);
    assert.equal(button.disabled,false);
    assert.equal(calls.length,1);
}
test().catch(err=>{console.error(err);process.exitCode=1;});
