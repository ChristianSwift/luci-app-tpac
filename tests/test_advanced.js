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
        querySelector(selector) { return children.find(n => n.value === (selector?.includes('gbk') ? 'gbk' : 'sae')); }};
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
    const name = E('input', {value:'访客验证04'});
    const editor = moduleUI.ssidField(name, 'SSID', 'gbk');
    const convert = fields.find(n=>n.children==='Use UTF-8');
    editor.encoding.focus = () => {};
    assert.equal(convert.disabled, false);
    convert.click();
    assert.deepEqual(editor.patch({}, 'gbk'), {encoding:'utf-8'});
    assert.equal(name.value,'访客验证04');
    assert.equal(calls.length,0);
    editor.encoding.value = 'gbk';
    for (const label of ['Guest','中'.repeat(11)]) {
        name.value = label;
        name.input();
        assert.equal(convert.disabled,true);
        convert.click();
        assert.deepEqual(editor.patch({}, 'gbk'), {});
    }
    editor.encoding.value='utf-8';
    editor.encoding.change();
    assert.throws(()=>editor.patch({}, 'gbk'),/32 UTF-8/);
    fields.length=0;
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
    fields.length = 0;
    const wlans = {radio1_wlan1:network('Guest','2.4GHz'),radio2_wlan2:network('Guest','5GHz')};
    const mac = '02:00:00:00:00:0a';
    moduleUI.open({}, {name:'Lab',wlans}, [{profiles:['Lab'],wlan_features:{mac_acl:true,gbk:true},
        stations:[{mac,ssid:'Guest',radio:2},{mac:'02:00:00:00:00:0b',ssid:'Main',radio:2}]}], () => {});
    input('mac_mode').value = 'allow';
    input('mac_mode').change();
    await save();
    assert.equal(calls.length, 0);
    assert.ok(fields.some(n => n.textContent === 'Empty allow list'));
    input('mac_list').value = mac+'\n'+mac.toUpperCase();
    await save();
    assert.equal(calls.length, 0);
    assert.ok(fields.some(n => n.textContent === 'Duplicate MAC address'));
    input('mac_list').value = mac.toUpperCase();
    input('mac_mode').value = 'deny';
    input('mac_mode').change();
    assert.ok(fields.some(n => n.textContent?.startsWith('1 affected clients') && n.textContent.includes(mac)));
    input('encoding').value = 'gbk';
    await save();
    const rule = {encoding:'gbk',mac_mode:'deny',mac_list:[mac]};
    assert.deepEqual(calls.pop(),['profile_options','Lab',{wlans:{radio1_wlan1:rule,radio2_wlan2:rule}}]);
    fields.length = 0;
    const custom = {radio1_wlan1:{...wlans.radio1_wlan1,mac_mode:'allow',mac_list:[mac]},
        radio2_wlan2:{...wlans.radio2_wlan2,mac_mode:'deny',mac_list:[mac]}};
    moduleUI.open({}, {name:'Lab',wlans:custom}, [], () => {},'radio2_wlan2');
    assert.equal(fields.find(n=>n['aria-label']==='Wireless network').value,'1');
    const policies = fields.filter(n => n.name === 'mac_mode');
    assert.equal(policies.length,2);
    policies[1].value = 'off';
    policies[1].change();
    await save();
    assert.deepEqual(calls.pop(),['profile_options','Lab',{wlans:{radio2_wlan2:{mac_mode:'off',mac_list:[mac]}}}]);
})().catch(e => { console.error(e); process.exitCode = 1; });
