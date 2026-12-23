'use strict';
// Test real LuCI render helpers and the RPC calls; no external JS dependencies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const root = __dirname + '/../luci-app-tpac/htdocs/luci-static/resources/';
const read = file => fs.readFileSync(root + file,'utf8');
const client = read('view/tpac/clients.js');
const lang = fs.readFileSync(require('./components') + '/luci-i18n-tpac-zh-cn/po/zh_Hans/tpac.po','utf8');
for (const file of ['tpac_fleet.js','tpac_diagnostics.js','view/tpac/groups.js','view/tpac/jobs.js','view/tpac/tuning.js','view/tpac/profiles.js','view/tpac/overview.js','tpac_ui.js','tpac_radio.js','tpac_dhcp.js','view/tpac/clients.js','view/tpac/settings.js','view/tpac/aps.js','tpac_topology.js']) {
	for (const [,label] of read(file).matchAll(/_\('([^']+)'\)/g))
		assert.ok(lang.includes('msgid "'+label+'"\nmsgstr "'),file+' - '+label);
}
const calls = [], buttons = [], nodes = [];
const pageDocument = {activeElement:null, hidden:false};
function E(tag,attrs={},children=[]) {
	const node = {tag, ...attrs,children,style:{},dataset:{},classList:{add(){}},
		appendChild(c){ this.children.push(c); }, append(...values){ this.children.push(...values); },
		replaceChildren(...values){ this.children = values; },
		querySelector(s){ return nodes.find(n=>n.class===s.slice(1)); }, getAttribute(k){ return this[k]; }, focus(){ pageDocument.activeElement=this; },
		setAttribute(k,v){ this[k]=v; }, contains(){ return false; }, showModal(){ this.open=true; }, close(){ this.open=false; }};
	nodes.push(node);
	if(tag==='button') buttons.push(node);
	return node;
}
const L = {url:(...s)=>'/'+s.join('/'),resource:n=>'/assets/'+n,hasViewPermission:()=>true};
const station = {mac:'02:00:00:00:00:01',online:true,ip:'192.0.2.2',radio:2,ssid:'<Office>',ap:'A',vlan:208,
	identification:{name:'iPhone',type:'phone',icon:'phone',brand:'Apple',model:'A123',confidence:{brand:'medium'},
		overrides:{brand:'Apple'},manual:true,conflicts:[],sources:['manual'],evidence:{}}};
const unknown = {mac:'02:00:00:00:00:02',online:true,identification:{confidence:{},icon:'../../path'}};
const snapshot = {identification_active:true,clients:[station,unknown,{...station,online:false,mac:'02:00:00:00:00:03'}]};
let failed=false;
const rpc = {declare:spec=>async(...args)=>{
	calls.push([spec.method,...args]);
	if(spec.method==='clients_all') return snapshot;
	if(spec.method==='client') { if(failed) throw Error(); return {client:station,history:[]}; }
	return {ok:true};
}};
const cards = {icon:n=>E('i',{name:n}),root:n=>E('div',{id:n}),box:(n,c)=>E('div',{class:n},c),
	badge:v=>E('span',{},[v]),fact:(a,b)=>E('div',{},[a,b]),eventRows:()=>E('div'),eventInfo:e=>e};
cards.hint = new Function('baseclass','rpc','document','E','_',read('tpac_ui.js'))(
    {extend:x=>x},{declare:()=>null},{createElementNS:(_,tag)=>E(tag)},E,x=>x).hint;
const dom = {content:(el,c)=>{el.children=c;}};
let mount, refreshAddress, tick, unmount=false, hashchange;
const location = {hash:'#brand=Apple'};
const owner = new Function('rpc','E','_','L','cards','view','location','ui','dom','requestAnimationFrame','poll','window','document','reservations',
	client + '\n')(rpc,E,v=>v,L,cards,{extend:v=>v},location,{createHandlerFn:(_,fn)=>fn},dom,fn=>{mount=fn;},
	{add:(fn,interval)=>{if(interval===3) refreshAddress=fn;else tick=fn;},remove:fn=>{unmount=fn===tick;}},
	{addEventListener:(type,fn)=>{hashchange=fn;},removeEventListener:()=>{hashchange=null;}},pageDocument,{panel:c=>E("div",{mac:c.mac})});
const helpers = new Function('rpc','E','_','L','cards','ui', client.split('return view.extend')[0] +
	'return {matches,avatar,duration,editor,title};')(rpc,E,v=>v,L,cards,{createHandlerFn:(_,fn)=>fn});
const online = {scope:'online',q:'',filters:{}};
for(const q of ['iphone','apple','02:00','192.0.2.2','a123','<office>'])
	assert.ok(helpers.matches(station,{...online,q}));
assert.ok(helpers.matches(station,{...online,filters:{vlan:'208',band:'5 GHz',ssid:'<Office>',brand:'Apple',type:'phone',ap:'A'}}));
assert.ok(!helpers.matches(station,{...online,scope:'offline'}));
assert.ok(!helpers.matches(station,{...online,filters:{vlan:'0'}}));
assert.equal(helpers.avatar(unknown).children[0].src,'/assets/tpac-identification/other.svg');
for (const [brand,confidence,expected] of [['brand-apple','high','brand-apple'],['brand-apple','medium','other'],
	['brand-tp-link','high','brand-tp-link'],['brand-../a','high','other']]) {
	const avatar = helpers.avatar({identification:{icon:brand,confidence:{brand:confidence}}});
	assert.equal(avatar.children[0].src,'/assets/tpac-identification/'+expected+'.svg');
}
assert.equal(helpers.title(unknown),'Unknown device');
assert.equal(helpers.duration({online:false}),'Offline');
assert.equal(helpers.title({...station,name:'Legacy'}),'Legacy');
assert.equal(helpers.title({...station,name:'Legacy',identification:{...station.identification,manual_name:true}}),'iPhone');

const charts = new Function('rpc','E','_','L','cards',read('tpac_topology.js').split('function attach(tile)')[0]+
	'\nreturn deviceCharts;')(rpc,E,v=>v,L,cards);
charts({brand:[{label:'Lab & <Test>',count:1},{label:'',count:1}],type:[{label:'phone',count:1},{label:'',count:1}]});
const links = nodes.filter(n=>n.class==='td-category');
assert.equal(links[0].href,'/admin/services/tpac/clients#brand=Lab%20%26%20%3CTest%3E');
assert.ok(links[1].href.endsWith('#brand='));
assert.ok(links[2].href.endsWith('#type=phone'));
assert.equal(links.length,7);
(async()=>{
	const root=owner.render(snapshot);
	root.isConnected=true;mount();
	const grid=nodes.find(n=>n.class==='client-grid');
	const rows=()=>grid.children.filter(n=>n.class==='tp-client-row');
	assert.equal(rows().length,1);
	location.hash='#brand=';hashchange();
	assert.equal(rows().length,1);
	assert.equal(rows()[0].children[1].children[0],'—');
	location.hash='';hashchange();
	assert.equal(rows().length,2);
	await rows()[0].click();
	const before=calls.length;
	await tick();assert.equal(calls.length,before,'drawer must not be repainted while editing');
	const name=nodes.find(n=>n['aria-label']==='Name');
	name.value='North';
	const original=station.ip;
	station.ip='192.0.2.88';
	await refreshAddress();
	assert.deepEqual(calls.at(-1),['client',station.mac]);
	const fact=nodes.find(n=>n.children[0]==='IP' && n.children[1]?.class==='row');
	assert.equal(fact.children[1].children[0].children[0],station.ip);
	assert.equal(name.value,'North');
	const warning=nodes.find(n=>n.tag==='small' && n.role==='status');
	failed=true;
	await refreshAddress();
	assert.equal(warning.hidden,false);
	assert.equal(fact.children[1].children[0].children[0],station.ip);
	failed=false;
	Object.assign(station,{online:false,last_seen:12345,ssid:'New SSID',radio:1,vlan:77,ap_alias:'New AP'});
	await refreshAddress();
	assert.equal(warning.hidden,true);
	const facts=nodes.find(n=>n.class==='identity-facts');
	const values=JSON.stringify(facts.children);
	for(const key of ['New SSID','New AP','2.4 GHz','77','Last seen','Last known IP']) assert.ok(values.includes(key),key);
	assert.equal(name.value,'North');
	station.online=true;
	station.ip=original;
	await buttons.find(b=>b.class && b.class.endsWith('cbi-button-save')).click();
	assert.deepEqual(calls.find(c=>c[0]==='client_identity'),['client_identity',station.mac,{name:'North'}]);
	await buttons.find(b=>b.class && b.class.endsWith('cbi-button-action')).click();
	assert.deepEqual(calls.find(c=>c[0]==='client_reset'),['client_reset',station.mac]);
	nodes.find(n=>n.tag==='dialog').close();
	const returnedTo=rows()[0];
	const help = buttons.find(b=>b.class==='tp-mac-help');
	let stopped=false;
	help.click({preventDefault(){},stopPropagation(){stopped=true;}});
	assert.ok(stopped);
	const notice=nodes.find(n=>n.id===help['aria-describedby']);
	assert.equal(notice.role,'tooltip');
	assert.match(notice.textContent,/DHCP reservation/);
	assert.equal(help['aria-label'],'Why can the MAC address change?');
	assert.ok(!nodes.some(n=>n.class==='tp-mac-dialog'));
	returnedTo.closest=()=>returnedTo;
	returnedTo.matches=()=>false;
	returnedTo.focus();
	root.contains=grid.contains=n=>n===returnedTo;
	const reads=calls.length;
	await tick();
	assert.equal(calls.length,reads+1,'polling resumes when the drawer returns focus to a row');
	assert.notEqual(rows()[0],returnedTo);
	assert.equal(pageDocument.activeElement.class,'tp-client-open');
	root.isConnected=false;
	tick();
	assert.ok(unmount && !hashchange);
	L.hasViewPermission=()=>false;
	helpers.editor(station,owner,()=>{});
	assert.equal(buttons.at(-1).disabled,true);
	console.log('Client drawer, filters, permission, distribution links and translations OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
