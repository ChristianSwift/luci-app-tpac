'use strict';
'require baseclass';
'require ui';
'require tpac_fleet as f';
'require tpac_ui as cards';

var box = cards.box, btn = f.button;
function session(d, events) {
	var probe = d.measurement?.source === 'wireless_probe';
	var timeline = {joined:_('Client connected'),left:_('Client disconnected'),roam:_('Roamed'),
		reconnected:_('Reconnected'),band_change:_('Client changed band'),network_change:_('Client changed wireless network'),
		unknown:_('Unknown transition')};
	function value(v,unit) { return v == null ? '—' : v+' '+unit; }
	var rows = [cards.fact(_('Association started'),f.when(d.associated_at)),cards.fact(_('Last activity'),f.when(d.last_activity)),
		cards.fact('BSSID',d.bssid || '—'),cards.fact(_('AP receive signal'),d.signal_at ? (value(d.rssi,'dBm')+' · '+
			(d.signal_fresh ? _('%s s ago').format(d.signal_age) : _('Expired'))) : '—'),
		cards.fact(_('Uplink / downlink rate'),value(d.rx_rate_mbps,'Mbps')+' / '+value(d.tx_rate_mbps,'Mbps')),
		cards.fact(probe ? _('Uploaded / downloaded since observation began') : _('AP received / sent'),
			value(d.rx_bytes,'B')+' / '+value(d.tx_bytes,'B'))];
	var output = [box('op-grid',rows)];
	if (d.ap_sample) {
		var sample = d.ap_sample;
		output.push(f.more(_('AP station report')+' · '+f.when(sample.at),[box('op-grid',[
			cards.fact(_('Negotiated rate'),value(sample.negotiated_mbps,'Mbps')),
			cards.fact(_('Uplink / downlink throughput'),value(sample.uplink_kbps,'Kbit/s')+' / '+value(sample.downlink_kbps,'Kbit/s')),
			cards.fact(_('Uploaded / downloaded during interval'),
				value(sample.uploaded_kbytes,'KB')+' / '+value(sample.downloaded_kbytes,'KB'))
		])]));
	}
	if (d.measurement) {
		var delta = d.measurement.delta;
		output.push(box('meta',f.parts([probe ? _('Wireless probe') : _('External station monitor'),f.when(d.measurement.at)])));
		if (delta) output.push(box('op-grid',[cards.fact(_('Sampling interval'),delta.seconds+' s'),
			cards.fact(probe ? _('Uploaded / downloaded during interval') : _('AP received / sent during interval'),
				delta.rx_bytes+' B / '+delta.tx_bytes+' B')]));
	}
	[false,true].forEach(function (expired) {
		var entries = expired ? d.ipv6_stale : d.ipv6;
		if (entries?.length) output.push(cards.fact(expired ? _('Stale IPv6 neighbors') : 'IPv6 · NDP',box('stack',entries.map(function (e) {
			return box('number',[e.address+(e.link_local ? ' · '+_('Link-local') : '')]);
		}))));
	});
	if (d.mobility?.transitions) output.push(box('row',[cards.badge(_('Last 10 minutes'),'neutral'),
		_('Transitions')+' · '+d.mobility.transitions,_('Round trips')+' · '+d.mobility.returns,
		d.mobility.cooldown ? _('Cooldown')+' · '+value(d.mobility.cooldown,'s') : '']));
	if (events?.length) output.push(cards.heading(_('Connection transitions')),box('column',events.slice(-20).reverse().map(function (ev) {
		var move = ['roam','band_change','reconnected','network_change'].includes(ev.event);
		var measured = ev.interruption_ms == null ? _('Not measured') : ev.interruption_ms === 0 ?
			_('No loss observed') : value(ev.interruption_ms,'ms');
		var band = ev.radio ? f.band(ev.radio) : '';
		if (ev.previous_radio && ev.previous_radio !== ev.radio && band) band = f.band(ev.previous_radio)+' → '+band;
		return box('stack',[box('row tp-between',[timeline[ev.event] || _('Unknown'),box('number',[f.when(ev.timestamp)])]),
			box('muted',[[ev.previous_ap && ev.ap !== ev.previous_ap ? (ev.previous_alias || ev.previous_ap)+' → '+(ev.ap_alias || ev.ap) : ev.ap_alias || ev.ap,
				ev.ssid,band].filter(Boolean).join(' · ')]),
			move && ev.previous_bssid && ev.bssid ? box('meta',['BSSID · '+ev.previous_bssid+' → '+ev.bssid]) : '',
			move ? box('row',[ev.interval != null ? box('muted',[_('Event interval')+' · '+value(ev.interval,'s')]) : '',
				box('muted',[_('Measured interruption')+' · '+measured]),
				ev.probe_interval_ms ? box('muted',[_('Sample interval')+' · '+value(ev.probe_interval_ms,'ms')]) : '']) : '']);
	})));
	if (d.online && !d.disconnect_supported) output.push(box('muted',[_('Forced disconnect is not verified for this AP.')]));
	else if (d.online && !d.disconnect_available && !d.disconnect)
		output.push(box('muted',[_('Disconnect requires a recent AP report and an idle control channel.')]));
	return output;
}
function exportDialog(rows,state) {
	var format = f.select([['csv','CSV'],['json','JSON']]);
	var mask = f.check(_('Mask device and network identifiers'),true);
	var from = E('input',{type:'datetime-local'}), to = E('input',{type:'datetime-local'});
	function choices(k, label) {
		var options = new Map();
		rows.forEach(function (r) {
			if (r[k]) options.set(r[k],k === 'ap' ? r.ap_alias || r.ap_model || r.ap : r[k]);
		});
		var initial = state.filters[k] || '';
		if (k === 'ap') initial = Array.from(options.keys()).find(function (v) { return options.get(v) === initial; }) || '';
		return f.select([['',label]].concat(Array.from(options.entries())),initial);
	}
	var ap = choices('ap',_('All APs')), ssid = choices('ssid',_('All SSIDs')), client = choices('mac',_('All clients'));
	function download() {
		var params = {format:format.value,masked:mask.input.checked,ap:ap.value,ssid:ssid.value,mac:client.value};
		if (from.value) params.from = Math.floor(new Date(from.value).getTime()/1000);
		if (to.value) params.to = Math.floor(new Date(to.value).getTime()/1000)+59;
		if (!params.masked && !window.confirm(_('Include original MAC addresses, IPs and SSIDs in this export?'))) return;
		return f.inspect('export',params).then(function (res) {
			var csv = res.format === 'csv';
			var blob = new Blob([csv ? '\ufeff'+res.content : JSON.stringify(res.rows,null,2)],
				{type:csv ? 'text/csv;charset=utf-8' : 'application/json'});
			var url = URL.createObjectURL(blob), a = E('a',{download:'tpac-clients.'+res.format,href:url});
			document.body.appendChild(a); a.click(); a.remove();
			setTimeout(function () { URL.revokeObjectURL(url); },1000);
			ui.hideModal();
		});
	}
	ui.showModal(_('Export clients and events'),[box('op-modal tpac',[box('op-grid',[
		f.field(_('Format'),format),f.field(_('AP'),ap),f.field(_('SSID'),ssid),f.field(_('Client'),client),
		f.field(_('Start'),from),f.field(_('End'),to)]),mask,box('muted',[_('Includes current associations and matching events from the last 500 records.')]),
		box('row tp-modal-actions',[btn(_('Cancel'),ui.hideModal,'',true),btn(_('Download'),download,'cbi-button-action',true)])])]);
}

function features(result) {
	var featureNames = {disconnect:_('Force disconnect'),accounting:_('RADIUS accounting'),gbk:_('GBK SSID'),
		extra_slots:_('Additional slots'),igmp:_('IGMP snooping'),mac_acl:_('MAC admission'),'802.11k':'802.11k','802.11v':'802.11v',
		'802.11r':'802.11r',steering:_('Band steering'),balancing:_('Load balancing'),autonomous:_('Unattended changes'),
		keepalive:_('Keepalive settings'),offline_mode:_('Offline management')};
	return result.devices.map(function (d) {
		var available = [], blocked = [];
		Object.keys(d.features).forEach(function (k) {
			if (d.mobility && ['802.11k','802.11v','802.11r'].includes(k) && !d.features[k].writable) return;
			var enabled = d.features[k].writable;
			(enabled ? available : blocked).push(cards.badge(featureNames[k] || k, enabled ? 'good' : 'neutral'));
		});
		var rows = [box('row',Object.entries(d.slots).map(function (pair) {
			var slot = pair[1], text = f.band(pair[0])+' · '+_('%s of %s slots used').format(slot.used,slot.limit);
			if (slot.limit && slot.reserved?.length) text += ' · '+_('Reserved slots')+' '+slot.reserved.join(', ');
			return cards.badge(text,'blue');
		}))];
		var m = d.mobility;
		if (m) {
			var local = m.local_kv === 'firmware';
			function report(v) {
				return v == null ? _('Unknown') : v ? _('Advertised by AP') : _('Not advertised by AP');
			}
			[
				[_('Local 802.11k/v'),local ? _('In firmware · runtime unverified') : _('Unknown')],
				[_('Central roaming control'),report(m.roaming)],
				[_('Coordinated neighbor measurement'),report(m.measurement)],
				[_('Automatic (AP)'),report(m.local_channel)],
				[_('Controller channel scan'),report(m.scan)],
				['802.11r',d.features['802.11r']?.writable ? _('Yes') : _('Unknown')]
			].forEach(function (pair) {
				rows.push(box('row tp-between',[pair[0],box('muted',[pair[1]])]));
			});
			if (local) rows.push(box('muted',[_('The AP maintains its neighbor list. Local roaming thresholds cannot be set independently by the controller.')]));
		}
		if (available.length) rows.push(box('row',available));
		if (blocked.length) rows.push(box('muted',[_('Not verified for this AP and firmware')]),box('row',blocked));
		return f.more((d.alias || d.model || _('Access point'))+' · '+d.identity,rows,result.devices.length === 1);
	});
}
async function readRows(input, optional) {
	var file = input.files[0];
	if (!file && optional) return [];
	if (!file || file.size > 60000) throw Error(_('Choose a JSON file under 60 KB'));
	try {
		var rows = JSON.parse(await file.text());
		if (Array.isArray(rows)) return rows;
	} catch (_) { /* Same message for malformed and non-array input. */ }
	throw Error(_('Expected a JSON array'));
}
function calibration() {
	var file = E('input',{type:'file',accept:'.json,application/json'}), output = box('column');
	function calculate() {
		return readRows(file).then(function (rows) { return f.inspect('calibrate',{rows:rows}); }).then(function (res) {
			var cardsList = res.receivers.map(function (r) {
				return box('op-entry',[box('row tp-between',[E('strong',{},[r.device]),f.band(r.band)]),
					box('op-facts',[cards.fact(_('Correction'),r.correction+' dB'),
						cards.fact(_('Median error'),r.median == null ? '—' : r.median+' dB'),
						cards.fact(_('P90 error'),r.p90 == null ? '—' : r.p90+' dB')]),
					box('muted',[[_('Calibration points: %s').format(r.count),
						r.validation ? _('Validation points: %s').format(r.validation) : _('No independent validation')].join(' · ')])]);
			});
			output.replaceChildren.apply(output,cardsList.length ? cardsList : [box('muted',[_('No paired readings')])]);
		});
	}
	return f.more(_('Receiver calibration'),[
		box('muted',[_('Pair readings at the same point, band and BSSID within 30 seconds. Reserve separate validation points.')]),
		f.field(_('Readings (JSON)'),file),box('row',[btn(_('Calculate correction'),calculate,'',true)]),output]);
}
function accounting(ssid, encoding) {
	var address = E('input',{type:'text',placeholder:'192.0.2.1',maxlength:45}), result = box('column');
	function number(min,max,value) { return E('input',{type:'number',min:min,max:max,value:value,step:1}); }
	var port = number(1,65535,1813), interval = number(60,86400,600), timeout = number(1,30,3), retry = number(0,5,2);
	function test() {
		return f.inspect('admission',{ssid:ssid.value,encoding:encoding.value,
			accounting:{address:address.value.trim(),port:Number(port.value),interval:Number(interval.value),
				timeout:Number(timeout.value),retries:Number(retry.value)}}).then(function (res) {
			var types = {start:_('Start accounting'),interim:_('Interim update'),stop:_('Stop accounting')};
			result.replaceChildren(box('op-grid',res.accounting.sequence.map(function (s) {
				return cards.fact(types[s.type],'+'+s.at+' s');
			})),box('muted',[_('Send times if no response')+' · '+res.accounting.attempts.join(' / ')+' s']));
		});
	}
	return f.more(_('RADIUS accounting'),[box('muted',[_('Local simulation. No requests are sent to the server.')]),
		box('op-grid',[f.field(_('Server address'),address), f.field(_('Port'),port),f.field(_('Update interval (s)'),interval),
			f.field(_('Timeout (s)'),timeout),f.field(_('Retries'),retry)]),
		box('row',[btn(_('Simulate accounting'),test,'',true)]),result]);
}
function inspect(data) {
	return f.inspect('capabilities').then(function (report) {
		var ssid = E('input',{type:'text',maxlength:32,placeholder:'SSID'});
		ssid.value = data.find(function (c) { return c.ssid; })?.ssid || '';
		var encoding = f.select([['utf-8','UTF-8'],['gbk','GBK']]);
		var policy = f.select([['off',_('Disabled')],['allow',_('Allow list')],['deny',_('Deny list')]]);
		var addresses = E('textarea',{rows:3,placeholder:_('One MAC per line')});
		var acl = box('column'), load = box('column');
		var steering = f.check(_('Band steering'),true), balancing = f.check(_('Load balancing'),true);
		var probes = E('input',{type:'file',accept:'.json,application/json'});
		var names = new Map(report.devices.map(function (d) { return [d.identity,d.alias || d.model || d.identity]; }));
		function test() {
			var args = {ssid:ssid.value,encoding:encoding.value,mode:policy.value};
			if (policy.value !== 'off') args[policy.value] = addresses.value.split(/[,\s]+/).filter(Boolean);
			return f.inspect('admission',args).then(function (res) {
				acl.replaceChildren(box('row',[cards.badge(_('%s bytes').format(res.bytes),'blue'),
					_('%s affected clients').format(res.affected.length)]),box('meta',[res.affected.join(' · ')]),
					box('muted',[res.private.length ? _('Includes locally administered MAC addresses') : '']));
			});
		}
		function simulate() {
			return readRows(probes,true).then(function (payload) {
				return f.inspect('mobility',{steering:steering.input.checked,balancing:balancing.input.checked,probes:payload});
			}).then(function (res) {
				var rows = res.distribution.map(function (d) { return box('row tp-between',f.parts([names.get(d.ap) || d.ap,f.band(d.radio),String(d.clients)])); });
				if (!rows.length) rows.push(box('muted',[_('No connected clients')]));
				res.rows.forEach(function (row) {
					(row.neighbors || []).forEach(function (peer) {
						rows.push(box('stack',[row.mac+' · '+_('Reported neighbor'),
							box('meta',[peer.bssid+' · '+_('Channel')+' '+peer.channel+' · RCPI '+peer.rcpi])]));
					});
					row.candidates.forEach(function (target) {
						var balance = target.ap !== row.ap && target.source_clients != null ?
							box('muted',[_('Clients')+' '+target.source_clients+' → '+target.target_clients+' · '+
								(target.relieves_load ? _('Would reduce imbalance') : _('No load benefit'))]) : '';
						rows.push(box('stack',[row.mac+' → '+(names.get(target.ap) || target.ap)+' · '+f.band(target.radio),
							target.reasons.length ? '' : balance,box('muted',[target.reasons.length ? target.reasons.map(f.reason).join(' · ') : _('Candidate score: %s').format(target.score)])]));
					});
				});
				load.replaceChildren.apply(load,rows);
			});
		}
		ui.showModal(_('Access diagnostics'),[box('op-modal tpac',[
			box('muted',[_('Simulation only. No client will be disconnected or steered.')]),
			f.more(_('SSID and admission'),[box('op-grid',[f.field('SSID',ssid),f.field(_('Encoding'),encoding),f.field(_('MAC admission'),policy)]),
				addresses,box('row',[btn(_('Check'),test,'',true)]),acl],true),
			accounting(ssid,encoding),
			f.more(_('Mobility and load'),[f.field(_('Optional client probes (JSON)'),probes),
				box('row',[steering,balancing,btn(_('Simulate'),simulate,'',true)]),load]),
			calibration(),
			cards.heading(_('AP capabilities')),box('column',features(report)),box('row tp-modal-actions',[btn(_('Close'),ui.hideModal,'',true)])])]);
	});
}
return baseclass.extend({session:session,exportDialog:exportDialog,inspect:inspect});
