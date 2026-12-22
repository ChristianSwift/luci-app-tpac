'use strict';
const assert = require('node:assert/strict');
const js = require('node:fs').readFileSync(__dirname + '/../luci-app-tpac/htdocs/luci-static/resources/tpac_dhcp.js','utf8');
const client = {mac:'02:00:00:ab:10:02',ip:'192.0.2.117'};
const host = {'.anonymous':true,'.name':'cfg001',ip:'192.0.2.50',mac:[client.mac.toUpperCase()]};
const devices = [{up:true,interface:'guest','ipv4-address':[{address:'192.0.2.1',mask:25}]}];
const pools = [{interface:'guest'}];
const writes = []; let pending = [];
let hosts = {}, allowed = true, changes = 0;
const rpc = {declare:spec=>async(...args)=>{
	assert(spec.reject);
	if (spec.method==='access') return {access:allowed};
	if (spec.method==='get') return {values:args[1]==='host'?hosts:pools};
	if (spec.method==='dump') return {interface:devices};
	if (spec.method==='getDHCPLeases') return {dhcp_leases:[]};
	if (spec.method==='changes') return {changes:pending};
	writes.push([spec.method,...args]);
	if (spec.method==='add') {
		pending=[['add','cfg001','host'],['set','cfg001','ip',args[2].ip],['list-add','cfg001','mac',host.mac[0]]];
		return {section:'cfg001'};
	}
	if (spec.method==='commit') { pending=[]; hosts={host}; }
	return {};
}};
const E=(tag,attrs={},children=[])=>({tag,...attrs,children,append(...c){children.push(...c);},replaceChildren(...c){children.splice(0,children.length,...c);}});
const {inspect,stage,panel} = Function('rpc','_','L','E','ui',js.split('return baseclass.extend')[0]+'return {inspect,stage,panel}')(
	rpc,x=>x,{url:()=>'',hasViewPermission:()=>true},E,{changes:{init(){changes++;}}});
const check=(rows=[],leases=[])=>inspect(client,rows,pools,devices,leases);
for(const ip of ['','1.2.3','127.0.0.1','192.0.2.00','192.0.2.0','192.0.2.1','192.0.2.127','192.0.2.129','192.0.2.256','::1'])
	assert(check().validate(ip),ip);
assert.equal(check().validate(client.ip),'');
assert(check([{...host,mac:'02:00:00:00:00:01'}]).validate(host.ip));
assert(check([],[{ipaddr:host.ip,macaddr:'other'}]).validate(host.ip));
assert.equal(check([host],[{ipaddr:host.ip,macaddr:client.mac}]).validate(host.ip),'');
assert(check([host,host]).ambiguous);
assert(check([{...host,mac:[client.mac,'02:00:00:00:00:01']}]).ambiguous);
assert(inspect(client,[],[{interface:'guest',ignore:'1'}],devices,[]).validate(client.ip));
(async()=>{
	const body=panel(client);
	await new Promise(resolve=>setImmediate(resolve));
	const controls=()=>body.children.find(c=>c.class==='tp-reservation').children;
	const [input,button]=controls();
	assert.equal(button.textContent,'Reserve');
	assert.equal(input.value,client.ip);
	await button.click();
	assert.deepEqual(writes.pop(),['commit','dhcp']);
	assert.deepEqual(writes.pop(),['add','dhcp','host',{mac:host.mac,ip:client.ip}]);
	const [edit,action]=controls();
	assert.equal(action.textContent,'Remove reservation');
	edit.value=client.ip; edit.input();
	assert.equal(action.textContent,'Update');
	edit.value=host.ip; edit.input();
	assert.equal(action.textContent,'Remove reservation');
	pending=[['set','lan','ignore','1']];
	await action.click();
	assert.equal(writes.length,0);
	assert.equal(changes,1);
	pending=[];
	hosts={host};
	await stage(client,host,client.ip);
	assert.deepEqual(writes.pop(),['set','dhcp','cfg001',{ip:client.ip}]);
	await stage(client,host,null);
	assert.deepEqual(writes.pop(),['delete','dhcp','cfg001',undefined]);
	hosts={host:{...host,name:'Printer'}};
	await assert.rejects(stage(client,host,null));
	await stage(client,hosts.host,null);
	assert.deepEqual(writes.pop(),['delete','dhcp','cfg001','ip']);
	allowed=false;
	await assert.rejects(stage(client,hosts.host,client.ip));
	assert.equal(writes.length,0);
	console.log('DHCP reservation controls, subnet checks, conflicts and permissions OK');
})().catch(e=>{console.error(e);process.exitCode=1;});
