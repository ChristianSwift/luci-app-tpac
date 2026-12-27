'use strict';
'require view';
'require rpc';
'require poll';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require tpac_radio as radios';

var callForget = rpc.declare({ object: 'tpac', method: 'forget', params: ['identity'], expect: {} });
var callAlias = rpc.declare({ object: 'tpac', method: 'ap_alias', params: ['identity', 'alias'], expect: {} });
var callPorts = rpc.declare({ object: 'tpac', method: 'port_vlans', params: ['identity', 'vlans'], expect: {} });
var callAps = rpc.declare({ object: 'tpac', method: 'aps', expect: { } });
var callReboot = rpc.declare({ object: 'tpac', method: 'reboot', params: ['identity'], expect: { } });
var callFactory = rpc.declare({ object: 'tpac', method: 'factory_reset', params: ['identity'], expect: { } });
var callCountry = rpc.declare({ object: 'tpac', method: 'set_country', params: ['identity', 'country'], expect: { } });
var callLed = rpc.declare({ object: 'tpac', method: 'led', params: ['identity', 'on'], expect: { } });
var callCheck = rpc.declare({ object: 'tpac', method: 'check_ap_update', params: ['identity'], expect: { } });
var callUpgrade = rpc.declare({ object: 'tpac', method: 'upgrade_ap', params: ['identity', 'package', 'identifier'], expect: { } });

function idOf(dev) {
	return (dev.identity || dev.base_mac || '').toLowerCase();
}

function ensureOk(res, fallback) {
	if (res && res.ok === false)
		throw new Error(tr.error(res, fallback));
	return res;
}

function notifyError(err) {
	ui.addNotification(null, E('p', {}, document.createTextNode(err.message || String(err))), 5000);
}

function apHeader(viewSelf, dev) {
	var box = cards.box, id = idOf(dev);
	var title = box('ap-title'), meta = box('meta');
	function update() {
		title.textContent = dev.alias || dev.wtp_name || dev.model || _('Access point');
		meta.textContent = [(dev.alias || dev.wtp_name) && dev.model,dev.source_ip,id].filter(Boolean).join('  ·  ');
	}
	update();
	var edit = E('button', {type:'button','class':'tp-rename',title:_('Edit AP alias'),
		'aria-label':_('Edit AP alias'),click:function () {
			var field = E('input', {type:'text','class':'cbi-input-text',autocomplete:'off',
				placeholder:dev.model || id,'aria-label':_('AP alias'),value:dev.alias || ''});
			var error = E('div',{'class':'tp-problem',role:'alert'});
			var save = E('button',{type:'button','class':'btn cbi-button cbi-button-save',
				click:ui.createHandlerFn(viewSelf,function () {
					var value = field.value.trim();
					if (Array.from(value).length > 32) {
						error.textContent = _('AP alias must be at most 32 characters');
						field.focus();
						return;
					}
					return callAlias(id,value).then(function (res) {
						ensureOk(res,_('Could not save AP alias'));
						if (typeof res.alias !== 'string') throw new Error(_('Could not save AP alias'));
						dev.alias = res.alias;
						update();
						if (field.isConnected) { ui.hideModal(); edit.focus(); }
					}).catch(function (e) { error.textContent = e.message; });
				})},[_('Save')]);
			field.addEventListener('keydown',function (ev) {
				if (ev.key === 'Enter' && !ev.isComposing) { ev.preventDefault(); save.click(); }
			});
			ui.showModal(_('AP alias'),[box('stack',[
				E('p',{},[[dev.model,dev.source_ip,id].filter(Boolean).join(' · ')]),
				box('inline tpac tp-alias-entry',[field,cards.hint(_('AP alias'),_('Up to 32 characters. Leave blank to restore the default name.'))]),error
			]), E('div',{'class':'right'},[
				E('button',{type:'button','class':'btn',click:ui.hideModal},[_('Cancel')]),' ',save
			])]);
			field.focus();
			field.select();
		}},[cards.icon('edit')]);
	edit.disabled = L.hasViewPermission() !== true;
	var header = box('ap-header',[
		cards.productImage(dev),
		box('stack tp-ap-info',[box('row tp-ap-heading',[title,edit]),meta]),
		box('row tp-ap-summary')
	]);
	header.refresh = function () {
		update();
		var delivery = dev.apply_status === 'confirmed' ?
			box('row tp-ap-ack',[cards.icon('check'),_('Wireless configuration confirmed')]) :
			box('row tp-delivery',[box('muted',[_('Wireless delivery')]),
				cards.badge(tr.state(dev.apply_status,'apply'),cards.tone(dev.apply_status))]);
		delivery.hidden = !dev.connected && dev.apply_status === 'confirmed';
		var listed = (dev.stations || []).length;
		var extra = Object.values(dev.unlisted_clients || {}).reduce(function (a,b) { return a+b; },0);
		var total = E('strong',{},[dev.connected ? String(listed) : '—']);
		if (extra) total.title = _('AP client count %s · Listed clients %s').format(listed+extra,listed);
		header.querySelector('.tp-ap-summary').replaceChildren(
			box('row tp-ap-clients',[cards.icon('clients'),_('Clients'),total]),
			extra ? cards.badge(_('%s unverified').format(extra),'warn') : '',
			delivery,
			cards.badge(dev.connected ? _('Online') : _('Offline'),dev.connected ? 'good' : 'bad')
		);
	};
	header.refresh();
	return header;
}

function productSpec(spec) {
	var box = cards.box;
	var names = {clients:_('Maximum associations'),ssids:_('SSIDs'),mbps:_('Rated speed'),
		width_mhz:_('Channel widths'),capacity:_('Maximum wireless load'),recommended:_('Recommended wireless load'),
		load:_('Wireless load')};
	var features = {reject:_('Weak signal rejection'),kick:_('Weak signal disconnection'),
		steering:_('Band steering'),limit:_('Client limit'),vlan:'VLAN',tuning:_('Automatic radio tuning'),roaming:_('Roaming')};
	var fields = [];
	Object.keys(names).forEach(function(key) {
		if (!spec[key]) return;
		var unit = key === 'mbps' ? ' Mbps' : key === 'width_mhz' ? ' MHz' : '';
		var values = Object.keys(spec[key]).sort().map(function(band) {
			var n = spec[key][band], parts = band.split('-');
			var label = band === 'total' ? _('Total') : parts[0] + ' GHz' + (parts[1] ? ' #' + parts[1] : '');
			return box('row tp-between',[box('muted',[label]),E('strong',{},[(Array.isArray(n) ? n.join('/') : n) + unit])]);
		});
		fields.push(cards.fact(names[key],box('stack',values)));
	});
	if (spec.step_dbm) fields.push(cards.fact(_('Power adjustment step'),spec.step_dbm + ' dBm'));
	var standards = [spec.wifi ? 'Wi-Fi ' + spec.wifi : '',spec.standards ? '802.11' + spec.standards.join('/') : ''].filter(Boolean);
	if (standards.length) fields.push(cards.fact(_('Wireless standards'),standards.join(' · ')));
	return box('stack tp-spec',[
		box('row tp-between',[box('inline',[E('strong',{},[_('Manufacturer specifications') + (spec.scope ? ' · ' + spec.scope : '')]),
			cards.hint(_('Model profile'),_('Model specifications only. FAT applies to standalone mode. Check hardware and firmware versions.'))]),
			E('a',{href:'https://www.tp-link.com.cn/product_' + Number(spec.id) + '.html?v=specification',target:'_blank',
				rel:'noopener noreferrer'},['TP-LINK #' + spec.id + ' ↗'])]),
		box('cap-facts',fields),
		spec.features ? box('muted',[spec.features.map(function(key) { return features[key]; }).join(' · ')]) : ''
	]);
}

function capabilityPanel(cap) {
	var box = cards.box, join = cap.join || {};
	var status = {verified:_('Verified on hardware'),declared:_('Reported by AP'),experimental:_('Experimental'),
		unsupported:_('Unsupported'),unknown:_('Unknown')};
	var keys = {ssid_slots:_('SSID slots per radio'),ports:_('LAN ports'),wireless_vlan:_('Wireless VLAN'),
		wired_vlan:_('Wired VLAN'),roaming:_('Roaming'),band_steering:_('Band steering')};
	var origin = {controller:_('Controller limit'),profile:_('Model profile'),test:_('Hardware test')};
	var why = {unknown_profile:_('No matching model profile'),firmware_changed:_('Firmware changed. Verification required.'),
		conflict:_('AP report conflicts with the profile')};
	var rows = Object.keys(cap.features).filter(function (key) { return key !== 'ssid_slots' && cap.features[key].state !== 'verified'; }).map(function (key) {
		var feat = cap.features[key];
		return box('row tp-between',[box('inline',[E('strong',{},[keys[key] || key]),
			feat.value ? box('number',[String(feat.value)]) : '',cards.hint(keys[key] || key,origin[feat.source] || feat.source)]),
			cards.badge(status[feat.state],feat.state === 'verified' ? 'good' : feat.state === 'experimental' ? 'warn' : 'neutral')]);
	});
	var radios = cap.radios.map(function (radio) {
		return box('row tp-between',[box('stack',[
			E('strong',{},[_('Radio') + ' ' + radio.id + ' · ' + radio.band]),
			box('muted',[_('Controller defaults') + ' · ' + _('Channel') + ' ' + radio.channel +
				' · ' + radio.width + ' MHz · ' + radio.mode])]),cards.badge(status[radio.state],'warn')]);
	});
	return box('column',[
		box('row tp-between',[box('inline',[E('strong',{},[cap.matched ? _('Exact firmware match') : why[cap.reason]]),
			cards.hint(_('Model profile'),[_('Read-only profile. Radio defaults are not live measurements.'),
				cap.verified_on ? [_('Last verified'),cap.verified_on,cap.conditions].filter(Boolean).join(' · ') : ''].filter(Boolean).join(' '))]),
			box('number',[cap.version])]),
		cap.matched && cap.features.wired_vlan && cap.features.wired_vlan.state === 'verified' ?
			box('cap-note tp-warn',[_('LAN ports may briefly return to the default network while the AP reconnects.')]) : '',
		Object.keys(join).length ? box('cap-facts',[
			cards.fact(_('Reported by AP') + ' · JOIN', (join.radios_in_use || '—') + ' / ' + (join.max_radios || '—') + ' ' + _('Radios')),
			cards.fact(_('Reported channels'),(join.channels || []).join(', ') || '—')
		]) : '',
		cap.resolved ? box('stack tp-spec',[
			E('strong',{},[_('Reported capabilities')]),
			box('cap-facts',Object.keys(cap.resolved).sort().map(function (band) {
				var spec = cap.resolved[band], src = cap.sources[band];
				var names = {ssids:'SSID',clients:_('Maximum associations'),power_dbm:_('Transmit power'),
					channels:_('Channel'),support_11ac:'802.11ac',dft_tx_power:_('Default power'),
					width_mhz:_('Channel widths'),mbps:_('Rated speed')};
				var units = {power_dbm:' dBm',dft_tx_power:' dBm',width_mhz:' MHz',mbps:' Mbps'};
				return cards.fact(band + ' GHz',box('stack',Object.keys(names).filter(function (k) {
					return spec[k] != null;
				}).map(function (k) {
					var value = spec[k], source = src[k];
					if (Array.isArray(value)) value = value.join(k === 'power_dbm' ? '–' : ', ');
					if (typeof value === 'boolean') value = value ? _('Enabled') : _('Disabled');
					if (source === 'apdb') source = 'APDB · ' + (cap.hardware_match === 'model' ? _('Same model') + ' ' : '') + cap.hardware_versions.join('/');
					if (source === 'join') source = _('Reported by AP');
					return box('row tp-between',[box('muted',[names[k],cards.hint(names[k],source)]),
						E('strong',{},[String(value) + (units[k] || '')])]);
				})));
			})),
			cap.ap_details && cap.ap_details.ext_wire_phy ? box('muted',[_('External Ethernet PHYs') + ' · ' + cap.ap_details.ext_wire_phy + ' · APDB']) : ''
		]) : '',
		box('column',(cap.specifications || []).map(function (item) {
			if (!cap.resolved) return productSpec(item);
			var other = Object.assign({},item);
			['ssids','clients','mbps','width_mhz'].forEach(function (key) {
				if (!item[key]) return;
				other[key] = Object.assign({},item[key]);
				Object.keys(other[key]).forEach(function (band) {
					if (cap.resolved[band] && cap.resolved[band][key] != null) delete other[key][band];
				});
				if (!Object.keys(other[key]).length) delete other[key];
			});
			return productSpec(other);
		})),
		box('cap-features',radios.concat(rows))
	]);
}

var callPolicy = rpc.declare({ object:'tpac', method:'led_policy', params:['identity','options'], expect:{} });
function wirelessPolicy(viewSelf, dev) {
	var box = cards.box, fields = {}, draft = {}, busy = false;
	var lockNote = box('muted'), linkNote = box('muted');
	var days = [_('Daily'),_('Monday'),_('Tuesday'),_('Wednesday'),_('Thursday'),_('Friday'),_('Saturday'),_('Sunday')];
	function change(key, value) {
		draft[key] = value;
		refresh();
	}
	function toggle(key, label, tip) {
		var button = fields[key] = E('button',{type:'button',role:'switch','class':'tp-power','aria-label':label,
			click:function () { change(key,button.getAttribute('aria-checked') !== 'true'); }
		},[E('span',{'class':'tp-track'})]);
		return box('switch-line',[box('inline',[label,cards.hint(label,tip),key === "locked" ? lockNote : key === "sync" ? linkNote : ""]),button]);
	}
	function timeRow(key,label) {
		var day = key+'_day';
		fields[day] = E('select',{'class':'cbi-input-select','aria-label':label+' · '+_('Day'),
			change:function () { change(day,Number(this.value)); }
		},days.map(function (name,i) { return E('option',{value:String(i-1)},[name]); }));
		fields[key] = E('input',{type:'time',required:true,'aria-label':label,
			change:function () { change(key,this.value); }});
		return box('row',[label,fields[day],fields[key]]);
	}
	var controls = box('switch-list',[
		toggle('sync',_('Sync LED and Wi-Fi'),_('Switching the LED also switches Wi-Fi on supported APs.')),
		toggle('timer',_('LED schedule'),_('Uses router time. Manual changes last until the next scheduled switch.')),
		toggle('locked',_('Lock FIT/FAT button'),_('Locks the physical mode switch remotely. An AP can have a switch without advertising remote locking. Without readback, only the requested setting is shown.'))
	]);
	var times = box('policy-grid',[timeRow('start',_('LED on')),timeRow('stop',_('LED off'))]);
	var error = box('muted');
	var apply = E('button',{type:'button','class':'btn cbi-button cbi-button-apply',
		click:ui.createHandlerFn(viewSelf,function () {
			var p = Object.assign({},dev.led_policy.settings,draft);
			if (p.sync && Object.keys(draft).some(function (k) { return k !== 'locked'; }) &&
				!window.confirm(_('Turning off the LED can disconnect all wireless clients, including on a schedule. Continue?'))) return;
			busy = true;
			refresh();
			return callPolicy(idOf(dev),draft).then(function (res) {
				ensureOk(res,_('Could not save LED settings'));
				if (!res.led_policy) throw new Error(_('Could not save LED settings'));
				dev.led_policy = res.led_policy;
				draft = {};
				ui.addNotification(null,E('p',{},[_('Settings saved. AP behavior depends on firmware support.')]),3000);
			}).catch(notifyError).finally(function () { busy = false; refresh(); });
		})},[_('Apply')]);
	var cancel = E('button',{type:'button','class':'btn cbi-button',click:function () { draft = {}; refresh(); }},[_('Cancel')]);
	var actions = box('row',[apply,cancel,error]);
	var root = box('ap-tools tp-policy',[controls,times,actions]);
	function refresh() {
		var state = dev.led_policy;
		root.hidden = !state;
		if (!state) return;
		var current = state.settings, p = Object.assign({},current,draft);
		var disabled = busy || !dev.connected, unsupported = state.button_supported !== true && state.reported.locked == null;
		lockNote.textContent = state.reported.locked != null ?
			(state.reported.locked === p.locked ? '' : _('State differs')) :
			state.button_supported === true ? _('Setting only') :
			state.button_supported === false ? _('Remote lock not advertised') : _('Not reported');
		lockNote.hidden = !lockNote.textContent;
		linkNote.textContent = ({applying:_('Switching Wi-Fi'),checking:_('Checking Wi-Fi'),
			paused:_('Wi-Fi paused'),failed:_('Wi-Fi switch failed')})[state.wifi_link] || '';
		linkNote.hidden = !linkNote.textContent;
		Object.keys(fields).forEach(function (k) {
			var f = fields[k];
			f.disabled = disabled || (k === 'locked' && unsupported);
			if (typeof p[k] === 'boolean') f.setAttribute('aria-checked',String(p[k]));
			else if (document.activeElement !== f && f.value !== String(p[k])) f.value = String(p[k]);
			if (draft[k] === current[k]) delete draft[k];
		});
		times.hidden = !p.timer;
		var overlap = p.start === p.stop && (p.start_day === p.stop_day || p.start_day === -1 || p.stop_day === -1);
		error.textContent = p.timer && (!p.start || !p.stop || overlap) ? _('Choose distinct on and off times.') : '';
		actions.hidden = !Object.keys(draft).length;
		cancel.disabled = busy;
		apply.disabled = disabled || !!error.textContent || (unsupported && 'locked' in draft);
	}
	root.refresh = refresh;
	refresh();
	return root;
}

var callMaintenance = rpc.declare({ object:'tpac', method:'fleet', params:['action','payload'], expect:{} });
function connectionPolicy(viewSelf, dev) {
	var box = cards.box, draft = {}, busy = false;
	var facts = box('op-grid'), history = box('stack'), status = E('span',{role:'status','class':'tp-muted'});
	var names = {
		confirmed:_('AP accepted connection settings'), failed:_('AP rejected connection settings'),
		timeout:_('Connection settings confirmation timed out'), unsaved:_('AP accepted connection settings but storage failed'),
		pending:_('Waiting for confirmation'), sent:_('Sent on reconnect'), interrupted:_('Interrupted')
	};
	var keep = _('AP keepalive (seconds)'), mode = _('Offline management');
	var echo = E('input',{type:'number',min:20,max:80,step:1,placeholder:_('Default (30)'), 'aria-label':keep,
		input:function () { draft.keepalive = echo.value; refresh(); }});
	var offline = E('select',{'class':'cbi-input-select','aria-label':mode,
		change:function () { draft.offline_selfmanage = offline.value; refresh(); }
	},[E('option',{value:''},[_('AP default')]), E('option',{value:'on'},[_('Enabled')]),
		E('option',{value:'off'},[_('Disabled')])]);
	function field(label,input,tip) {
		return box('row',[box('inline',[label,cards.hint(label,tip)]),input]);
	}
	var enabled = E('select',{'class':'cbi-input-select','aria-label':_('Band steering'),
		change:function () { draft.steering = enabled.value; refresh(); }
	},[E('option',{value:''},[_('Controller default')]), E('option',{value:'on'},[_('Enabled')]),
		E('option',{value:'off'},[_('Disabled')])]);
	var limits = {};
	function limit(name,label,min,max) {
		var input = limits[name] = E('input',{type:'number',min:min,max:max,step:1,required:'required',
			'aria-label':label,input:function () { draft[name] = input.value; refresh(); }});
		return box('row',[label,input]);
	}
	var thresholds = box('policy-grid',[
		limit('threshold',_('5 GHz client threshold'),2,40),limit('difference',_('Client count difference'),1,8),
		limit('failures',_('Maximum rejections'),0,100)]);
	var steering = E('details',{'class':'tp-op-more'},[E('summary',{},[_('Band steering')]),
		box('stack',[field(_('Prefer 5 GHz'),enabled,_('Use the same SSID and security on both bands. The client decides where to connect.')),
			thresholds,box('muted',[_('Controller default: enabled · 20 / 4 / 10. An AP acknowledgement does not confirm a band change.')])])]);
	var controls = box('policy-grid',[
		field(keep,echo,_('20–80 seconds. Clear the field to restore 30 seconds.')),
		field(mode,offline,_('When disconnected, the AP can manage local access. The AP does not report its current offline mode.'))
	]);
	function changed() {
		var saved = dev.ap_maintenance.settings || {}, values = {};
		if ('keepalive' in draft && draft.keepalive !== String(saved.keepalive || ''))
			values.keepalive = draft.keepalive === '' ? null : Number(draft.keepalive);
		if ('offline_selfmanage' in draft && draft.offline_selfmanage !== choice(saved.offline_selfmanage))
			values.offline_selfmanage = draft.offline_selfmanage === '' ? null : draft.offline_selfmanage === 'on';
		if (dev.ap_maintenance.steering_default && ('steering' in draft || Object.keys(limits).some(function (k) { return k in draft; }))) {
			var desired = enabled.value ? {enabled:enabled.value === 'on'} : null;
			if (desired) Object.keys(limits).forEach(function (k) { desired[k] = Number(limits[k].value); });
			if (desired ? Object.keys(desired).some(function (k) { return desired[k] !== saved.steering?.[k]; }) : saved.steering)
				values.steering = desired;
		}
		return values;
	}
	var apply = E('button',{type:'button','class':'btn cbi-button cbi-button-apply',
		click:ui.createHandlerFn(viewSelf,function () {
			var values = changed();
			if (apply.disabled || !Object.keys(values).length) return;
			if (values.offline_selfmanage === true && !window.confirm(
				_('If the controller disconnects, guest authentication may change. Enable offline management?'))) return;
			busy = true;
			refresh();
			return callMaintenance('ap_maintenance',Object.assign({identity:idOf(dev)},values)).then(function (res) {
				ensureOk(res,_('Save failed'));
				if (!res || res.status !== 'pending') throw new Error(_('Save failed'));
				dev.ap_maintenance.status = 'pending';
			}).catch(notifyError).finally(function () { busy = false; refresh(); });
		})},[_('Apply')]);
	var cancel = E('button',{type:'button','class':'btn cbi-button',click:function () { draft = {}; refresh(); }},[_('Cancel')]);
	var actions = box('row',[apply,cancel]);
	var feedback = box('row tp-between',[status,actions]);
	var root = E('details',{'class':'tp-op-more tp-policy'},[E('summary',{},[_('Control connection')+' · '+_('Band steering')]),
		box('op-entry',[facts,controls,steering,feedback,history])]);
	function choice(value) { return value == null ? '' : (value ? 'on' : 'off'); }
	function date(value) { return value ? new Date(value * 1000).toLocaleString() : '—'; }
	function refresh() {
		var state = dev.ap_maintenance;
		root.hidden = !state;
		if (!state) return;
		var current = state.settings || {}, pending = state.status === 'pending';
		if (!pending && !busy && state.status === 'confirmed' && !Object.keys(changed()).length) draft = {};
		if (!('keepalive' in draft)) echo.value = current.keepalive || '';
		if (!('offline_selfmanage' in draft)) offline.value = choice(current.offline_selfmanage);
		var invalid = !!(echo.validity && !echo.validity.valid) ||
			(echo.value !== '' && (!Number.isInteger(Number(echo.value)) || Number(echo.value) < 20 || Number(echo.value) > 80));
		var disabled = busy || pending || !dev.connected || dev.apply_status !== 'confirmed' || L.hasViewPermission() !== true;
		echo.setAttribute('aria-invalid',String(invalid));
		steering.hidden = !state.supported || !state.steering_default;
		if (!('steering' in draft)) enabled.value = choice(current.steering?.enabled);
		thresholds.hidden = enabled.value === 'off';
		var badLimit = false;
		Object.keys(limits).forEach(function (k) {
			var input = limits[k];
			if (!(k in draft) || enabled.value !== 'on') {
				delete draft[k];
				input.value = (enabled.value && current.steering || state.steering_default || {})[k] ?? '';
			}
			input.disabled = disabled || enabled.value !== 'on';
			if (!input.disabled && input.validity && !input.validity.valid) badLimit = true;
		});
		enabled.disabled = echo.disabled = offline.disabled = disabled;
		controls.hidden = !state.supported;
		apply.disabled = invalid || badLimit || disabled || !state.supported;
		cancel.disabled = busy || pending;
		actions.hidden = !state.supported || pending || !Object.keys(changed()).length;
		status.textContent = !state.supported ? _('Connection settings are unavailable for this AP firmware') :
			badLimit ? _('Invalid band steering settings') : invalid ? _('AP keepalive must be between 20 and 80 seconds') : (names[state.status] || '');
		status.hidden = !status.textContent;
		feedback.hidden = status.hidden && actions.hidden;
		facts.replaceChildren(cards.fact(_('Last contact'),date(state.last_contact)),
			dev.connected ? cards.fact(_('Last echo interval'),state.echo_interval == null ? '—' : state.echo_interval + ' s') :
				cards.fact(_('Time since last contact'),state.since_contact == null ? '—' : '%t'.format(state.since_contact)),
			cards.fact(_('Current offline mode'),_('Unknown')));
		history.replaceChildren(...(state.history || []).map(function (item) {
			return box('row tp-between',[tr.eventTitle({event:item.event}),box('muted',[date(item.at)])]);
		}));
		history.hidden = !(state.history || []).length;
	}
	root.refresh = refresh;
	return root;
}

function maintenancePanel(viewSelf, dev, onForget) {
	var id = idOf(dev), box = cards.box;
	function action(label, fn, style) {
		return E('button',{type:'button','class':'btn cbi-button '+(style || ''),
			click:ui.createHandlerFn(viewSelf,fn)},[label]);
	}
	function request(promise, failure, success) {
		return promise.then(function (res) {
			ensureOk(res,failure);
			ui.addNotification(null,E('p',success),3000);
		}).catch(notifyError);
	}
	var versions = box('row tp-versions');
	var result = E('pre',{role:'status'});
	var pkg = E('input',{type:'text',autocomplete:'off','aria-label':_('firmware zip name'),
		placeholder:_('firmware zip name')});
	var upgrade = action(_('Upgrade'),function () {
		var file = pkg.value.trim();
		if (!file || !confirm([_('Upgrade'),dev.alias || dev.model,id,file].filter(Boolean).join(' · ')+'?')) return;
		return callUpgrade(id,file,'').then(function (res) {
			ensureOk(res,_('Upgrade failed'));
			result.textContent = tr.firmware(res);
		}).catch(notifyError);
	},'cbi-button-save');
	var manual = E('details',{'class':'tp-upgrade'},[
		E('summary',{},[_('Package file')]),box('row',[pkg,upgrade])
	]);
	function syncUpgrade() { upgrade.disabled = !dev.connected || !pkg.value.trim(); }
	pkg.addEventListener('input',syncUpgrade);
	var check = action(_('Check firmware'),function () {
		result.textContent = '';
		return callCheck(id).then(function (res) {
			ensureOk(res,_('Firmware check failed'));
			var details = Object.assign({},res);
			['hardware','current','model'].forEach(function (k) { delete details[k]; });
			if (details.latest == null) delete details.latest;
			result.textContent = tr.firmware(details);
			if (res.installable && res.package && !pkg.value.trim()) {
				pkg.value = res.package;
				manual.open = true;
				syncUpgrade();
			}
		}).catch(notifyError);
	});
	function light(on) {
		if (dev.led_policy && dev.led_policy.settings.sync &&
			!window.confirm(_('This also switches Wi-Fi. Continue?'))) return;
		return request(callLed(id,on),_('LED request failed'),on ? _('LED on requested') : _('LED off requested'));
	}
	var toggle = E('button',{type:'button',role:'switch','class':'tp-power','aria-label':_('Indicator light'),
		click:ui.createHandlerFn(viewSelf,function () { return light(toggle.getAttribute('aria-checked') !== 'true'); })
	},[E('span',{'class':'tp-track'})]);
	var code = E('input',{type:'text','aria-label':_('Country'),value:dev.country || 'CN'});
	var region = box('row tp-region',[code,action(_('Set country'),function () {
		return request(callCountry(id,code.value.trim()),_('Set country failed'),_('Country updated'));
	})]);
	var reboot = action(_('Reboot'),function () {
		if (confirm(_('Reboot access point %s?').format(id)))
			return request(callReboot(id),_('Reboot failed'),_('Reboot requested'));
	});
	var reset = action(_('Factory reset'),function () {
		if (confirm(_('Factory reset %s?').format(id)))
			return request(callFactory(id),_('Factory reset failed'),_('Factory reset requested'));
	},'cbi-button-negative');
	var forget = action(_('Forget'),function () {
		if (!confirm(_('Forget access point %s?').format(id))) return;
		return callForget(id).then(function (res) {
			ensureOk(res,_('Forget failed'));
			onForget();
		}).catch(notifyError);
	},'cbi-button-negative');
	forget.disabled = !id;
	var policy = wirelessPolicy(viewSelf,dev), connection = connectionPolicy(viewSelf,dev);
	var panel = box('ap-tools',[
		box('row tp-between',[versions,box('row',[check,manual])]),
		result,
		region,
		box('switch-list tp-service-line',[
			box('switch-line',[E('span',{},[_('Indicator light')]),toggle]),
			policy
		]),
		connection,
		box('row tp-between tp-service-line',[reboot,box('row',[reset,forget])])
	]);
	var versionKey;
	panel.refresh = function () {
		var key = JSON.stringify([dev.hardware,dev.firmware]);
		if (versionKey !== key) {
			versions.replaceChildren(cards.fact(_('Hardware'),dev.hardware || '—'),cards.fact(_('Firmware'),dev.firmware || '—'));
			versionKey = key;
		}
		region.hidden = !!dev.radio_admin_only;
		var target = dev.led_policy && dev.led_policy.led_target;
		var pending = typeof target === 'boolean';
		var known = pending || ['on','off'].includes(dev.led);
		toggle.setAttribute('aria-checked',String(pending ? target : dev.led === 'on'));
		toggle.setAttribute('aria-busy',String(dev.connected && (pending || !known)));
		toggle.disabled = !dev.connected || !known;
		policy.refresh();
		connection.refresh();
		reboot.disabled = reset.disabled = !dev.connected;
		syncUpgrade();
	};
	panel.refresh();
	return panel;
}

function apCard(viewSelf, dev, actions) {
	var box = cards.box, choices = [], id = 'panel-' + encodeURIComponent(idOf(dev));
	var ports = actions[0], maintenance = actions[1];
	var tabs = E('div',{'class':'tp-ap-tabs',role:'tablist','aria-label':_('Access point')});
	var panels = box('ap-panels');
	function select(index, focus) {
		choices.forEach(function (item,i) {
			item.tab.setAttribute('aria-selected',String(i === index));
			item.tab.tabIndex = i === index ? 0 : -1;
			item.panel.hidden = i !== index;
		});
		if (focus) choices[index].tab.focus();
	}
	function section(label, glyph, children) {
		var index = choices.length, key = id + '-' + index;
		var panel = E('div',{'class':'tp-ap-panel',role:'tabpanel',id:key,'aria-labelledby':key+'-tab'},children);
		var tab = E('button',{'class':'tp-ap-tab',type:'button',role:'tab',id:key+'-tab','aria-controls':key,
			click:function () { select(index); },
			keydown:function (e) {
				var n = choices.length;
				var next = {ArrowRight:(index+1)%n,ArrowLeft:(index+n-1)%n,Home:0,End:n-1}[e.key];
				if (typeof next === 'number') { e.preventDefault(); select(next,true); }
			}},[cards.icon(glyph),label]);
		choices.push({tab:tab,panel:panel});
		tabs.append(tab);
		panels.append(panel);
	}
	var warning = E('span',{'class':'tp-alert-dot'},['!']);
	var rf = radios.panel(dev);
	section(_('Wireless management'),'wifi',[rf]);
	if (ports) {
		section(_('LAN ports'),'ethernet',[ports]);
		choices[1].tab.append(warning);
	}
	var radioWarning = E('span',{'class':'tp-alert-dot',title:_('Check radio reports')},['!']);
	choices[0].tab.append(radioWarning);
	section(_('Maintenance'),'settings',[maintenance]);
	var capIndex = choices.length;
	function syncCap(value) {
		var old = choices[capIndex];
		if (value) {
			if (!old) section(_('Capabilities'),'scan',[capabilityPanel(value)]);
			else old.panel.replaceChildren(capabilityPanel(value));
			choices[capIndex].tab.hidden = false;
		} else if (old) {
			if (!old.panel.hidden) select(0);
			choices.pop();
			old.tab.remove(); old.panel.remove();
		}
	}
	syncCap(dev.capabilities);
	select(0);
	var header = apHeader(viewSelf, dev);
	var card = box('card tp-device tp-ap-card',[header,box('ap-nav',[tabs]),panels]);
	function status() {
		warning.hidden = !/^(failed|timed_out)$/.test(dev.port_vlan_status);
		radioWarning.hidden = !(dev.radio_transaction && dev.radio_transaction.phase === 'recovery_failed') &&
			!(dev.radio_status || []).some(function (r) { return ['missing_ssid','mismatch','stale'].includes(r.condition); });
	}
	status();
	// Keep tab focus, the alias editor and all input nodes intact across polls.
	card.refresh = function (latest, vlanDevices) {
		if (dev.model !== latest.model)
			header.querySelector('.tp-unit').replaceWith(cards.productImage(latest));
		if (JSON.stringify(dev.capabilities) !== JSON.stringify(latest.capabilities)) {
			syncCap(latest.capabilities);
			dev.capabilities = latest.capabilities;
			if (choices[capIndex] && !choices[capIndex].tab.hasAttribute('aria-selected')) {
				choices[capIndex].tab.setAttribute('aria-selected','false');
				choices[capIndex].tab.tabIndex = -1;
				choices[capIndex].panel.hidden = true;
			}
		}
		Object.assign(dev,{radio_transaction:null,radio_templates:{},radio_status:[]},latest);
		header.refresh();
		status();
		maintenance.refresh();
		if (ports) ports.refresh(vlanDevices);
		rf.refresh();
	};
	return card;
}

function portPanel(viewSelf, dev, devices) {
	var box = cards.box;
	if (!dev.port_vlan_supported)
		return '';
	var inputs = [0,1,2,3].map(function (i) { return cards.vlanField(saved(i)); });
	var info = cards.vlanHelp(devices), edited = new Set();
	function saved(i) { return Number((dev.port_vlans || [])[i]) || 0; }
	function syncActions() {
		var changed = false, invalid = false;
		inputs.forEach(function (field,i) {
			var bad = false, different;
			try { different = cards.readVlan(field) !== saved(i); }
			catch (err) { bad = different = true; }
			field.setAttribute('aria-invalid',String(bad));
			field.classList.toggle('tp-port-changed',different);
			if (!different) edited.delete(i);
			changed = changed || different;
			invalid = invalid || bad;
		});
		clear.hidden = inputs[0].disabled || !inputs.some(function (field) { return field.value.trim(); });
		cancel.hidden = apply.hidden = !changed;
		apply.disabled = invalid;
		error.hidden = !invalid;
		buttons.hidden = inputs[0].disabled || !changed;
	}
	inputs.forEach(function (field,i) {
		field.addEventListener('input',function () { edited.add(i); syncActions(); });
	});
	function refresh(tries) {
		return new Promise(function (resolve) { window.setTimeout(resolve, 1000); }).then(function () { return callAps(); }).then(function (data) {
			var ap = (data.devices || []).find(function (d) { return idOf(d) === idOf(dev); });
			if (ap && ap.port_vlan_status === 'pending' && tries > 1) return refresh(tries - 1);
			location.reload();
		});
	}
	var apply = E('button', {
		'class': 'btn cbi-button cbi-button-save',
		'click': ui.createHandlerFn(viewSelf, function () {
			var values;
			try { values = inputs.map(cards.readVlan); } catch (err) { return notifyError(err); }
			var preview = values.map(function (v, i) {
				return 'LAN ' + (i + 1) + ' → ' + (v ? 'VLAN ' + v : _('Untagged'));
			});
			if (!window.confirm(_('Replace all four front LAN settings? Connected devices may lose access.') +
				'\n' + preview.join('\n'))) return;
			return callPorts(idOf(dev), values).then(function (res) {
				ensureOk(res, _('Save failed'));
				return refresh(15);
			}).catch(notifyError);
		})
	}, _('Apply port VLANs'));
	var state = box('row');
	var hint = box('muted', [_('Wait for the AP to be online and wireless configuration to finish.')]);
	var error = box('problem', [_('vlan must be an integer between 0 and 4094')]);
	error.setAttribute('role','alert');
	var clear = E('button', {type:'button','class':'tp-rf-tool',click:function () {
		inputs.forEach(function (field,i) { field.value = ''; edited.add(i); });
		syncActions();
		inputs[0].focus();
	}}, _('Clear fields'));
	var cancel = E('button', {type:'button','class':'btn cbi-button',click:function () {
		edited.clear();
		inputs.forEach(function (field,i) { field.value = saved(i) || ''; });
		syncActions();
		inputs[0].focus();
	}}, _('Discard changes'));
	var buttons = box('row tp-port-actions',[cancel,apply]);
	var editor = box('stack tp-port-editor', [
		box('row tp-between', [box('row tp-port-title',[E('strong', {}, [_('LAN port VLANs')]), info]), box('row',[state,clear])]),
		box('ports', inputs.map(function (field, i) {
			return E('label', { 'class': 'tp-stack' }, [box('row tp-jack', [cards.icon('ethernet'), 'LAN ' + (i + 1)]), field]);
		})),
		error,hint,buttons
	]);
	editor.refresh = function (vlanDevices) {
		if (Array.isArray(vlanDevices)) info.updateDevices(vlanDevices);
		var waiting = !dev.connected || dev.apply_status !== 'confirmed';
		var disabled = waiting || dev.port_vlan_status === 'pending';
		var label = dev.port_vlan_status ? tr.state(dev.port_vlan_status, 'apply') :
			(dev.port_vlans ? _('Last confirmed') : _('Not configured by TPAC'));
		state.replaceChildren(cards.badge(label, cards.tone(dev.port_vlan_status)));
		hint.hidden = !waiting;
		inputs.forEach(function (field,i) {
			field.disabled = disabled;
			if (!edited.has(i) && field !== document.activeElement) field.value = saved(i) || '';
		});
		syncActions();
	};
	editor.refresh();
	return editor;
}

return view.extend({
	load: function () {
		return callAps();
	},

	render: function (data) {
		if (data && data.ok === false)
			return cards.root('aps',[cards.box('problem',[tr.error(data,_('Unreachable'))])]);
		var devices = (data && data.devices) || [];
		var viewSelf = this, byId = new Map();
		var box = cards.box;
		var groups = data.groups || {}, chosen = new Set(), tools = box('row');
		var filter = E('select',{'aria-label':_('AP group'),change:function () {
			byId.forEach(function (card) { card.hidden = !!filter.value && filter.value !== card.dataset.group; });
		}},[E('option',{value:''},[_('All APs')]),E('option',{value:'-'},[_('Ungrouped')])].concat(
			Object.entries(groups).map(function (g) { return E('option',{value:g[0]},[g[1]]); })));
		function selected() {
			tools.replaceChildren();
			if (!chosen.size) return;
			var to = cards.link('groups',_('Manage %s selected APs').format(chosen.size));
			to.href += '#' + Array.from(chosen).map(function (k) { return 'ap='+encodeURIComponent(k); }).join('&');
			tools.append(to);
		}
		var blocks = [box('row tp-between', [box('row',[box('title', [_('Access points')]),filter,tools]),
			box('row',[cards.link('groups',_('AP groups'))])])];

		devices.filter(function (d) { return d.status === 'adopted'; }).forEach(function (dev) {
			var id = idOf(dev);
			var deviceCard = apCard(viewSelf, dev, [
				portPanel(viewSelf, dev, data.vlan_devices),
				maintenancePanel(viewSelf,dev,function () {
					byId.delete(id); chosen.delete(id); selected();
					deviceCard.remove();
					if (!byId.size) root.append(box('card tp-empty', [cards.icon('ap'), _('No adopted access points')]));
				})
			]);
			deviceCard.id = 'ap-' + encodeURIComponent(id);
			deviceCard.dataset.group = dev.group || '-';
			var pick = E('input',{type:'checkbox','aria-label':_('Select %s').format(dev.alias || dev.model || id),
				change:function () { if (pick.checked) chosen.add(id); else chosen.delete(id); selected(); }});
			var line = deviceCard.querySelector('.tp-ap-heading');
			line.prepend(pick);
			if (groups[dev.group]) line.append(cards.badge(groups[dev.group],'blue'));
			deviceCard.style.scrollMarginTop = '6rem';
			byId.set(id,deviceCard);
			blocks.push(deviceCard);
			if (location.hash === '#' + deviceCard.id)
				requestAnimationFrame(function () {
					deviceCard.tabIndex = -1;
					deviceCard.focus({preventScroll:true});
					deviceCard.scrollIntoView({block:'start'});
				});
		});

		if (blocks.length === 1)
			blocks.push(box('card tp-empty', [cards.icon('ap'), _('No adopted access points')]));

		var root = cards.root('aps', blocks), nextRefresh = 0;
		function tick() {
			if (!root.isConnected) { poll.remove(tick); return; }
			if (document.hidden) return;
			// Use a single request for all APs. Only an active, timed radio
			// operation needs faster updates than the normal ten-second poll.
			var now = performance.now();
			if (now < nextRefresh && !devices.some(function (d) {
				return byId.has(idOf(d)) && d.radio_transaction && d.radio_transaction.remaining != null;
			})) return;
			nextRefresh = now + 9500;
			return callAps().then(function (result) {
				if (!Array.isArray(result.devices)) return;
				result.devices.forEach(function (latest) {
					var card = byId.get(idOf(latest));
					if (card && latest.status === 'adopted') card.refresh(latest,result.vlan_devices);
				});
			}).catch(function () { /* Retry without erasing unsaved edits. */ });
		}
		if (byId.size) requestAnimationFrame(function () { if (root.isConnected) poll.add(tick,2); });
		return root;
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
