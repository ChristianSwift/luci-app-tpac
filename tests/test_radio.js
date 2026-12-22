'use strict';
// Exercise the real render helpers and payloads without a browser dependency.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const read = name => fs.readFileSync(__dirname + '/../luci-app-tpac/htdocs/luci-static/resources/' + name,'utf8');
String.prototype.format = function (...args) { return this.replace(/%s/g,() => args.shift()); };
const nodes = el => typeof el === 'object' ? [el,...el.children.flatMap(nodes)] : [];
const text = el => typeof el === 'string' ? el : el.textContent || el.children.map(text).join(' ');
const find = (el,tag,label) => nodes(el).find(n => n.tag === tag && (n['aria-label'] === label || text(n) === label));
function E(tag,attrs={},children=[]) {
    return {tag,...attrs,children,classList:{toggle(){}},setAttribute(){},
        append(...items) { this.children.push(...items); },
        appendChild(item) { this.append(item); },
        replaceChildren(...items) { this.children=items; },
        querySelector(sel) { return nodes(this).find(n => (n.class || '').split(' ').includes(sel.slice(1))); },
        querySelectorAll(tag) { return nodes(this).filter(n => n.tag === tag); }
    };
}
const document = { createTextNode:s=>s, createElementNS:(_,tag)=>E(tag) };
const baseclass = {extend:v=>v}, tr = {error:r=>r.message, state:x=>x}, calls = [];
let edit = true, accepted = false, message;
const device = {identity:'ap1',connected:true,apply_status:'confirmed',
    apply_slots:{radio1_wlan2:{ssid:'<Lab>',state:'confirmed'}},
    radio_status:[{radio_id:1,band:'2.4 GHz',desired:{channel:1,enabled:true},observed:{channel:1},
        allowed:{channel:[1,6,11],enabled:[true,false]},can_repair:true,
        ssids:[{ssid:'<Lab>',slot:'radio1_wlan2',reported:true,reported_clients:0}]}]};
const remote = JSON.parse(JSON.stringify(device)), diff = {channel:[1,6]};
const rpc = {declare:spec=>async (identity,opts)=>{
    if (spec.method==='aps') return {devices:[remote]};
    assert.equal(identity,'ap1');
    assert.equal(spec.method,'radio');
    calls.push(opts);
    if (opts.action==='preview') return {ok:true,diff,phase:'preview',ssids:['<Lab>']};
    if (opts.action==='apply') remote.radio_transaction={token:'one',number:1,phase:'confirming',diff,remaining:105};
    if (opts.action==='confirm') remote.radio_transaction={number:1,phase:'confirmed'};
    if (opts.action==='repair') remote.radio_transaction={number:1,phase:'repaired'};
    return {ok:true};
}};
const cards = new Function('rpc','baseclass','tr','E','document','_',read('tpac_ui.js'))(
    rpc,baseclass,tr,E,document,k=>k);
const radio = new Function('baseclass','rpc','tr','cards','L','_','document','E','confirm',read('tpac_radio.js'))(
    baseclass,rpc,tr,cards,{hasViewPermission:()=>edit},k=>k,document,E,s=>{message=s;return accepted;});

(async () => {
    assert.equal(radio.format('power',17),'17 dBm');
    assert.equal(radio.format('beacon',110),'110 TU');
    assert.equal(radio.format('reject',-85),'-85 dBm');
    assert.equal(radio.format('kick',-90),'-90 dBm');
    assert.equal(radio.format('kick',0),'Disabled');
    assert.equal(radio.format('mode',9),'802.11a/n/ac');
    assert.equal(radio.format('enabled',false),'Disabled');
    assert.equal(radio.format('channel',null),'Not reported');
    const panel = radio.panel(device);
    device.radio_status[0].reported_clients = 1;
    panel.refresh();
    assert.match(text(panel),/AP client count 1 · Listed clients 0/);
    device.stations = [{radio:1}];
    panel.refresh();
    assert.doesNotMatch(text(panel),/AP client count/);
    assert.match(text(panel),/Clients 1/);
    const select = label => find(panel,'select','2.4 GHz '+label);
    const button = label => find(panel,'button',label);
    const channel = select('Channel');
    assert.equal(channel.selectedIndex,0);
    channel.selectedIndex=1;
    channel.change();
    panel.refresh();
    assert.equal(select('Channel'),channel);
    assert.equal(channel.selectedIndex,1);
    assert.equal(select('Radio state').disabled,true);
    await button('Preview changes').click();
    assert.match(message,/1 → 6/);
    assert.match(message,/<Lab>/);
    assert.equal(calls.length,1);
    assert.deepEqual(calls[0],{action:'preview',number:1,patch:{channel:6}});
    accepted=true;
    await button('Preview changes').click();
    assert.deepEqual(calls.at(-1),{action:'apply',number:1,patch:{channel:6},diff,ssids:['<Lab>']});
    assert.equal(channel.disabled,true);
    assert.match(text(panel),/Automatic rollback in \d+ s/);
    await button('Keep settings').click();
    assert.deepEqual(calls.at(-1),{action:'confirm',token:'one'});
    assert.equal(channel.disabled,false);
    await button('Rebuild SSIDs on this radio').click();
    assert.deepEqual(calls.at(-1),{action:'repair',number:1,ssids:['<Lab>']});
    assert.match(text(panel),/SSIDs rebuilt/);
    device.radio_status[0].observed.channel=11;
    device.radio_status[0].ssids[0].reported=false;
    panel.refresh();
    assert.match(text(panel),/SSID missing from AP report/);
    assert.match(text(cards.networks(device)),/Current channel 11/);
    assert.match(text(cards.networks(device)),/SSID missing from AP report/);
    device.radio_status[0].condition='disabled';
    device.apply_slots={};
    assert.match(text(cards.networks(device)),/Disabled/);
    device.radio_status[0].condition=null;
    assert.match(text(cards.networks(device)),/<Lab>/);
    device.radio_status[0].band=null;
    assert.doesNotMatch(text(cards.networks(device)),/2\.4 GHz/);
    device.radio_status[0].band='2.4 GHz';
    device.radio_status[0].condition='missing_ssid';
    device.radio_status[0].rescan_in=44;
    device.radio_status[0].can_repair=false;
    device.radio_transaction={number:1,token:'two',phase:'rolling_back',remaining:70};
    panel.refresh();
    const help = panel.querySelectorAll('details').find(d => text(d).includes('Missing a wireless network?'));
    assert.ok(!help.open && help.hidden);
    device.radio_transaction=null;
    device.radio_status[0].can_repair=true;
    device.apply_status='timed_out';
    panel.refresh();
    assert.ok(help.open && !help.hidden);
    assert.match(text(panel),/scan again in 44 s/);
    device.radio_status[0].rescan_in=0;
    panel.refresh();
    assert.doesNotMatch(text(panel),/scan again in/);
    assert.equal(button('Rebuild SSIDs on this radio').disabled,false);
    assert.equal(select('Channel').disabled,true);
    device.apply_status='confirmed';
    device.radio_status[0].can_apply=false;
    panel.refresh();
    assert.doesNotMatch(text(panel),/Waiting for current AP radio reports/);
    assert.ok(nodes(panel).some(n => n.hidden && n.textContent==='2.4 GHz · SSID missing from AP report'));
    assert.ok(help.open && !help.hidden);
    device.radio_status[0].condition='waiting';
    panel.refresh();
    assert.ok(nodes(panel).some(n => !n.hidden && n.textContent==='Waiting for current AP radio reports'));
    device.radio_status[0].condition=null;
    device.radio_status[0].can_apply=true;
    Object.assign(device.radio_status[0].desired,{mode:6,width:40});
    Object.assign(device.radio_status[0].allowed,{mode:[6,5],width:[20,40]});
    panel.refresh();
    const lowMode = select('Wireless mode'), lowWidth = select('Channel width');
    lowMode.selectedIndex=1;
    lowMode.change();
    assert.match(text(panel),/802\.11b\/g choose 20 MHz/);
    assert.equal(button('Preview changes').disabled,true);
    lowWidth.selectedIndex=0;
    lowWidth.change();
    assert.equal(button('Preview changes').disabled,false);
    await button('Discard changes').click();
    assert.equal(lowWidth.selectedIndex,1);
    assert.equal(lowMode.selectedIndex,0);
    const other = {radio_id:2,band:'5 GHz',desired:{enabled:true,mode:9,width:80},
        allowed:{mode:[9,7],width:[20,40,80],enabled:[true,false]},ssids:[]};
    device.radio_status.push(other);
    panel.refresh();
    const high = panel.querySelectorAll('select').find(s => s['aria-label']==='5 GHz Wireless mode');
    high.selectedIndex=1;
    high.change();
    assert.match(text(panel),/below 80 MHz/);
    const highApply = panel.querySelectorAll('button').filter(n => text(n)==='Preview changes')[1];
    assert.equal(highApply.disabled,true);
    const width = find(panel,'select','5 GHz Channel width');
    width.selectedIndex=1;
    width.change();
    assert.equal(highApply.disabled,false);
    other.desired.enabled=false;
    const enabled = select('Radio state');
    enabled.selectedIndex=1;
    enabled.change();
    assert.match(text(panel),/at least one radio/);
    assert.equal(button('Preview changes').disabled,true);
    edit=false;
    assert.equal(find(radio.panel(device),'select','2.4 GHz Channel'),undefined);
    assert.match(text(radio.panel({})),/No radio data/);
    console.log('Radio edits, permissions, preview, confirmation, SSID repair and live readback OK');
})().catch(e=>{console.error(e);process.exitCode=1;});
