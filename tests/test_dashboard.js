'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const extension = require('./components') + '/luci-app-tpac-vantage-dashboard/luci-app-tpac-vantage-dashboard/htdocs/luci-static/resources/';
const path = __dirname + '/../luci-app-tpac/htdocs/luci-static/resources/';
const stats = new Function('baseclass', fs.readFileSync(path+'tpac_counts.js','utf8'))({extend: x=>x});
const station = (mac,radio,rssi,slot) => ({mac,radio,rssi,slot});
const device = (identity,stations,extra={}) => ({identity,status:'adopted',connected:true,stations,...extra});
assert.deepEqual([0,1,null,undefined,-127,NaN,-55,-56,-67,-68,-75,-76].map(stats.quality),
    [4,4,4,4,4,4,0,1,1,2,2,3]);
assert.deepEqual(stats.collect([]).all, {total:0,bands:[0,0,0],signal:[0,0,0,0,0]});
const combined = stats.collect([
    device('lobby',[station('AA',2,-66,'radio2_wlan1'),station('bb',1,-49),station('c',null,null)]),
    device('office',[station('aa',1,-74),station('D',2,-76,'radio1_wlan2'),station('e',null,-70)]),
    device('offline',[station('stale',2,-67)],{connected:false}),
    device('new',[station('ignore',2,-55)],{status:'pending'})
]);
assert.equal(combined.pending,1);
assert.equal(combined.aps.length,3);
assert.deepEqual(combined.all,{total:5,bands:[2,1,2],signal:[1,1,1,1,1]});
assert.deepEqual(combined.aps.map(a=>a.counts.total),[3,2,0]);
assert.ok(!JSON.stringify(combined).includes('stale'));
const gap = stats.collect([
    device('online',[station('AA',1,-52)],{unlisted_clients:{1:1,2:2}}),
    device('offline',[],{connected:false,unlisted_clients:{1:8}}),
    device('bad',[],{unlisted_clients:{1:-2,2:'3'}})
]);
assert.deepEqual(gap.all,{total:1,bands:[1,0,0],signal:[1,0,0,0,0]});
assert.deepEqual(gap.aps[0].unlisted,[1,2]);
assert.deepEqual(gap.aps[2].unlisted,[0,0]);
assert.deepEqual(gap.all,gap.aps[0].counts);
assert.equal(gap.aps[0].clients,undefined);
assert.equal(gap.aps[1].counts.total,0);
const named = stats.collect([device('device', [], {model:'TL-AP',alias:'东厅'})]).aps[0];
assert.equal(named.alias,'东厅');
assert.equal(named.model,'TL-AP');
assert.equal(named.id,'device');
const one = radio=>stats.collect([device('one',[station('mac',radio,-66)])]);
assert.deepEqual(one(2).all,{total:1,bands:[0,1,0],signal:[0,1,0,0,0]});
assert.deepEqual(one(1).all.bands,[1,0,0]);
assert.deepEqual(one(0).all.bands,[0,0,1]);
const po = fs.readFileSync(require('./components') + '/luci-i18n-tpac-zh-cn/po/zh_Hans/tpac.po','utf8');
for(const file of ['tpac_topology.js','view/tpac/overview.js']) {
    for(const [,label] of fs.readFileSync(path+file,'utf8').matchAll(/_\('([^']+)'\)/g))
        assert.ok(po.includes('msgid "'+label+'"\nmsgstr "'),label);
}
console.log('TPAC charts: band, RSSI, load, roaming and translations OK');

// A standalone LuCI view can be the first poll on that page. In that case
// poll.add immediately calls its callback before returning.
(async () => {
    let frame, active, queries = 0, paints = 0;
    String.prototype.format = function(...args) { return this.replace(/%d/g,()=>args.shift()); };
    const baseclass = { extend: x=>x };
    const E = (tag,attrs={},children=[]) => ({cls:attrs.class,children,style:{},dataset:{},append(){}, querySelector:()=>null, contains:()=>false, classList:{add(){}}, setAttribute(){}, isConnected:false});
    const document = {getElementById:()=>true, addEventListener(){}, removeEventListener(){}};
    const cards = {root:E, icon:E,productImage:()=>({querySelector:()=>({})}),vlanBadge:id=>E('span',{},[id])};
    const rpc = {declare:()=>async()=>{ queries++; return {devices:[]}; }};
    const poll = {add(fn) { active = fn; fn(); },remove(fn){ if (active===fn) active=null; }};
    let sections, observeStyle, stopped = false, width = 1;
    const dom = {content(node,items){
        if (node.cls !== 'td-content') return;
        paints++;
        sections = items.map(item=>item.cls);
    }};
    const tile = {...E(), getClientRects:()=>[{}], style:{getPropertyValue(key){
        assert.equal(key,'--w');
        return String(width);
    }}};
    class Observer {
        constructor(fn) { observeStyle = fn; }
        observe(el,opts) { assert.equal(el,tile); assert.deepEqual(opts.attributeFilter,['style']); }
        disconnect() { stopped = true; }
    }
    const mod = new Function('baseclass','rpc','poll','dom','cards','stats','E','_','document','L','requestAnimationFrame','MutationObserver',
        fs.readFileSync(path+'tpac_topology.js','utf8'))(baseclass,rpc,poll,dom,cards,stats,E,x=>x,document,{url:()=>''},fn=>{frame=fn;},Observer);
    const panel = mod.attach(null);
    const sample = device('Lobby',[],{
        assigned_slots:['radio1_wlan2','radio2_wlan1'], assigned_vlans:{radio1_wlan2:208},
        apply_slots:{radio1_wlan2:{ssid:'<Lab>'}, radio2_wlan1:{ssid:'Office'},
            radio1_wlan1:{op:'delete',ssid:'Old'}}});
    assert.deepEqual(stats.collect([sample],true).aps[0].networks,[[{ssid:'<Lab>',vlan:208}],[{ssid:'Office',vlan:0}]]);
    assert.equal(stats.collect([sample]).aps[0].networks,undefined);
    panel.update([sample]);
    panel.update([sample]);
    assert.equal(queries,0);
    assert.equal(active,undefined);
    assert.equal(paints,1);
    assert.deepEqual(sections,['td-top','td-charts']);
    panel.update(null);
    assert.ok(panel.picker.hidden);
    assert.deepEqual(sections,[]);
    panel.update([sample]);
    assert.deepEqual(sections,['td-top','td-charts']);
    panel.update([]);
    assert.deepEqual(sections,['td-top']);
    panel.destroy();
    assert.equal(observeStyle,undefined);
    const embedded = mod.attach(tile);
    embedded.isConnected = true;
    frame();
    await active();
    const initial = queries;
    assert.deepEqual(sections,['td-top']);
    for (const [span,expected] of [[2,'td-chart'],[3,'td-chart'],[4,'td-charts'],[1,null],[0,'td-charts']]) {
        const before = paints;
        width = span;
        observeStyle();
        observeStyle(); // a position or height update must not rebuild topology
        assert.deepEqual(sections,expected ? ['td-top',expected] : ['td-top']);
        assert.equal(paints,before+(span===3 ? 0 : 1));
        assert.equal(queries,initial);
    }
    embedded.isConnected = false;
    active();
    assert.equal(stopped,true);
    console.log('Overview and embedded charts: grid resizing, polling and cleanup OK');
})().catch(err=>{console.error(err);process.exitCode=1;});

// LuCI resolves the login page and /admin to its first eligible child
// without changing the address bar. Only enhance TPAC on the dashboard.
function checkPreload(pathname, dispatchpath, dashboard) {
    const provider = fs.readFileSync(extension+'preload/tpacdash.js', 'utf8');
    let watcher, loaded = 0, attached = 0;
    const tile = { isConnected:true, querySelector: s=>s==='.vt-ext' };
    const view = { querySelectorAll: () => ['other','tpac'].map(textContent => ({
        textContent, closest: () => textContent === 'tpac' ? tile : {...tile}
    })) };
    class Observer {
        constructor(scan) { watcher = scan; }
        observe(root) { assert.equal(root,view); }
    }
    const L = {loaded:true, env:{dispatchpath}, require(name) {
        assert.equal(name,'tpac_topology');
        loaded++;
        return Promise.resolve({attach(node) {assert.equal(node,tile); attached++;}});
    }};
    new Function('baseclass','L','location','document','MutationObserver','requestAnimationFrame',provider)(
        {extend:x=>x},L,{pathname},{getElementById:()=>view},Observer,fn=>fn());
    if (watcher) watcher();
    assert.equal(loaded,Number(dashboard),pathname);
    return Promise.resolve().then(()=>assert.equal(attached,Number(dashboard),pathname));
}
Promise.all([
    checkPreload('/cgi-bin/luci/admin',['admin','dashboard'],true),
    checkPreload('/cgi-bin/luci/',['admin','dashboard'],true),
    checkPreload('/cgi-bin/luci/admin/dashboard',['admin','dashboard'],true),
    checkPreload('/cgi-bin/luci/admin/dashboard/',undefined,true),
    checkPreload('/cgi-bin/luci/admin',['admin','status','overview'],false),
    checkPreload('/cgi-bin/luci/admin/services/tpac/aps',['admin','services','tpac','aps'],false)
]).then(()=>console.log('Vantage dashboard entry points and provider isolation OK'))
  .catch(err=>{console.error(err);process.exitCode=1;});
