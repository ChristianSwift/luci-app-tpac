'use strict';
const assert = require('node:assert/strict');
const read = file => require('node:fs').readFileSync(__dirname +
    '/../luci-app-tpac/htdocs/luci-static/resources/' + file + '.js','utf8');
function E(tag, attrs={}, children=[]) {
    const node = {tag,...attrs,children:Array.isArray(children)?children:[children],
        getAttribute(k){return this[k];}, setAttribute(k,v){ this[k]=v; }, appendChild(v){ this.children.push(v); },
        querySelectorAll(tag){return walk(this).filter(n=>n.tag===tag);},
        replaceChildren(...items){ this.children=items; }, classList:{toggle(){}},
        addEventListener(event,fn){ this[event]=fn; }, focus(){ document.activeElement=this; }};
    if (tag==='input') {
        let value=String(attrs.value ?? '');
        Object.defineProperty(node,'value',{get(){return value;},set(v){value=String(v);}});
    }
    return node;
}
const document = {createElementNS:(_,tag)=>E(tag)};
const rpc = {declare:()=>()=>assert.fail('Unexpected write')};
const cards = Function('baseclass','rpc','document','E','_',read('tpac_ui'))(
    {extend:x=>x},rpc,document,E,x=>x);
const panel = Function('document','rpc','E','_','ui','cards','tr',
    read('view/tpac/aps').split('return view.extend(')[0]+'return portPanel;')(
    document,rpc,E,x=>x,{createHandlerFn:(_,fn)=>fn},cards,{state:x=>x});
const dev = {connected:true,apply_status:'confirmed',port_vlan_supported:true,port_vlans:[208,0,0,0]};
const root = panel({},dev,[]);
const walk = n=>typeof n==='string'?[]:[n,...n.children.flatMap(walk)];
const all=walk(root), fields=all.filter(n=>n.tag==='input');
const button=label=>all.find(n=>n.tag==='button' && n.children.includes(label));
const title=all.find(n=>n.children.includes('LAN port VLANs'));
const tip=all.find(n=>n.role==='tooltip');
assert.equal(root.children[0].children[0].children[0],title);
assert.equal(root.children[0].children[0].children[1].children[0].class,'tp-info');
assert.ok(tip.hidden && tip.textContent.includes('None detected'));
assert.equal(all.some(n=>n.tag==='details'),false);
const save=button('Apply port VLANs'), discard=button('Discard changes'), clear=button('Clear fields');
assert.ok(save.hidden && discard.hidden && !clear.hidden);
const type=v=>{fields[0].value=v;fields[0].input();};
type('4095');
assert.ok(save.disabled && !save.hidden && !all.find(n=>n.role==='alert').hidden);
type('4094');
assert.ok(!save.disabled);
dev.port_vlans=[208,108,0,0];
root.refresh([{device:'eth1.208',vid:208}]);
assert.match(tip.textContent,/eth1\.208/);
assert.equal(fields[0].value,'4094');
assert.equal(fields[1].value,'108');
discard.click();
assert.ok(save.hidden && discard.hidden);
assert.equal(fields[0].value,'208');
clear.click();
assert.ok(clear.hidden && !save.hidden && !discard.hidden);
dev.connected=false;
root.refresh();
assert.ok(fields.every(f=>f.disabled));
dev.connected=true;
root.refresh();
assert.ok(fields.every(f=>!f.disabled && f.value===''));
discard.click();
assert.deepEqual(fields.map(f=>f.value),['208','108','','']);
console.log('VLAN inline hint, live changes, validation, clear and discard OK');

// The merged maintenance tab keeps firmware input intact across AP polls.
const calls=[];
const maintenance = Function('document','rpc','E','_','ui','cards','tr','confirm',
    read('view/tpac/aps').split('return view.extend(')[0]+'return maintenancePanel;')(
    document,{declare:spec=>(...args)=>{ calls.push([spec.method,...args]);return Promise.resolve({ok:true}); }},
    E,x=>x,{createHandlerFn:(_,fn)=>fn,addNotification(){}},cards,{firmware:()=>''},()=>false);
const ap={identity:'ap1',connected:true,led:'off',firmware:'1.0',hardware:'2.0',radio_admin_only:true};
const tools=maintenance({},ap,()=>assert.fail('unexpected removal'));
ap.led_policy={settings:{sync:false,timer:false,locked:false,start:'08:00',stop:'22:00',start_day:-1,stop_day:-1},reported:{},button_supported:false};
tools.refresh();
const items=walk(tools);
assert.equal(items.filter(n=>n.role==='switch').length,4);
const lines=items.filter(n=>n.class==='tp-switch-line');
assert.equal(lines.length,4);
for (const line of lines) assert.equal(line.children.filter(n=>n.role==='switch').length,1);
assert.ok(items.some(n=>n.textContent==='Remote lock not advertised'));
assert.ok(items.find(n=>n.role==='switch' && n['aria-label']==='Lock FIT/FAT button').disabled);
assert.ok(read('view/tpac/aps').includes("section(_('Wireless management'),'wifi',[rf])"));
const led=items.find(n=>n.role==='switch'), pkg=items.find(n=>n.placeholder==='firmware zip name');
const install=items.find(n=>n.tag==='button' && n.children.includes('Upgrade'));
assert.ok(install.disabled && !led.hidden);
assert.equal(led['aria-checked'],'false');
led.click();
assert.deepEqual(calls,[['led','ap1',true]]);
ap.led_policy.led_target=true;
tools.refresh();
assert.equal(led['aria-checked'],'true');
assert.equal(led['aria-busy'],'true');
assert.equal(led.disabled,false);
ap.led_policy.led_target=null;
ap.led='on';
pkg.value='example.zip'; pkg.input();
tools.refresh();
assert.equal(led['aria-checked'],'true');
assert.equal(pkg.value,'example.zip');
assert.equal(install.disabled,false);
install.click();
assert.equal(calls.length,1);
ap.connected=false; ap.led=null;
tools.refresh();
assert.ok(!led.hidden && led.disabled && install.disabled);
ap.connected=true;
tools.refresh();
assert.ok(!led.hidden && led.disabled && led['aria-busy']==='true');
assert.ok(!items.some(n=>n.tag==='button' && ['LED on','LED off'].includes(n.children[0])));
ap.led='off';
tools.refresh();
assert.ok(!led.disabled && led['aria-checked']==='false');
assert.ok(items.find(n=>n.class==='tp-row tp-region').hidden);
console.log('Maintenance: indicator, firmware draft, upgrade cancellation and offline state OK');

const policyPanel = Function('document','rpc','E','_','ui','cards','tr',
    read('view/tpac/aps').split('return view.extend(')[0]+'return wirelessPolicy;')(
    document,rpc,E,x=>x,{createHandlerFn:(_,fn)=>fn},cards,{});
const unit = {connected:true,led_policy:{settings:{sync:false,locked:false,timer:false,
    start:'08:00',stop:'22:00',start_day:-1,stop_day:-1},reported:{}}};
const policyRoot = policyPanel({},unit);
const [sync,timer,lock] = walk(policyRoot).filter(n=>n.role==='switch');
assert.equal(lock.disabled,true);
assert.equal(policyRoot.children[1].hidden,true);
timer.getAttribute = k=>timer[k];
timer.click();
unit.led_policy.reported.locked = false;
policyRoot.refresh();
assert.equal(policyRoot.children[1].hidden,false);
assert.equal(lock.disabled,false);
assert.equal(sync['aria-checked'],'false');
policyRoot.children[2].children[1].click();
assert.equal(policyRoot.children[1].hidden,true);
console.log('Wireless controls: schedule, button support, polling and cancel OK');
delete unit.led_policy.reported.locked;
unit.led_policy.button_supported = true;
policyRoot.refresh();
assert.equal(lock.disabled,false);
unit.led_policy.button_supported = false;
policyRoot.refresh();
assert.equal(lock.disabled,true);
