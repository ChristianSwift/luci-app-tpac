'use strict';
// Run LuCI's own render helpers with a minimal text-only element tree.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = fs.readFileSync(__dirname + '/../luci-app-tpac/htdocs/luci-static/resources/tpac_tuning.js', 'utf8');
const E = (tag, attrs, children = []) => ({
	tag, children, style:{}, append(...values) { this.children.push(...values); }
});
const box = (tag, values) => E(tag, {}, values);
const text = n => Array.isArray(n) ? n.map(text).join(' ') :
	(n && typeof n === 'object' ? text(n.children) : String(n ?? ''));
const cards = {
	box, badge: name => name, fact: (name, value) => box('fact', [name, value])
};
const fleet = {
	more: (label, rows) => box('details', [label, ...rows]), when: String, band: String,
	format: (k, v) => v, button: name => name, link: (page, label) => label, reason: key => key
};
String.prototype.format = function(...args) { return this.replace(/%d/g, () => args.shift()); };
const render = new Function('rpc','cards','f','E','_',source.slice(0,source.indexOf('function policyFor')) +
	source.slice(source.indexOf('function readMetric'),source.indexOf('function matrix')) +
	'return {guardPanel,neighborList,measurements,remainingTime,spectrum,localReports,legacyAdvice};')({declare() {}},cards,fleet,E,v => v);

const measurement = (origin, state = 'fresh', count = 2) => ({
	survey: {anonymous: true}, metrics: [{source:origin, state, field:'neighbors', at:123,
		value:Array.from({length:count}, () => ({channel:11,width:20,rssi:-57}))}]
});
const anon = measurement('mac_cca');
assert.match(text(render.neighborList(anon,[])), /2 BSS.*serving channel is excluded/);
assert.match(text(render.measurements(anon)), /Neighbor scan 2 BSS/);
assert.match(text(render.measurements(measurement('linux_survey','fresh',0))), /0 BSS/);
assert.equal(render.neighborList(measurement('mac_cca','expired'),[]),'');
assert.doesNotMatch(text(render.measurements(measurement('mac_cca','expired'))), /Expired BSS/);
assert.doesNotMatch(text(render.neighborList(measurement('ap_report'),[])), /BSS|excluded/);
assert.match(text(render.measurements(measurement('ap_report'))), /Neighbor APs 2 /);
assert.equal(render.remainingTime(1),'1 min');
assert.equal(render.remainingTime(3600),'1 h');
assert.equal(render.remainingTime(3601),'1 h 1 min');
const guard = {requested:true,enabled:true,eligible:false,windows:2,required:3,attempts_24h:4,limit:2,
	cooldown:3601,probe:{registered:true,fresh:true,vlan:0,at:100},reasons:['daily_limit']};
const display = text(render.guardPanel({identity:'ap'}, {radios:[{number:1,guard}]}));
assert.match(display,/Probe online.*Untagged.*Matching windows 2 \/ 3/);
assert.match(display,/Attempts in 24 h 4 Automatic trials left 0 \/ 2/);
assert.match(display,/Cooldown · 1 h 1 min.*daily_limit/);
assert.doesNotMatch(display,/4 \/ 2|-2 \/ 2/);
const channel = {radio_id:1,allowed:{channel:[0,1,6,11]},desired:{channel:0,width:20},observed:{channel:9}};
const scope = text(render.spectrum(channel,{metrics:[]}));
assert.doesNotMatch(scope,/\b0\b/);
assert.match(scope,/1 .*6 .*9 .*11/);
const d = {identity:'ap',radios:[channel]};
const info = {advertised:{rrm:false,dcs:true}};
const stats = text(render.localReports(d,info));
assert.match(stats,/Automatic \(AP\).*Not advertised by AP/);
assert.match(stats,/Coordinated power \(TPC\).*No peer measurements advertised/);
assert.doesNotMatch(stats,/%|Channel utilization/);
const tpc = state => text(render.localReports(d,{advertised:{rrm:true},radios:[
	{number:1,native:{tpc:{state,power:17}}}
]}));
assert.match(tpc('estimate'),/Estimated power · 17 dBm/);
assert.match(tpc('incomplete'),/Incomplete AP reports/);
assert.doesNotMatch(tpc('no_report'),/17 dBm/);
const standalone = text(render.guardPanel(d,{radios:[{number:1,guard:{
	...guard,probe:{},reasons:['ap_local_channel','missing_probes']
}}]}));
assert.match(standalone,/Automatic \(AP\).*inactive/);
assert.doesNotMatch(standalone,/Pair a probe|missing_probes|No paired probe|probe\.py/);
assert.equal(render.localReports(d,null),'');
console.log('Survey sources, expiry, trial allowance, local channels and TPC status passed');

assert.equal(render.legacyAdvice(info),'');
const suggestion = text(render.legacyAdvice({radios:[{number:1,compatibility:{
	state:'estimate',clients:0,peers:1,field:'channel',current:6,proposed:11,source:'inventory'
}}]}));
assert.match(suggestion,/Channel 6 → 11.*Clients 0.*Estimated from group channels.*No changes are applied/);
assert.doesNotMatch(suggestion,/dBm|Measured/);

// Exercise the actual one-click loop with two eligible radios. A legacy
// request consumes the checkbox and stops after its first successful job.
(async function () {
	const calls = [], trial = {input:{checked:true}}, hint = {hidden:false};
	const service = {
		load:async () => ({revision:3,devices:[{identity:'lab',connected:true,
			radios:[1,2].map(radio_id => ({radio_id,can_apply:true}))}]}),
		action:async (kind,args) => {
			calls.push([kind,args]);
			return kind === 'optimize' ? {counts:{ready:1},id:'test'} : {state:'completed'};
		},
		id:() => 'key', checked:v => v
	};
	const run = new Function('f','trial','trialHint','_',`
		const status = {}, root = {isConnected:true}, allLocal = () => false;
		const measures = async () => ({devices:[]}), draw = () => {};
		let data, sensors;
		${source.slice(source.indexOf('async function automatic()'),source.indexOf('var go = btn('))}
		return automatic;
	`)(service,trial,hint,v => v);
	await run();
	assert.equal(trial.input.checked,false);
	assert.equal(hint.hidden,true);
	assert.equal(calls.length,2);
	assert.equal(calls[0][1].compatibility,true);
	await run();
	assert.equal(calls.length,6);
	assert.equal(calls[2][1].compatibility,undefined);
})().catch(err => { console.error(err); process.exitCode = 1; });
