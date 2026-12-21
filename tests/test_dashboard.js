'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = __dirname + '/../luci-app-tpac-vantage-dashboard/htdocs/luci-static/resources/';
const stats = new Function('baseclass', fs.readFileSync(path+'tpac_stats.js','utf8'))({extend: x=>x});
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
const named = stats.collect([device('device', [], {model:'TL-AP',alias:'东厅'})]).aps[0];
assert.equal(named.alias,'东厅');
assert.equal(named.model,'TL-AP');
assert.equal(named.id,'device');
const one = radio=>stats.collect([device('one',[station('mac',radio,-66)])]);
assert.deepEqual(one(2).all,{total:1,bands:[0,1,0],signal:[0,1,0,0,0]});
assert.deepEqual(one(1).all.bands,[1,0,0]);
assert.deepEqual(one(0).all.bands,[0,0,1]);
const po = fs.readFileSync(__dirname + '/../ci/language/po/zh_Hans/tpac.po','utf8');
for(const file of ['tpac_charts.js','view/tpac/topology.js']) {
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
    const E = () => ({style:{},append(){}, querySelector:()=>null, contains:()=>false, classList:{add(){}}, setAttribute(){}, isConnected:false});
    const document = {getElementById:()=>true, addEventListener(){}, removeEventListener(){}};
    const cards = {root:E, icon:E};
    const rpc = {declare:()=>async()=>{ queries++; return {devices:[]}; }};
    const poll = {add(fn) { active = fn; fn(); },remove(fn){ if (active===fn) active=null; }};
    const dom = {content(node,items){ if (items.length===2) paints++; }};
    const mod = new Function('baseclass','rpc','poll','dom','cards','stats','E','_','document','L','requestAnimationFrame',
        fs.readFileSync(path+'tpac_charts.js','utf8'))(baseclass,rpc,poll,dom,cards,stats,E,x=>x,document,{url:()=>''},fn=>{frame=fn;});
    const root = mod.attach(null);
    assert.equal(queries,0);
    root.isConnected = true;
    frame();
    assert.equal(typeof active,'function');
    await active();
    assert.equal(queries,1);
    await active();
    assert.equal(queries,2);
    assert.equal(paints,1); // unchanged data preserves the DOM and wire animation
    root.isConnected = false;
    active();
    assert.equal(active,null);
    console.log('Standalone polling starts after mount and stops after detaching');
})().catch(err=>{console.error(err);process.exitCode=1;});

// LuCI resolves the login page and /admin to its first eligible child
// without changing the address bar. Only enhance TPAC on the dashboard.
function checkPreload(pathname, dispatchpath, dashboard) {
    const provider = fs.readFileSync(path+'preload/tpacdash.js', 'utf8');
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
        assert.equal(name,'tpac_charts');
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
