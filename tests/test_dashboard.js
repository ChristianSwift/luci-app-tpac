'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = __dirname + '/../luci-app-tpac-dashboard/htdocs/luci-static/resources/';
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
