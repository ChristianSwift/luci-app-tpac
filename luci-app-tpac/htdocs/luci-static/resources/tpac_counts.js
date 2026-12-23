'use strict';
'require baseclass';

function band(station) {
	var m = /^radio([12])_wlan[0-9]+$/.exec(station.slot || '');
	var id = Number(m ? m[1] : station.radio);
	return id === 1 ? 0 : id === 2 ? 1 : 2;
}

function quality(rssi) {
	if (!Number.isFinite(rssi) || rssi >= 0 || rssi <= -127) return 4;
	return rssi >= -55 ? 0 : rssi >= -67 ? 1 : rssi >= -75 ? 2 : 3;
}

function count(clients) {
	var bands = [0, 0, 0], signal = [0, 0, 0, 0, 0];
	clients.forEach(function (c) { bands[c.band]++; signal[c.quality]++; });
	return {total:clients.length, bands:bands, signal:signal};
}

function collect(devices, detailed) {
	var seen = new Map(), list = [], pending = 0;
	devices.forEach(function (d) {
		if (d.status !== 'adopted') { pending++; return; }
		var id = String(d.identity || d.base_mac || '').toLowerCase();
		var ap = {
			id:id, alias:d.alias || '', model:d.model || '', ip:d.source_ip || '', online:!!d.connected,
			problem:[d.apply_status,d.port_vlan_status].some(function (s) { return s === 'failed' || s === 'timed_out'; }),
			syncing:d.apply_status === 'pending' || d.port_vlan_status === 'pending',
			clients:[], radios:[false,false]
		};
		(d.assigned_slots || []).forEach(function (slot) {
			var i = band({slot:slot});
			if (i < 2) ap.radios[i] = true;
		});
		if (detailed) {
			ap.networks = [[],[]];
			ap.delivery = d.apply_status || '';
			var slots = d.apply_slots || {};
			Object.keys(slots).sort().forEach(function (name) {
				var i = band({slot:name}), slot = slots[name];
				if (i === 2 || !slot.ssid || slot.op === 'delete') return;
				ap.networks[i].push({ssid:slot.ssid, vlan:(d.assigned_vlans || {})[name] || 0});
			});
		}
		list.push(ap);
		if (!ap.online) return;
		// A legacy AP may retain old WLAN counts for several minutes after
		// a private address changes. Never add them to the online totals.
		if (d.unlisted_clients) ap.unlisted = [1,2].map(function (n) {
			var extra = d.unlisted_clients[n];
			return Number.isInteger(extra) && extra > 0 && extra <= 4096 ? extra : 0;
		});
		(d.stations || []).forEach(function (station) {
			var mac = String(station.mac || '').trim().toLowerCase();
			if (!mac) return;
			var sample = {ap:ap, band:band(station), quality:quality(station.rssi)};
			var prev = seen.get(mac);
			if (!prev || (prev.band === 2 && sample.band !== 2)) seen.set(mac, sample);
			else if (prev.ap === ap && prev.quality === 4) prev.quality = sample.quality;
		});
	});
	seen.forEach(function (s) { s.ap.clients.push({band:s.band, quality:s.quality}); });
	list.forEach(function (ap) { ap.counts = count(ap.clients); delete ap.clients; });
	return {aps:list, pending:pending, all:count(Array.from(seen.values()))};
}

return baseclass.extend({collect:collect, band:band, quality:quality});
