'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const base = __dirname + '/../luci-app-tpac/';
const source = fs.readFileSync(base + 'htdocs/luci-static/resources/tpac_fleet.js', 'utf8');
const menu = JSON.parse(fs.readFileSync(base + 'root/usr/share/luci/menu.d/luci-app-tpac.json'));
const acl = Object.values(JSON.parse(fs.readFileSync(base + 'root/usr/share/rpcd/acl.d/luci-app-tpac.json')))[0];
for (const name of ['groups'])
    assert.equal(menu['admin/services/tpac/'+name].action.path, 'tpac/'+name);
assert.ok(acl.write.ubus.tpac.includes('fleet'));
assert.ok(!acl.read.ubus.tpac.includes('fleet'));
for (const name of ['operations','measurements','diagnostics','tuning_history'])
    assert.ok(acl.read.ubus.tpac.includes(name));
String.prototype.format = function (...args) { return this.replace(/%s/g, () => args.shift()); };
function E(tag, attrs={}, children=[]) {
    return {tag,...attrs,children,options:tag==='select'?children:null,addEventListener(name,fn){this[name]=fn;},setAttribute(){},
        value:attrs.value || '', append(x){this.children.push(x);}};
}
const calls = [];
let writable = false, modal;
const rpc = {declare: ({method})=> async(...args)=>{calls.push([method,...args]);return {ok:true};}};
const cards = {box:(css, children)=>E('div',{css},children),icon:x=>x,badge:x=>x};
const ui = {showModal(label, body) {modal = body;},hideModal(){}};
const f = new Function('baseclass','rpc','ui','cards','tr','E','_','L','crypto',source)(
    {extend:x=>x},rpc,ui,cards,{message:x=>x},E,x=>x,{hasViewPermission:()=>writable},
    require('node:crypto').webcrypto);
const cfg = {groups:{old:{name:'Floor 1'}},templates:{}};
const row = {identity:'ap',name:'A',previous_group:'old',group:'new',clients:3,
    state:'ready',effective:{'radio/2/power':17},sources:{'radio/2/power':'group/new'},
    steps:[{kind:'radio',number:2,diff:{power:[20,17]}}],
    ssids:[{ssid:'Main',number:2,vlan:208},{ssid:'Unaffected',number:1}]};
const plan = {labels:{groups:{new:'Floor 2'},templates:{}},rows:[row],changed:true,id:'token',counts:{ready:1}};
const dump = () => JSON.stringify(modal);
f.review(plan,{config:cfg});
assert.match(dump(),/Floor 1/);
assert.match(dump(),/Floor 2/);
assert.match(dump(),/VLAN 208/);
assert.doesNotMatch(dump(),/Unaffected/);
assert.match(dump(),/17 dBm/);
const policyRow = {identity:'ap', name:'A', state:'unchanged', steps:[], effective:{
    'policy/1/channel':'auto','policy/1/channels':[6],'policy/1/maintenance':{start:'22:00',stop:'06:00',days:[0,4]}},
    sources:{'policy/1/channel':'ap','policy/1/channels':'ap','policy/1/maintenance':'ap'}};
const configPreview = {mode:'apply',changed:true,rows:[policyRow],counts:{unchanged:1}};
const prior = {identity:'ap',effective:{'policy/1/channels':[1,11]},sources:{'policy/1/channels':'ap'}};
f.review(configPreview,{config:cfg,devices:[prior]});
assert.match(dump(),/Controller settings only/);
assert.doesNotMatch(dump(),/Unchanged|Start pilot/);
assert.match(dump(),/1, 11/);
assert.match(dump(),/Mon Fri · 22:00/);
assert.deepEqual(configPreview.counts,{unchanged:1});
f.review({...configPreview,mode:'optimize',changed:false},{config:cfg,devices:[prior]});
assert.doesNotMatch(dump(),/Controller settings only/);
assert.match(dump(),/Unchanged/);
f.review(plan,{config:cfg});
assert.equal(calls.length,0);
assert.ok(f.button('test',()=>{}).disabled);
assert.ok(!f.button('read',()=>{},'',true).disabled);
writable = true;
assert.ok(!f.button('test',()=>{}).disabled);
assert.equal(f.format('kick',0),'Disabled');
assert.equal(f.format('enabled',false),'Disabled');
assert.equal(f.format('power','default'),'AP default');
const policy = {channels:[6]};
const pool = f.pool('channel',[1,6,11],undefined,[6,11]);
pool.read(policy);
assert.deepEqual(policy,{});
pool.input.value='limit';
pool.input.change();
pool.read(policy);
assert.deepEqual(policy,{channels:[6,11]});
pool.input.value='all';
pool.read(policy);
assert.deepEqual(policy,{channels:[]});
const power = f.pool('power',[17,20],undefined);
power.input.value='limit';
assert.throws(()=>power.read(policy),/Select at least one value/);
const offline = f.pool('power',[],[17]);
offline.read(policy);
assert.deepEqual(policy.powers,[17]);
assert.equal(f.format('powers',[17,20]),'17 dBm, 20 dBm');
assert.equal(f.format('channels',[]),'All permitted values');
const maintenance = f.maintenance({start:'22:00',stop:'06:00',days:[0,4]});
let obj = {};
maintenance.read(obj);
assert.deepEqual(obj.maintenance,{start:'22:00',stop:'06:00',days:[0,4]});
maintenance.input.checked=false;
maintenance.read(obj);
assert.deepEqual(obj,{});
console.log('Fleet menu, ACLs, proposed labels, scoped impact and maintenance windows OK');
for (const name of ['groups','jobs']) assert.equal(menu['admin/services/tpac/'+name].title,undefined);
for (const [from,to] of Object.entries({jobs:'logs',tuning:'profiles'}))
    assert.deepEqual(menu['admin/services/tpac/'+from],{action:{type:'alias',path:'admin/services/tpac/'+to}});

const taskModule = new Function('baseclass','cards','f','_',fs.readFileSync(
    base+'htdocs/luci-static/resources/tpac_tasks.js','utf8'))(
    {extend:o=>o},cards,{when:String,badge:state=>({textContent:state})},s=>s);
const entries = taskModule.records({
    devices:[{identity:'a1', name:'Hall'}],
    jobs:['completed','confirming','recovery_failed'].map((state,i)=>({
        id:'task'+i,created:100,updated:120,state,mode:'optimize',rows:[{identity:'a1'}]
    })),
    audit:[{action:'save',at:130,revision:4,source:'luci'}]
},()=>{});
assert.deepEqual(entries.map(e=>e.category),['tasks','tasks','tasks','config']);
assert.equal(entries[0].active,false);
assert.match(entries[0].search,/hall.*task0.*a1/);
assert.equal(entries[1].active,true);
assert.equal(entries[2].issue,true);

// A timer always returns to its original setting on success. Only AP
// confirmation counts, including in a partially completed multi-AP job.
const ledTasks = new Function('baseclass','cards','f','E','tr','_',fs.readFileSync(
    base+'htdocs/luci-static/resources/tpac_tasks.js','utf8'))(
    {extend:o=>o},{...cards,section:(header,rows)=>({header,rows}),fact:(label,value)=>[label,value]},
    {...f,link:()=>E('a'),impact:()=>'',button:x=>x,badge:state=>({textContent:state})},E,{message:s=>s},s=>s);
function ledResult(state, rowStates, wasOn = true) {
    return ledTasks.records({devices:[],audit:[],jobs:[{
        state,mode:'timer',id:'abcdef012345',source:'luci',operator:'admin',created:100,
        rows:rowStates.map((s,i)=>({identity:'ap'+i,name:'Lobby',state:s,
            steps:[{kind:'led',before:wasOn,after:!wasOn}]}))
    }]},()=>{})[0];
}
for (const wasOn of [true,false]) {
    const done = ledResult('completed',['succeeded'],wasOn);
    assert.equal(done.title,'LED trial · Restored');
    const panel=done.card();
    assert.deepEqual(panel.header.children.slice(2,4).map(n=>n.children),[['LuCI · admin'],['#abcdef01']]);
    assert.deepEqual(panel.rows[0].children[2].children,
        [['Before trial',wasOn?'On':'Off'],['During trial',wasOn?'Off':'On'],['After restore',wasOn?'On':'Off']]);
}
for (const state of ['sent','led_trial','rolling_back','cancelled','recovery_failed']) {
    const item=ledResult(state,[state]);
    assert.doesNotMatch(item.title+JSON.stringify(item.card()),/Restored|After restore/);
}
const mixed=ledResult('partial',['succeeded','recovery_failed']);
assert.equal(mixed.title,'LED trial · partial');
assert.match(JSON.stringify(mixed.card().rows[0]),/After restore/);
assert.doesNotMatch(JSON.stringify(mixed.card().rows[1]),/After restore/);

// Evaluate exactly the schedule cards used by settings, with the old AP-wide
// timer present as a decoy. No additional methods are exported to LuCI.
const internals = new Function('baseclass','cards','f','_',fs.readFileSync(
    base+'htdocs/luci-static/resources/tpac_tasks.js','utf8').replace(
    'return baseclass.extend({mount:', 'return baseclass.extend({timers,compatibility,mount:'))(
    {extend:o=>o},cards,{when:String,badge:s=>'state/'+s,button:x=>x,parts:a=>a},s=>s);
const schedule = {group:'g',days:[0],enabled:true,on:true};
const rendered = internals.timers({
    devices:[{identity:'a1',name:'Hall',timer:{state:'confirmed',at:99}}],
    config:{groups:{g:{members:['a1']}},schedules:{am:{...schedule,name:'Morning'},pm:{...schedule,name:'Evening'}}},
    timers:{am:{active:true,results:{a1:{state:'clock',last_success:72}}},pm:{active:false,results:{}}},clock_ready:false
},()=>{});
const cardsByTime = rendered.children[1].children;
assert.match(JSON.stringify(cardsByTime[1]),/state\/clock.*Last applied.*72/);
assert.match(JSON.stringify(cardsByTime[2]),/Not run yet/);
assert.doesNotMatch(JSON.stringify(cardsByTime),/state\/confirmed/);
const migration = JSON.stringify(internals.compatibility({review:['admission','encoding','slot8'],pending:true}));
assert.match(migration,/MAC access rules/);
assert.match(migration,/GBK/);
assert.match(migration,/Finish active trials/);
const audited = taskModule.records({devices:[{identity:'aa',name:'Lobby'}],jobs:[],
    audit:[{at:200,source:'luci',operator:'admin',revision:12,targets:['aa'],action:'confirm',job:'abcd1234',outcome:'accepted'}]},()=>{});
assert.match(audited[0].details,/LuCI.*admin.*r12.*abcd1234.*Lobby.*Accepted/);
assert.ok(audited[0].search.includes('admin'));

// The settings page must follow command, confirmation and restoration
// without polling while both panels are closed or replacing unchanged rows.
async function schedulePolling() {
    const panels = [], timers = new Set(), visibility = {hidden:false};
    let reads = 0, paints = 0, result = null;
    const clock = {
        add(fn, seconds) { assert.equal(seconds,10);timers.add(fn); },
        remove(fn) { timers.delete(fn); }
    };
    const views = { ...cards, root:()=>({isConnected:true,append:(...parts)=>panels.push(...parts)}),
        box:(css,children)=>({css,children,replaceChildren(x) { this.children=[x];paints++; }}) };
    const loader = {
        ...f, more:(label,contents)=>E('details',{open:false},contents),
        load: async function () {
            reads++;
            return {config:{groups:{},schedules:{test:{...schedule,group:undefined,ap:'a1',name:'Test'}}},
                devices:[{identity:'a1',name:'Hall'}],clock_ready:true,revision:1,
                timers:{test:{active:true,results:result ? {a1:result} : {}}},migration:{review:[]}};
        }
    };
    const view=new Function('baseclass','cards','f','_','poll','document','E',fs.readFileSync(
        base+'htdocs/luci-static/resources/tpac_tasks.js','utf8'))(
        {extend:o=>o},views,loader,s=>s,clock,visibility,E);
    const mounted=view.mount(), [led,preflight]=panels;
    assert.equal(reads,0);
    led.open=true;
    await led.toggle();
    assert.match(JSON.stringify(led),/Not run yet/);
    const tick=[...timers][0];
    await tick();
    assert.equal(paints,2);
    visibility.hidden=true;
    await tick();
    assert.equal(reads,2);
    visibility.hidden=false;
    result={state:'confirmed',restoring:true,last_success:99};
    await tick();
    assert.match(JSON.stringify(led),/Restore LED/);
    assert.doesNotMatch(JSON.stringify(led),/Not run yet/);
    preflight.open=true;
    await preflight.toggle();
    led.open=false;
    await led.toggle();
    assert.equal(timers.size,1);
    preflight.open=false;
    await preflight.toggle();
    assert.equal(timers.size,0);
    led.open=true;
    await led.toggle();
    mounted.isConnected=false;
    await tick();
    assert.equal(timers.size,0);
}
schedulePolling().catch(e=>{console.error(e);process.exitCode=1;});
