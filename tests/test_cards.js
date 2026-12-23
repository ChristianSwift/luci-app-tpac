'use strict';
const assert = require('node:assert/strict');
const read = file => require('node:fs').readFileSync(__dirname +
    '/../luci-app-tpac/htdocs/luci-static/resources/' + file, 'utf8');
const profileSource = read('view/tpac/profiles.js');
const cardSource = read('tpac_ui.js');
String.prototype.format = function (...args) { return this.replace(/%s/g, () => args.shift()); };
const fields = [], calls = [];
function E(tag, attrs, body) {
    const node = { tag, ...attrs, body, addEventListener(type, fn) { this[type] = fn; }, replaceChildren(child) { this.body = [child]; },
        setAttribute() {}, appendChild() {}, append(...nodes) { this.body = nodes; }, showModal() { this.open = true; } };
    fields.push(node);
    return node;
}
const document = { getElementById: () => true, createElementNS: (_, tag) => E(tag) };
const tr = { profile: p => p.name, state: v => v, message: v => v };
const extend = { extend: o => o };
const cards = new Function('rpc', 'L', 'baseclass', 'E', '_', 'document', 'tr', cardSource)({declare: () => async () => ({})}, {resource: x => x}, extend, E, x => x, document, tr);
cards.productImage({model: 'TL-AP1308GI-PoE V2.0'});
assert.equal(fields.at(-2).src, 'tpac/ap1308gi.svg');
cards.productImage({model: 'TL-XAP1502GI-PoE'});
assert.equal(fields.at(-2).src, 'tpac/panel.svg');
cards.productImage({model: '../unknown'});
assert.equal(fields.at(-2).src, 'tpac/ceiling.svg');
fields.length = 0;
const ui = { createHandlerFn: (owner, f) => f, showModal() {}, hideModal() {}, addNotification() {} };
const name = '<Lab & Guest>';
const devices = ['a', 'b', 'c', 'd'].map(identity => ({
    identity, status: 'adopted', profiles: [identity, ...(identity === 'a' ? [name] : [])],
    slot_limit: 1, assigned_slots: identity === 'd' ? ['radio1_wlan1'] : [], connected: identity === 'a'
}));
const rpc = { declare: spec => async (...args) => {
    if (spec.method === 'aps') return { devices };
    calls.push([spec.method, ...args]);
    return { ok: true, members: ['b', 'c'], results: {b:'next_join',c:'next_join'} };
} };
const fleet = new Function('baseclass','rpc','ui','cards','tr','E','_','L',read('tpac_fleet.js'))(
    extend,rpc,ui,cards,tr,E,x=>x,{hasViewPermission:()=>true});
const page = new Function('view', 'rpc', 'ui', 'tr', 'E', '_', 'cards', 'confirm', 'fleet', profileSource)(
    extend, rpc, ui, tr, E, x => x, cards, () => true, fleet);

(async () => {
    for (const [value, expected] of [['', 0], [' 0 ', 0], ['208', 208], ['4094', 4094]])
        assert.equal(cards.readVlan({ value }), expected);
    for (const value of ['-1', '4095', '2e3', '1.5', 'ABC'])
        assert.throws(() => cards.readVlan({ value }));
    page.render([{ profiles: [{ name, wlans: {radio1_wlan2:{ssid:name, enabled:true}} }] }, { devices }]);
    assert.ok(fields.some(e => Array.isArray(e.body) && e.body.includes(name)));
    await fields.find(e => e.body === 'Manage APs').click();
    assert.equal(calls.length, 0);
    const checks = fields.filter(e => e.type === 'checkbox' && e.value);
    assert.deepEqual(checks.map(e => e.checked), [true,false,false,false]);
    assert.equal(checks[3].disabled, true);
    const submit = fields.find(e => e.body === 'Save and apply');
    assert.equal(submit.disabled, true);
    checks[0].checked = false;
    checks[1].checked = checks[2].checked = true;
    checks[2].change();
    assert.equal(submit.disabled, false);
    await submit.click();
    assert.deepEqual(calls, [['profile_members', name, ['b','c'], ['a']]]);
    assert.ok(fields.some(e => Array.isArray(e.body) && e.body.includes('Assigned APs: 1')));

    cards.device({connected: false, apply_slots: {radio1_wlan2: {ssid: name, state: 'failed'}}}, []);
    assert.ok(fields.some(e => e.class === 'tp-ssid' && e.body[0] === name));
    cards.device({connected: true, apply_slots: {
        radio1_wlan3: {ssid: 'Removed', op: 'delete', state: 'succeeded'},
        radio2_wlan1: {ssid: 'Keep', op: 'delete', state: 'failed'}
    }}, []);
    assert.deepEqual(fields.filter(e => e.class === 'tp-ssid').map(e => e.body[0]), [name, 'Keep']);
    assert.ok(!fields.some(e => e.body === name));
    assert.ok(!fields.some(e => Array.isArray(e.body) && e.body.some(v => typeof v === 'string' && v.includes('Configured channel'))));
    fields.length = 0;
    cards.device({alias:'客厅 <AP>', model:'TL-AP', connected:true, apply_slots:{
        radio1_wlan1:{ssid:'Main',state:'succeeded'},radio1_wlan2:{ssid:'Guest',state:'succeeded'},
        radio2_wlan1:{ssid:'Fast',state:'succeeded'}
    }}, []);
    assert.ok(fields.some(e => e.class === 'tp-name' && e.body[0] === '客厅 <AP>'));
    assert.equal(fields.filter(e => e.class && e.class.startsWith('tp-radio tp-')).length,2);
    assert.equal(fields.filter(e => e.class === 'tp-ssid').length,3);
    const profiles = [
        {name:'Office', auto_bind:true}, {name:'Lab'}, {name:'default', builtin:true}, {name:'guest'}
    ];
    fields.length = 0;
    page.render([{profiles}, {devices:[]}]);
    assert.deepEqual(fields.filter(e => e.class === 'tp-heading').map(e => e.body[0]),
        ['default', 'Office', 'Lab', 'guest']);
    assert.deepEqual(profiles.map(p => p.name), ['Office', 'Lab', 'default', 'guest']);
    fields.length = 0;
    // A partial configuration resumes only the previously active WLAN.
    const power = new Function('rpc', 'E', '_', 'cards', 'tr', 'confirm',
        profileSource.slice(0,profileSource.indexOf('return view.extend')) + '\nreturn profileSwitch;')(
            rpc, E, x => x, cards, tr, () => false);
    const mixed = {name:'Mixed', wlans:{low:{enabled:true}, high:{enabled:false}}};
    let refreshed = 0;
    calls.length = 0;
    const off = power(mixed, () => refreshed++);
    assert.equal(off['aria-checked'], 'true');
    await Promise.all([off.click(), off.click()]);
    assert.deepEqual(calls, [['profile_options','Mixed',{wlans:{low:{enabled:false}}}]]);
    mixed.wlans.low.enabled = false;
    mixed.resume_slots = ['low'];
    const on = power(mixed, () => refreshed++);
    assert.equal(on['aria-checked'], 'false');
    await on.click();
    assert.deepEqual(calls[1], ['profile_options','Mixed',{wlans:{low:{enabled:true}}}]);
    mixed.wlans.low.security = 'open';
    await power(mixed, () => refreshed++).click();
    assert.equal(calls.length, 2);
    assert.equal(refreshed, 2);
    const clientView = new Function('view', 'rpc', 'ui', 'tr', 'E', '_', 'cards', 'poll', 'dom',
        'location', 'L', 'requestAnimationFrame', 'reservations',
        read('view/tpac/clients.js'))(extend, rpc, ui, tr, E, x => x, cards, {add() {}}, {content(n,items) { n.body=items; }},
            {hash:''}, {url:()=>'', hasViewPermission:()=>true}, ()=>{}, {panel:c=>E('div',{},[c.mac])});
    clientView.render({clients: [
        { mac: '02:00:00:00:00:01', ssid: name, vlan: 208, ip: '192.168.208.11', ip_source: 'dhcp' },
        { mac: '02:00:00:00:00:02', ssid: name, vlan: 0, ip: null }
    ]});
    // Secondary network details now live in the accessible client drawer.
    const clientRows = fields.filter(e => e.class === 'tp-client-row');
    assert.equal(clientRows.length,2);
    for (const row of clientRows) await row.click();
    assert.ok(!fields.some(e => Array.isArray(e.body) && e.body.includes('Recent events')));
    for (const text of ['IP', '192.168.208.11', 'DHCP', 'VLAN', '208', 'Untagged'])
        assert.ok(fields.some(e => Array.isArray(e.body) && e.body.includes(text)), text);
})().catch(e => { console.error(e); process.exitCode = 1; });
