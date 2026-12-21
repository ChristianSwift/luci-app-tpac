'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const app = __dirname + '/../luci-app-tpac/';
const menu = JSON.parse(fs.readFileSync(app+'root/usr/share/luci/menu.d/luci-app-tpac.json'));
const legacy = menu['admin/services/tpac/topology'];
assert.equal(legacy.title,undefined);
assert.deepEqual(legacy.action,{type:'alias',path:'admin/services/tpac/overview'});

(async () => {
    const candidate = {identity:'unmanaged',status:'pending',model:'test'};
    let devices = [candidate], failed = '', calls = [], frame, tick, destroyed = 0;
    const rpc = {declare:({method})=>async (...params)=>{
        calls.push([method,...params]);
        if (method === failed) throw new Error('unavailable');
        switch (method) {
        case 'status': return {ok:true,profiles:4};
        case 'events': return {events:[]};
        case 'aps': return {devices};
        case 'adopt': devices = [{...candidate,status:'adopted'}]; return {ok:true};
        default: assert.fail(method);
        }
    }};
    const E = (tag,attrs={},children=[])=>({tag,...attrs,children,isConnected:true,
        append(...items){this.children.push(...items);},insertBefore(node){this.children.push(node);}});
    const document = {hidden:false, addEventListener(){},removeEventListener(){}};
    const poll = {add(fn,delay){assert.equal(delay,10);tick=fn;},remove(fn){assert.equal(fn,tick);tick=null;}};
    const cards = {box:(cls,items)=>E(cls,{},items),root:E,link:E,icon:E,heading:E,
        productImage:()=>E('img'),events:()=>E('events'),badge:E};
    const snapshots = [];
    const charts = {attach:()=>({root:E('topology'),picker:E('select'),
        update(items){snapshots.push(items);},destroy(){destroyed++;}})};
    const page = new Function('view','rpc','ui','tr','cards','charts','poll','dom','E','_','document','requestAnimationFrame',
        fs.readFileSync(app+'htdocs/luci-static/resources/view/tpac/overview.js','utf8'))(
        {extend:x=>x},rpc,{createHandlerFn:(_,fn)=>fn},{error:(_,fallback)=>fallback},cards,charts,poll,
        {content(node,children){node.children=children;}},E,x=>x,document,fn=>{frame=fn;});
    const root = page.render(await page.load());
    frame();
    assert.deepEqual(calls,[['status'],['aps'],['events',5]]);
    assert.deepEqual(snapshots,[[candidate]]);
    const pending = root.children.find(n=>n.id==='tpac-discovery');
    await pending.children[1].children[1].children[0].click();
    assert.deepEqual(calls[3],['adopt','unmanaged']);
    assert.equal(pending.children.length,0);
    assert.equal(snapshots.at(-1)[0].status,'adopted');
    failed = 'events';
    await Promise.all([tick(),tick()]);
    assert.equal(snapshots.length,3);
    assert.equal(snapshots.at(-1),devices);
    failed = 'aps';
    await tick();
    assert.equal(snapshots.at(-1),null);
    document.hidden = true;
    await tick();
    assert.equal(snapshots.length,4);
    root.isConnected = false;
    tick();
    assert.equal(tick,null);
    assert.equal(destroyed,1);
    console.log('Overview: legacy link, single AP snapshot, adoption, partial errors and cleanup OK');
})().catch(err=>{console.error(err);process.exitCode=1;});
