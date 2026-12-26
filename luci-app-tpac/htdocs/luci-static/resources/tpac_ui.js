'use strict';
'require baseclass';
'require rpc';
'require tpac_i18n as tr';

// Keep the dashboard self-contained. All data, including SSIDs, is passed as
// text children, never as HTML. Only these fixed paths are drawn as icons.
var paths = {
	ethernet: 'M3 4h18v12h-4v4H7v-4H3zM7 8v3m3-3v3m4-3v3m3-3v3',
	edit: 'M4 16l12-12a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L8 20l-5 1zM14 6l4 4',
	ap: 'M12 13a1 1 0 1 1 0-2 1 1 0 0 1 0 2 M8 8a5.7 5.7 0 0 0 0 8m8 0a5.7 5.7 0 0 0 0-8M5 5a10 10 0 0 0 0 14m14 0a10 10 0 0 0 0-14',
	wifi: 'M2 8q10-8 20 0 M5.5 12q6.5-5.4 13 0 M9 16q3-2.5 6 0 M12 20v-.3',
	clients: 'M4 4h12a1 1 0 0 1 1 1v3M11 16H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1M7 20h4m-2-4v4M15 10h5a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1m2.5 8h.1',
	scan: 'M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4m0 6v4q0 2-2 2h-4m-6 0H5q-2 0-2-2v-4M8 12h8m-4-4v8',
	pulse: 'M2 12h5l3-8 4 16 3-8h5',
	reset: 'M3 4v6h6M3 10a9 9 0 1 1 2 8',
	refresh: 'M20 5v5h-5M4 19v-5h5M20 10a8 8 0 0 0-14-4M4 14a8 8 0 0 0 14 4',
	info: 'M12 2.75a9.25 9.25 0 1 0 0 18.5a9.25 9.25 0 1 0 0-18.5M12 11v5.25M12 7.8v.25',
	down: 'M6.5 9.25 12 14.75l5.5-5.5',
	close: 'M6 6l12 12M6 18 18 6',
	alert: 'M12 2.75a9.25 9.25 0 1 0 0 18.5a9.25 9.25 0 1 0 0-18.5M12 7.4v5.3M12 16v.25',
	bookmark: 'M6 4.5Q6 3 7.5 3h9Q18 3 18 4.5V21l-6-4-6 4Z',
	arrow: 'M5 12h14m-6-6 6 6-6 6',
	check: 'M5 12l5 5L20 7',
	left: 'M5 12h14m-8-6-6 6 6 6',
	server: 'M4 4h16v6H4zM4 14h16v6H4zM8 7h.25M8 17h.25',
	settings: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0m6 10a2 2 0 1 0 4 0 2 2 0 1 0-4 0'
};

function icon(name) {
	var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
	svg.setAttribute('viewBox', '0 0 24 24');
	svg.setAttribute('aria-hidden', 'true');
	svg.setAttribute('class', 'tp-icon');
	var path = document.createElementNS(svg.namespaceURI, 'path');
	path.setAttribute('d', paths[name] || paths.pulse);
	svg.appendChild(path);
	return svg;
}

function box(cls, children) {
	return E('div', { 'class': 'tp-' + cls }, children);
}

// A single, non-interactive hint. Keep it in the current theme and in the
// dialog's focus tree. The top layer also avoids clipping in scrollable cards.
var closeTip, tipId = 0;
function hint(label, message, glyph) {
	var id = 'tp-hint-' + (++tipId), tip, delay, observer, anchor, open = false, touch = false;
	var trigger = E('button', { type:'button', 'class':glyph === 'alert' ? 'tp-mac-help' : 'tp-info', 'aria-label':label,
		'aria-describedby':id, 'aria-expanded':'false',
		pointerenter:function (e) { if (e.pointerType === 'mouse') show(); },
		pointerleave:function (e) { if (e.pointerType === 'mouse') later(); },
		pointerdown:function (e) { touch = e.pointerType === 'touch' || e.pointerType === 'pen'; },
		focus:function () { if (!touch) show(); }, blur:hide,
		click:function (e) {
			e.preventDefault();
			e.stopPropagation();
			if (touch && open) hide(); else show();
			touch = false;
		}
	}, [icon(glyph || 'info')]);
	tip = E('span', {id:id, role:'tooltip', 'class':'tp-hint', popover:'manual',
		pointerenter:function () { clearTimeout(delay); }, pointerleave:later,
		click:function (e) { e.stopPropagation(); }});
	tip.hidden = true;
	var group = E('span', {'class':'tp-hint-anchor'}, [trigger,tip]);
	function position() {
		if (!open || !trigger.isConnected || !trigger.getClientRects().length) return hide();
		var r = trigger.getBoundingClientRect(), t = tip.getBoundingClientRect(), margin = 10;
		var width = document.documentElement.clientWidth, height = window.innerHeight;
		if (r.bottom <= 0 || r.right <= 0 || r.top >= height || r.left >= width) return hide();
		anchor = r;
		var container = trigger.closest('.tp-rf-card,.tp-client-drawer,.tp-card');
		var edge = container ? container.getBoundingClientRect() : null;
		var left = margin, right = width - margin;
		if (edge && edge.width >= t.width + 2*margin && edge.left >= 0 && edge.right <= width) {
			left = edge.left + margin; right = edge.right - margin;
		}
		var top = r.top > t.height + 12 ? r.top - t.height - 7 : r.bottom + 7;
		tip.style.left = Math.max(left,Math.min(right - t.width,r.left + (r.width - t.width)/2)) + 'px';
		tip.style.top = Math.max(margin,Math.min(height - t.height - margin,top)) + 'px';
	}
	function onScroll() {
		// The focus or pointer event may arrive just before the browser's
		// automatic scroll event, with the anchor already in its final place.
		var r = trigger.getBoundingClientRect();
		if (r.top === anchor.top && r.left === anchor.left) return;
		if (document.activeElement === trigger) position();
		else hide();
	}
	function outside(e) { if (!group.contains(e.target)) hide(); }
	function dismiss(e) {
		if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); hide(); }
	}
	function later() { clearTimeout(delay); delay = setTimeout(hide,160); }
	function hide() {
		clearTimeout(delay);
		if (!open) return;
		open = false;
		if (observer) observer.disconnect();
		if (tip.hidePopover && tip.matches(':popover-open')) tip.hidePopover();
		tip.hidden = true;
		trigger.setAttribute('aria-expanded','false');
		document.removeEventListener('pointerdown',outside,true);
		document.removeEventListener('keydown',dismiss,true);
		document.removeEventListener('scroll',onScroll,true);
		window.removeEventListener('resize',hide);
		if (closeTip === hide) closeTip = null;
	}
	function show() {
		clearTimeout(delay);
		if (open || !trigger.isConnected) return;
		if (closeTip) closeTip();
		closeTip = hide;
		open = true;
		tip.hidden = false;
		if (tip.showPopover) tip.showPopover();
		trigger.setAttribute('aria-expanded','true');
		position();
		if (!open) return;
		// Polls may remove the hovered row or hide the containing panel.
		observer = new MutationObserver(function () {
			if (!trigger.isConnected || !trigger.getClientRects().length) hide();
		});
		observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','open']});
		document.addEventListener('pointerdown',outside,true);
		document.addEventListener('keydown',dismiss,true);
		document.addEventListener('scroll',onScroll,true);
		window.addEventListener('resize',hide);
	}
	group.setMessage = function (value) {
		if (tip.textContent === value) return;
		tip.textContent = value;
		if (open) position();
	};
	group.setMessage(message);
	return group;
}

function badge(text, tone) {
	return E('span', { 'class': 'tp-badge tp-' + (tone || 'neutral') }, [text]);
}

function tone(state) {
	if (/^(confirmed|succeeded|online|on)$/.test(state)) return 'good';
	if (/^(failed|timed_out|timeout|offline)$/.test(state)) return 'bad';
	if (/^(pending|configuring|queued|reconnecting)$/.test(state)) return 'warn';
	return 'neutral';
}

function link(page, label) {
	return E('a', { 'href': L.url('admin', 'services', 'tpac', page), 'class': 'tp-link' }, [label, icon('arrow')]);
}

function heading(label, extra) {
	return box('row tp-between', [box('heading', [label]), extra || '']);
}

function section(title, children, end) {
	return box('card', [heading(title, end)].concat(children));
}

var getPhoto = rpc.declare({object: 'tpac', method: 'product_photo', params: ['model'], expect: {}});
var photos = new Map();

function productImage(dev) {
	var model = String(dev.model || '').trim().toUpperCase().replace(/\s+V\d+(?:\.\d+)*$/, '');

	var panel = /GI|HI|PANEL|IW$/.test(model);
	var shape = /OUTDOOR|[DT]P[0-9]|[DT]C[0-9]/.test(model) ? 'outdoor' : panel ? 'panel' : 'ceiling';
	var local = L.resource('tpac/' + (model === 'TL-AP1308GI-POE' ? 'ap1308gi' : shape) + '.svg');
	var img = E('img', { 'class': 'tp-photo', alt: '', title: model, loading: 'lazy',
		src: local });
	if (model) {
		var pending = photos.get(model);
		if (!pending || pending.expires < Date.now()) {
			pending = { expires: Date.now() + 300000, load: getPhoto(model).catch(function () { return {}; }) };
			photos.set(model, pending);
		}
		pending.load.then(function (data) {
			if (data && data.png) img.src = 'data:image/png;base64,' + data.png;
		});
	}
	return box('unit', [img]);
}

function networks(dev) {
	var groups = new Map(), slots = Object.assign({},dev.apply_slots || {}), reports = new Map();
	(dev.radio_status || []).forEach(function (rf) {
		(rf.ssids || []).forEach(function (w) {
			// A radio disabled during JOIN has no apply slot. Keep showing
			// its applied SSIDs after a later successful enable as well.
			if (!slots[w.slot]) slots[w.slot] = {ssid:w.ssid};
			reports.set(w.slot,w);
		});
	});
	Object.keys(slots).sort().forEach(function (name) {
		var slot = slots[name];
		if (slot.op === 'delete' && slot.state === 'succeeded') return;
		var match = /^radio([12])_wlan(\d+)$/.exec(name);
		var radio = match ? Number(match[1]) : null, key = radio || name;
		if (!groups.has(key)) groups.set(key, []);
		var vlan = reports.has(name) ? reports.get(name).vlan : dev.assigned_vlans && dev.assigned_vlans[name];
		var count = (dev.stations || []).filter(function (s) { return s.slot === name; }).length;
		var reported = reports.has(name) ? reports.get(name).reported_clients : null;
		var countTitle = reported != null && reported !== count ?
			_('AP client count %s · Listed clients %s').format(reported,count) : _('Clients');
		var missing = reports.has(name) && reports.get(name).reported === false;
		var state = slot.state && !/^(confirmed|succeeded|unchanged)$/.test(slot.state);
		groups.get(key).push(box('wlan', [
			box('row tp-between tp-network-row', [
				box('ssid', [slot.ssid || '—']),
				box('row tp-wlan-extra', [
					missing ? badge(_('SSID missing from AP report'),'bad') : '',
					vlan ? vlanBadge(vlan) : '',
					dev.connected ? E('span', {'class':'tp-joined', title:countTitle}, [icon('clients'), String(count)]) : ''
				])
			]),
			state || slot.message ? box('row', [state ? badge(tr.state(slot.state,'apply'),tone(slot.state)) : '',
				slot.message ? tr.message(slot.message) : '']) : ''
		]));
	});
	if (!groups.size) return box('muted', [_('No status reported')]);
	return box('radios',Array.from(groups,function (entry) {
		var radio = entry[0], high = radio === 2, known = high || radio === 1;
		var band = known ? (high ? '5 GHz' : '2.4 GHz') : radio;
		var rf = (dev.radio_status || []).find(function (r) { return r.radio_id === radio; });
		if (rf) band = rf.band || _('Radio') + ' ' + radio;
		var channel = '';
		if (rf && rf.condition === 'disabled') channel = _('Disabled');
		else if (rf && rf.observed && rf.observed.channel) channel = _('Current channel %s').format(rf.observed.channel);
		else if (rf && rf.desired && rf.desired.channel === 0) channel = _('Automatic (AP)');
		else if (rf && rf.desired && rf.desired.channel) channel = _('Configured channel %s').format(rf.desired.channel);
		return box('radio ' + (high ? 'tp-blue' : 'tp-green'), [
			box('row tp-between tp-radio-head', [box('row tp-band-label', [icon('wifi'),band]),box('muted',[channel])])
		].concat(entry[1]));
	}));
}

function device(dev, actions) {
	var id = dev.identity || dev.base_mac || '—';
	return box('card tp-device', [
		box('row tp-between', [
			box('row', [productImage(dev), box('stack', [
				box('name', [dev.alias || dev.wtp_name || dev.model || _('Access point')]),
				box('meta', [[dev.alias || dev.wtp_name ? dev.model : '',dev.source_ip,id].filter(Boolean).join(' · ')])
			])]),
			badge(dev.connected ? _('Online') : _('Offline'), dev.connected ? 'good' : 'bad')
		]),
		networks(dev),
		box('row tp-between tp-foot', [
			box('row', [box('muted', [_('Wireless delivery')]), badge(tr.state(dev.apply_status, 'apply'), tone(dev.apply_status))]),
			box('row', actions)
		])
	]);
}

function fact(label, value) {
	return box('fact', [box('muted', [label]), box('value', [value])]);
}

function localTime(ev) {
	if (typeof ev.timestamp !== 'number') return ev.time || '';
	var t = new Date(ev.timestamp * 1000);
	if (isNaN(t.getTime())) return ev.time || '';
	function two(n) { return ('0' + n).slice(-2); }
	return t.getFullYear() + '-' + two(t.getMonth()+1) + '-' + two(t.getDate()) + ' ' +
		two(t.getHours()) + ':' + two(t.getMinutes()) + ':' + two(t.getSeconds());
}

function eventInfo(ev) {
	var d = ev.data || {}, code = ev.event || '';
	var client = /^(client_|sta_)/.test(code);
	var config = /^(profiles_|config_|country_|wlan_|port_|radio_|fleet_)/.test(code);
	var issue = /failed|reject|timeout/.test(code) || /^(paused|recovery_failed|interrupted|rejected|unconfirmed)$/.test(d.state);
	var leave = code === 'sta_disassoc' || (code === 'client_disconnect' && d.state === 'left') ||
		code === 'dtls_alert' || code === 'forgotten';
	var ap = ev.client_ap_alias || d.ap;
	var from = ev.previous_ap_alias || d.previous_ap;
	var who = client ? [ev.client_name || ev.identity, d.ssid, d.ip, from && ap ? from + ' → ' + ap : ap]
		: [ev.ap_alias || ev.identity, d.model, d.ssid];
	if (client && (d.radio === 1 || d.radio === 2)) who.push(d.radio === 1 ? '2.4 GHz' : '5 GHz');
	if (code === 'radio_local_channel')
		who.push(d.radio === 1 ? '2.4 GHz' : '5 GHz',d.previous+' → '+d.channel);
	if (d.slot) {
		var radio = /^radio([12])_wlan(\d+)$/.exec(d.slot);
		if (radio) who.push((radio[1] === '1' ? '2.4 GHz' : '5 GHz') + ' / WLAN ' + radio[2]);
	}
	if (d.operation === 'delete') who.push(_('Remove WLAN'));
	var result = d.result_code != null ? d.result_code : d.code;
	if (issue && result != null) who.push(_('Result code %s').format(result));
	var title = tr.eventTitle(ev), time = localTime(ev);
	var details = who.filter(Boolean).join(' · ');
	return {
		title: title, details: details, time: time, original: ev.time, id: ev.id, issue: issue,
		category: client ? 'client' : config ? 'config' : 'ap',
		tone: issue ? 'bad' : leave ? 'neutral' : client ? 'blue' : 'green',
		icon: issue ? 'pulse' : leave ? 'left' : client ? 'clients' : config ? 'wifi' : 'ap',
		search: [title, details, code, time, ev.time, ev.identity, d.ap, d.previous_ap].join(' ').toLowerCase()
	};
}

function eventRows(items, compact) {
	if (!items.length) return box('empty', [icon('pulse'), _('No events')]);
	return box('events', items.map(function (item) {
		if (item.active && item.card) return item.card();
		var when = item.time ? E('time', { 'class':'tp-number', title:item.original && item.original !== item.time ?
			item.time + ' · ' + _('Controller time') + ' ' + item.original : item.time,
			datetime:item.time.replace(' ', 'T') }, [compact ? item.time.slice(5,16) : item.time]) :
			box('number', [item.id == null ? '' : '#' + item.id]);
		var content = [
			box('tile tp-' + item.tone, [icon(item.icon)]),
			box('stack', [box('event-name', [item.title]), item.details ? box('muted', [item.details]) : '']),
			when
		];
		return item.open ? E('button',{type:'button','class':'tp-event tp-task-event',click:item.open},content) :
			box('event',content);
	}));
}

function events(list, limit) {
	return eventRows(list.slice(-limit).reverse().map(eventInfo), true);
}

function vlanBadge(id) {
	return id ? badge('VLAN ' + id, 'blue') : badge(_('Untagged'), 'neutral');
}

function vlanField(value) {
	return E('input', { 'type': 'text', 'inputmode': 'numeric', 'maxlength': 4,
		'placeholder': _('Untagged'), 'value': value || '' });
}

function readVlan(input) {
	var value = input.value.trim();
	if (value && (!/^[0-9]{1,4}$/.test(value) || Number(value) > 4094))
		throw new Error(_('vlan must be an integer between 0 and 4094'));
	return Number(value);
}

function vlanHelp(devices) {
	var info = hint(_('VLAN help'), '');
	info.updateDevices = function (rows) {
		var local = (rows || []).map(function (v) { return v.device + ' (VID ' + v.vid + ')'; });
		info.setMessage([
			_('Use 1–4094 for tagged traffic. Blank or 0 removes the tag.'),
			_('Allow tagged frames on the AP uplink and every switch. Configure a matching interface and DHCP on OpenWrt or another gateway.'),
			_('OpenWrt VLAN devices') + ' · ' + (local.length ? local.join(' · ') : _('None detected'))
		].join('\n\n'));
	};
	info.updateDevices(devices);
	return info;
}

return baseclass.extend({
	productImage: productImage, vlanBadge: vlanBadge, vlanField: vlanField, readVlan: readVlan, vlanHelp: vlanHelp,
	root: function (name, children) {
		if (!document.getElementById('tpac-style'))
			document.head.appendChild(E('link', { 'id': 'tpac-style', 'rel': 'stylesheet', 'href': L.resource('tpac_ui.css') + '?v=040a13' }));
		return E('div', { 'class': 'tpac', 'id': 'view-tpac-' + name }, children || []);
	},
	box: box, icon: icon, hint: hint, heading: heading, badge: badge, section: section,
	device: device, networks: networks, tone: tone, link: link, events: events, eventInfo: eventInfo, eventRows: eventRows, fact: fact
});
