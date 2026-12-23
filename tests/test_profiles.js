'use strict';
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(__dirname +
    '/../luci-app-tpac/htdocs/luci-static/resources/view/tpac/profiles.js', 'utf8');
String.prototype.format = function () { return this.toString(); };

async function save(combined, prior, band) {
    const fields = [], calls = [];
    const E = (tag, attrs, body) => {
        const e = { tag, ...attrs, body, addEventListener(type, fn) { this[type] = fn; },
            setAttribute(key, value) { this[key] = value; } };
        fields.push(e);
        return e;
    };
    const advanced = new Function('rpc', 'baseclass', 'E', '_', require('node:fs').readFileSync(
        __dirname + '/../luci-app-tpac/htdocs/luci-static/resources/tpac_advanced.js', 'utf8'))(
            {declare:()=>()=>{}}, {extend:x=>x}, E, x=>x);
    const page = new Function('view', 'rpc', 'ui', 'tr', 'E', '_', 'location', 'cards', 'advanced', source)(
        { extend: x => x }, { declare: spec => async (...args) => {
            calls.push([spec.method, ...args]);
            return { ok: true };
        } }, { createHandlerFn: (o, fn) => fn, addNotification() {}, showModal() {}, hideModal() {} }, { profile: p => p.name },
        E, x => x, { reload() {} }, {
            box: () => ({replaceChildren() {}}), heading() {}, badge() {}, icon() {}, root() {}
        }, advanced);
    const pair = { radio1_wlan2: { enabled:true, band:'2.4GHz', ssid:'Lab24' },
        radio2_wlan1: { enabled:true, band:'5GHz', ssid:'Lab5' } };
    page.render([{profiles: prior ? [{name:'Lab', dual_mode:'split', wlans:pair}] : []}, {}]);
    if (band) {
        await fields.find(e => e.title === band).click();
        const [ssid, pass] = fields.filter(e => e.tag === 'input').slice(-2);
        ssid.value += '-new';
        pass.value = '';
    } else {
        fields.find(e => e.body === (prior ? 'Edit profile' : 'New profile')).click();
        const [name, mode, ssid, five, pass, vlan] = fields.filter(e => e.tag === 'input');
        assert.equal(mode.checked, !prior);
        name.value = 'Lab';
        ssid.value = 'Lab24';
        pass.value = prior ? '' : 'testpass';
        vlan.value = '';
        five.value = 'Lab5';
        mode.checked = combined;
        mode.change();
        assert.equal(five.disabled, combined);
    }
    await fields.find(e => e.body === 'Save and apply').click();
    return calls[0];
}

(async () => {
    for (const [label, band, ssid] of [['Edit 2.4 GHz','2.4GHz','Lab24'],['Edit 5 GHz','5GHz','Lab5']]) {
        assert.deepEqual(await save(false, true, label),
            ['profile_save', 'Lab', { [band]: { ssid: ssid + '-new', password: '' } }, false, true, true]);
    }
    for (const combined of [false, true]) for (const prior of [false, true]) {
        const password = prior ? '' : 'testpass';
        assert.deepEqual(await save(combined, prior), ['profile_save','Lab',{
            '2.4GHz': {ssid:'Lab24', password}, '5GHz': {ssid:combined ? 'Lab24':'Lab5', password}
        },prior,true,false]);
    }
    assert.ok(!source.includes('AP1308GI') && !source.includes('radio1_wlan2'));
})().catch(e => { console.error(e); process.exitCode = 1; });

// Slot names may be reused across profiles. Only open a unique, assigned WLAN.
{
    const opened = [];
    const location = {hash:'#ap=ap1&slot=radio2_wlan1&ssid=Lab%2B5',pathname:'/profiles',search:''};
    const page = new Function('view','rpc','ui','tr','E','_','location','cards','advanced','history','L',source)(
        {extend:x=>x}, {declare:()=>()=>{}}, {createHandlerFn:(o,f)=>f}, {profile:p=>p.name},
        (tag,attrs)=>({tag,...attrs}), x=>x, location,
        {box:()=>({replaceChildren(){}}),heading(){},badge(){},icon(){},root(){}},
        {open:(v,p,aps,ok,slot)=>opened.push([p.name,slot])}, {replaceState(){}}, {hasViewPermission:()=>true});
    const make=name=>({name,wlans:{radio2_wlan1:{enabled:true,ssid:'Lab+5',band:'5GHz'}}});
    const ap={identity:'ap1',status:'adopted',profiles:['Lab']};
    const data=[{profiles:[make('Guest'),make('Lab')]},{devices:[ap]}];
    page.render(data);
    assert.deepEqual(opened,[['Lab','radio2_wlan1']]);
    ap.profiles.push('Guest');
    page.render(data);
    assert.equal(opened.length,1);
}
