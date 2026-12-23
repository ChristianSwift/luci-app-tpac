'use strict';
const assert = require('node:assert/strict');
const src = require('node:fs').readFileSync(__dirname +
    '/../luci-app-tpac/htdocs/luci-static/resources/tpac_advanced.js', 'utf8');
String.prototype.format = function (v) { return this.replace('%s', v); };
const fields = [], calls = [];
function E(tag, attrs, children = []) {
    const node = {tagName: tag, ...attrs, children, firstChild: children[0],
        addEventListener(type, cb) { this[type] = cb; },
        setAttribute(key, value) { this[key] = value; },
        querySelector() { return children.find(n => n.value === 'sae'); }};
    node.inputMode = node.inputmode;
    if ('value' in node) node.value = String(node.value);
    fields.push(node);
    return node;
}
const ui = {createHandlerFn: (_, cb) => cb, showModal() {}, hideModal() {}};
const rpc = {declare: spec => async (...args) => { calls.push([spec.method, ...args]); return {ok:true}; }};
const moduleUI = new Function('E','ui','rpc','baseclass','_','tr','confirm','location',src)(
    E, ui, rpc, {extend: v => v}, v => v, {profile: p => p.name}, () => true, {reload() {}});
const network = (ssid, band) => ({ssid, band, vlan:0, enabled:true, security:'psk', auth:'wpa2', cipher:'aes'});
const input = name => fields.find(n => n.name === name);
const save = () => fields.find(n => n.children === 'Save and apply').click();
(async () => {
    moduleUI.open({}, {name:'Lab',wlans:{radio1_wlan2:network('Low','2.4GHz'),radio2_wlan1:network('High','5GHz')}}, [], () => {}, 'radio2_wlan1');
    assert.equal(fields.find(n=>n['aria-label']==='Wireless network').value,'1');
    assert.equal(fields.find(n=>n.role==='tab')['aria-selected'],'true');
    for (const unified of [false,true]) {
        fields.length = 0;
        const wlans = {radio1_wlan2: network('Low','2.4GHz'), radio2_wlan1: network(unified?'Low':'High','5GHz')};
        moduleUI.open({}, {name:'Lab',wlans}, [{model:'TL-AP1308GI-PoE',profiles:['Lab']}], () => {});
        assert.ok(input('security').querySelector().disabled);
        await save();
        assert.equal(calls.length, 0);
        input('isolate').checked = true;
        input('rekey').value = '1200';
        await save();
        const patch = {isolate:true,rekey:1200};
        assert.deepEqual(calls.pop(), ['profile_options','Lab',{wlans:unified ?
            {radio1_wlan2:patch,radio2_wlan1:patch} : {radio1_wlan2:patch}}]);
        input('security').value = 'radius';
        input('security').change();
        assert.equal(fields.find(n => n.children.includes(input('radius_ip'))).hidden, false);
    }
})().catch(e => { console.error(e); process.exitCode = 1; });
