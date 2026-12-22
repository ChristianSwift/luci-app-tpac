'use strict';
// Exercise the shared LuCI tooltip with and without the browser popover API.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const source = fs.readFileSync(__dirname + '/../luci-app-tpac/htdocs/luci-static/resources/tpac_ui.js','utf8');
const handlers = new Map(), observers = new Set(), timers = new Set();
const events = {
    addEventListener(type,fn) { assert(!handlers.has(type)); handlers.set(type,fn); },
    removeEventListener(type,fn) { assert.equal(handlers.get(type),fn); handlers.delete(type); }
};
const window = {...events,innerHeight:500};
const document = {...events,body:{},documentElement:{clientWidth:320},createElementNS:(_,tag)=>E(tag)};
const MutationObserver = class {
    constructor(fn) { this.fn=fn; }
    observe(item) { assert.equal(item,document.body); observers.add(this); }
    disconnect() { observers.delete(this); }
};
const rect = (left,top,width,height)=>({left,top,width,height,bottom:top+height,right:left+width});
let usePopover = true;
function E(tag,attrs={},children=[]) {
    const el = {tag, ...attrs, children, style:{},isConnected:true,
        appendChild(node) { children.push(node); },
        contains(node) { return node===el || children.includes(node); },
        setAttribute(name,value) { this[name]=value; },
        closest() { return null; },
        getClientRects() { return this.hidden ? [] : [this.bounds]; },
        getBoundingClientRect() { return this.bounds; }};
    if (el.role==='tooltip' && usePopover) Object.assign(el,{
        showPopover(){ assert(!this.hidden); this.open=true; },
        hidePopover(){ this.open=false; },
        matches(selector){ assert.equal(selector,':popover-open'); return this.open; }
    });
    return el;
}
const {hint} = Function('baseclass','rpc','document','window','MutationObserver','E','_','setTimeout','clearTimeout',source)(
    {extend:x=>x},{declare:()=>null},document,window,MutationObserver,E,x=>x,
    fn=>{timers.add(fn);return fn;},id=>timers.delete(id));
const event = () => ({preventDefault(){ this.prevented=true; },stopPropagation(){ this.stopped=true; }});
const clean = () => assert.deepEqual([observers.size,handlers.size,timers.size],[0,0,0]);
for (usePopover of [true,false]) {
    const a=hint('Help','<Example>'),b=hint('MAC','Private address','alert');
    const [button,tip]=a.children, [mac,notice]=b.children;
    button.bounds=rect(288,7,24,24); mac.bounds=rect(1,470,24,24);
    tip.bounds=notice.bounds=rect(0,0,262,74);
    assert.notEqual(tip.id,notice.id);
    assert.equal(button['aria-describedby'],tip.id);
    assert.equal(tip.textContent,'<Example>');
    assert.equal(tip.hidden,true);
    assert.equal(mac.class,'tp-mac-help');
    const mouse={pointerType:'mouse'};
    button.pointerenter(mouse);
    assert.equal(button['aria-expanded'],'true');
    assert.equal(tip.hidden,false);
    assert.equal(!!tip.open,usePopover);
    assert.equal(tip.style.left,'48px');
    assert.equal(tip.style.top,'38px');
    button.pointerleave(mouse);
    assert.equal(timers.size,1);
    tip.pointerenter();
    assert.equal(timers.size,0);
    a.setMessage('New report');
    assert.equal(tip.textContent,'New report');
    handlers.get('scroll')(); // queued after the browser scrolled the control into view
    assert.equal(tip.hidden,false);
    mac.focus();
    assert(tip.hidden);
    assert.equal(notice.style.left,'10px');
    assert.equal(notice.style.top,'389px');
    const esc={key:'Escape',...event()};
    handlers.get('keydown')(esc);
    assert(esc.stopped && esc.prevented && notice.hidden);
    clean();
    const touch={pointerType:'touch'};
    mac.pointerenter(touch); mac.pointerdown(touch); mac.focus();
    assert(notice.hidden);
    const tap=event();
    mac.click(tap);
    assert(tap.stopped && tap.prevented && !notice.hidden);
    handlers.get('pointerdown')({target:mac});
    mac.pointerdown(touch); mac.click(event());
    assert(notice.hidden);
    clean();
    button.focus();
    handlers.get('pointerdown')({target:document.body});
    clean();
    button.focus(); handlers.get('resize')(); clean();
    button.focus(); button.blur(); clean();
    button.focus(); button.hidden=true;
    for(const observer of observers) observer.fn();
    clean();
    mac.focus(); mac.isConnected=false;
    for(const observer of observers) observer.fn();
    clean();
    assert(notice.hidden);
}
console.log('Hover, keyboard, touch, positioning and cleanup during live refresh OK');
