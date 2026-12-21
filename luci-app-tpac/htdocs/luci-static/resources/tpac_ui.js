'use strict';
'require baseclass';
'require rpc';
'require tpac_i18n as tr';

// Keep the dashboard self-contained. All data, including SSIDs, is passed as
// text children, never as HTML. Only these fixed paths are drawn as icons.
var paths = {
	edit: 'M4 16l12-12a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L8 20l-5 1zM14 6l4 4',
	ap: 'M12 13a1 1 0 1 1 0-2 1 1 0 0 1 0 2 M8 8a5.7 5.7 0 0 0 0 8m8 0a5.7 5.7 0 0 0 0-8M5 5a10 10 0 0 0 0 14m14 0a10 10 0 0 0 0-14',
	wifi: 'M2 8q10-8 20 0 M5.5 12q6.5-5.4 13 0 M9 16q3-2.5 6 0 M12 20v-.3',
	clients: 'M4 4h12a1 1 0 0 1 1 1v3M11 16H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1M7 20h4m-2-4v4M15 10h5a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1m2.5 8h.1',
	scan: 'M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4m0 6v4q0 2-2 2h-4m-6 0H5q-2 0-2-2v-4M8 12h8m-4-4v8',
	pulse: 'M2 12h5l3-8 4 16 3-8h5',
	refresh: 'M20 5v5h-5M4 19v-5h5M20 10a8 8 0 0 0-14-4M4 14a8 8 0 0 0 14 4',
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

function device(dev, actions, details) {
	var id = dev.identity || dev.base_mac || '—';
	var slots = dev.apply_slots || {};
	// The delivery log retains successful deletions. They are no longer active WLANs.
	var bands = Object.keys(slots).filter(function (name) {
		return slots[name].op !== 'delete' || slots[name].state !== 'succeeded';
	}).sort().map(function (name) {
		var slot = slots[name], match = /^radio([12])_wlan(\d+)$/.exec(name);
		var five = match && match[1] === '2';
		var band = match ? (five ? '5 GHz' : '2.4 GHz') : name;
		var info = dev.radio_admin_only && match ? _('Configured channel %s').format(five ? 36 : 1) : '';
		var vlan = dev.assigned_vlans && dev.assigned_vlans[name];
		var showState = !/^(confirmed|succeeded|unchanged)$/.test(slot.state);
		return box('band ' + (five ? 'tp-blue' : 'tp-green'), [
			box('row tp-between', [box('row tp-band-label', [icon('wifi'), band]), box('muted', [info])]),
			box('ssid', [slot.ssid || '—']),
			vlan || showState || slot.message ? box('row', [
				vlan ? vlanBadge(vlan) : '', showState ? badge(tr.state(slot.state, 'apply'), tone(slot.state)) : '',
				slot.message ? tr.message(slot.message) : '']) : ''
		]);
	});
	return box('card tp-device', [
		box('row tp-between', [
			box('row', [productImage(dev), box('stack', [
				box('name', [[dev.wtp_name, dev.model].filter(Boolean).join(' · ') || _('Access point')]), box('meta', [E('span', {}, [dev.source_ip || '—']), E('span', {}, [id])])
			])]),
			badge(dev.connected ? _('Online') : _('Offline'), dev.connected ? 'good' : 'bad')
		]),
		details ? box('facts', [
			fact(_('Firmware'), dev.firmware || '—'), fact(_('Hardware'), dev.hardware || '—'),
			fact(_('Clients'), dev.connected && dev.stations ? String(dev.stations.length) : '—'),
			fact(_('Indicator light'), tr.state(dev.led))
		]) : '',
		bands.length ? box('bands', bands) : box('muted', [_('No status reported')]),
		box('row tp-between tp-foot', [
			box('row', [box('muted', [_('Wireless delivery')]), badge(tr.state(dev.apply_status, 'apply'), tone(dev.apply_status))]),
			box('row', actions)
		])
	].concat(details || []));
}

function fact(label, value) {
	return box('fact', [box('muted', [label]), box('value', [value])]);
}

function events(list, limit) {
	if (!list.length) return box('empty', [icon('pulse'), _('No events')]);
	return box('events', list.slice(-limit).reverse().map(function (ev) {
		var data = ev.data || {}, leave = /disassoc|disconnect|leave/.test(ev.event);
		var who = [data.ssid, ev.identity].filter(Boolean);
		if (limit > 5 && data.ap && data.ap !== ev.identity) who.push('AP ' + data.ap);
		return box('event', [
			box('tile ' + (leave ? 'tp-neutral' : /fail|reject|timeout/.test(ev.event) ? 'tp-bad' : 'tp-green'), [icon(leave ? 'left' : 'pulse')]),
			box('stack', [box('event-name', [tr.eventTitle(ev) || tr.event(ev.event)]), who.length ? box('muted', [who.join(' · ')]) : '']),
			box('number', ['#' + ev.id])
		]);
	}));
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
	var local = (devices || []).map(function (v) { return v.device + ' (VID ' + v.vid + ')'; });
	return E('details', { 'class': 'tp-vlan-help' }, [
		E('summary', {}, [_('VLAN help')]),
		box('muted', [_('Use 1–4094 for tagged traffic. Blank or 0 removes the tag.')]),
		box('muted', [_('Allow tagged frames on the AP uplink and every switch. Configure a matching interface and DHCP on OpenWrt or another gateway.')]),
		box('row', [E('span', {}, [_('OpenWrt VLAN devices')]),
			badge(local.length ? local.join(' · ') : _('None detected'), local.length ? 'blue' : 'neutral')])
	]);
}

return baseclass.extend({
	productImage: productImage, vlanBadge: vlanBadge, vlanField: vlanField, readVlan: readVlan, vlanHelp: vlanHelp,
	root: function (name, children) {
		if (!document.getElementById('tpac-style'))
			document.head.appendChild(E('link', { 'id': 'tpac-style', 'rel': 'stylesheet', 'href': L.resource('tpac_ui.css') + '?v=24' }));
		return E('div', { 'class': 'tpac', 'id': 'view-tpac-' + name }, children || []);
	},
	box: box, icon: icon, heading: heading, badge: badge, section: section,
	device: device, link: link, events: events, fact: fact
});
