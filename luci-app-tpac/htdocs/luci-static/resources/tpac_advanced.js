'use strict';
'require baseclass';
'require rpc';
'require ui';
'require tpac_i18n as tr';

var saveOptions = rpc.declare({ object: 'tpac', method: 'profile_options', params: ['name', 'options'], expect: {} });
var inspect = rpc.declare({ object: 'tpac', method: 'diagnostics', params: ['action', 'payload'], expect: {} });

function select(values, value) {
	var node = E('select', {}, Object.keys(values).map(function (key) {
		return E('option', { value: key }, [values[key]]);
	}));
	node.value = value;
	return node;
}

function check(value) {
	var node = E('input', { type: 'checkbox' });
	node.checked = value;
	return node;
}

function field(text, node) {
	return E('label', { 'class': node.type === 'checkbox' ? 'tp-row tp-check' : 'tp-stack' },
		node.type === 'checkbox' ? [node, text] : [E('span', {}, [text]), node]);
}

function ssidField(input, caption, value) {
	var encoding = select({ 'utf-8': 'UTF-8', gbk: 'GBK' }, value || 'utf-8');
	var count = E('small', { 'class': 'tp-muted tp-number', 'aria-live': 'polite' });
	var reason = E('span', { role: 'status' });
	var convert = E('button', { type: 'button', 'class': 'btn cbi-button-action', click: function () {
		if (encoding.value !== 'gbk' || convert.disabled) return;
		encoding.value = 'utf-8';
		update();
		encoding.focus();
	} }, _('Use UTF-8'));
	var note = E('div', { 'class': 'tp-row tp-encoding-hint tp-muted' }, [reason, convert]);
	var wire = E('small', { 'class': 'tp-muted tp-number', style: 'overflow-wrap:anywhere' });
	var timer, revision = 0;
	input.maxLength = 32;
	encoding.name = 'encoding';
	encoding.setAttribute('aria-label', _('SSID encoding'));
	function display(size) {
		count.textContent = size == null ? _('Cannot encode this SSID') : _('%s bytes').format(size + ' / 32');
		count.className = 'tp-number ' + (size == null || size > 32 ? 'tp-problem' : 'tp-muted');
	}
	function update() {
		var ssid = input.value, ticket = ++revision;
		var utf8 = new TextEncoder().encode(ssid).length;
		var differs = /[^\x00-\x7f]/.test(ssid);
		var gbk = encoding.value === 'gbk';
		var switching = !gbk && value === 'gbk' && differs;
		note.hidden = !differs || (!gbk && !switching);
		convert.hidden = convert.disabled = !gbk || !differs || utf8 > 32;
		reason.textContent = utf8 > 32
			? _('Shorten the network name to 32 UTF-8 bytes or fewer.')
			: switching
				? _('After applying, reconnect using the same name. GBK-only devices may lose access.')
				: _('Macs may not join by name because GBK and UTF-8 broadcast different bytes.');
		wire.hidden = true;
		clearTimeout(timer);
		if (!ssid || encoding.value === 'utf-8') return display(utf8);
		count.textContent = '…';
		// TextEncoder only generates UTF-8. Ask the controller for GBK's
		// exact byte count, ignoring answers to superseded keystrokes.
		timer = setTimeout(function () {
			inspect('ssid_size', { ssid: ssid, encoding: 'gbk' }).then(function (res) {
				if (ticket !== revision) return;
				display(res.ok ? res.bytes : null);
				if (res.ok && res.valid && res.hex) {
					wire.textContent = _('Configured SSID bytes')+' · '+res.hex.match(/../g).join(' ').toUpperCase()+
						' · UTF-8 '+_('%s bytes').format(res.utf8_bytes+' / 32');
					wire.hidden = false;
				}
			}).catch(function () { if (ticket === revision) count.textContent = _('Unreachable'); });
		}, 220);
	}
	input.addEventListener('input', update);
	encoding.addEventListener('change', update);
	update();
	return {
		node: E('div', { 'class': 'tp-ssid-row' }, [
			E('label', { 'class': 'tp-stack' }, [
				E('span', { 'class': 'tp-row tp-between' }, [caption, count]), input
			]), encoding, note, wire
		]),
		encoding: encoding,
		patch: function (row, saved) {
			if (encoding.value === 'utf-8' && new TextEncoder().encode(row.ssid == null ? input.value : row.ssid).length > 32) {
				var err = new Error(_('Shorten the network name to 32 UTF-8 bytes or fewer.'));
				err.general = true;
				throw err;
			}
			if (encoding.value !== (saved || 'utf-8')) row.encoding = encoding.value;
			return row;
		}
	};
}

function admission(w, radios, members) {
	var modes = { off: _('Disabled'), allow: _('Allow list'), deny: _('Deny list') };
	var mode = select(modes, w.mac_mode || 'off');
	var entries = E('textarea', { rows: 4, name: 'mac_list', autocomplete: 'off', spellcheck: 'false',
		'aria-label': _('One MAC per line'), placeholder: '02:00:00:00:00:01' });
	entries.value = (w.mac_list || []).join('\n');
	mode.name = 'mac_mode';
	var title = E('span', { 'class': 'tp-muted' });
	var explanation = E('div', { 'class': 'tp-muted' });
	var status = E('div', { 'class': 'tp-muted', 'aria-live': 'polite' });
	var warning = E('div', { role: 'alert', 'class': 'tp-problem' });
	var editing = E('div', { 'class': 'tp-stack' }, [explanation, field(_('One MAC per line'), entries), status]);
	var keep = check(true), saved = field(_('Keep the saved list when disabled'),keep);
	var panel = E('details', { 'class': 'tp-access' }, [
		E('summary', {}, [_('MAC admission'), title]),
		E('div', { 'class': 'tp-stack' }, [field(_('Access policy'), mode), warning, saved, editing])
	]);
	function read() {
		var setting = mode.value, addresses = entries.value.toLowerCase().split(/[,，\s]+/).filter(Boolean);
		var set = new Set(addresses), privateCount = 0, affected = new Set(), error = '';
		var blocked = members().some(function (d) { return !d.wlan_features?.mac_acl; });
		mode.disabled = blocked && setting === 'off';
		editing.hidden = setting === 'off';
		saved.hidden = !editing.hidden || !w.mac_list?.length;
		title.textContent = modes[setting] + (editing.hidden ? '' : ' · ' + addresses.length);
		if (editing.hidden) {
			warning.className = 'tp-muted';
			warning.textContent = blocked ? _('MAC admission is not verified for this AP') : '';
			return { mac_mode: 'off', mac_list: keep.checked ? (w.mac_list || []) : [] };
		}
		var allow = setting === 'allow';
		explanation.textContent = (allow ? _('Only listed clients may join.') : _('Listed clients cannot join.')) +
			' ' + _('Applies on the next association while the controller is online.');
		if (blocked) error = _('MAC admission is not verified for this AP');
		else if (!addresses.length) error = allow ? _('Empty allow list') : _('Empty deny list');
		else if (addresses.length > 256) error = _('Use at most 256 MAC addresses');
		else if (set.size !== addresses.length) error = _('Duplicate MAC address');
		else set.forEach(function (mac) {
			var octet = parseInt(mac, 16);
			if (!/^([a-f0-9]{2}:){5}[a-f0-9]{2}$/.test(mac) || (octet & 1) || mac === '00:00:00:00:00:00')
				error = _('Invalid client MAC');
			else if (octet & 2) privateCount++;
		});
		members().forEach(function (d) {
			(d.stations || []).forEach(function (st) {
				var mac = (st.mac || '').toLowerCase();
				if (mac && st.ssid === w.ssid && radios.includes(Number(st.radio)) && set.has(mac) !== allow)
					affected.add(mac);
			});
		});
		warning.className = 'tp-problem';
		warning.textContent = error;
		status.textContent = error ? '' : [_('%s affected clients').format(affected.size),
			Array.from(affected).join(' · '), privateCount ? _('Includes locally administered MAC addresses') : '']
			.filter(Boolean).join(' · ');
		return { mac_mode: setting, mac_list: addresses.sort(), error: error };
	}
	mode.addEventListener('change', read);
	entries.addEventListener('input', read);
	read();
	return {
		node: panel, sync: read,
		patch: function (patch) {
			var result = read();
			if (result.error) throw Error(result.error);
			if (result.mac_mode !== (w.mac_mode || 'off') ||
				result.mac_list.join() !== (w.mac_list || []).join()) {
				patch.mac_mode = result.mac_mode;
				patch.mac_list = result.mac_list;
			}
		}
	};
}

function igmpPanel() {
	var output = E('div', { 'class': 'tp-stack', 'aria-live': 'polite' });
	var panel = E('details', { 'class': 'tp-access' }, [
		E('summary', {}, [_('IGMP snooping'), E('span', { 'class': 'tp-muted' }, [_('Read only')])]),
		E('div', { 'class': 'tp-stack' }, [
			_('AP-side IGMP snooping is unverified. Bridge settings apply to the whole bridge.'), output
		])
	]);
	function state(label, flag) {
		return E('div', { 'class': 'tp-row tp-between' }, [
			E('span', { 'class': 'tp-muted' }, [label]),
			E('span', { 'class': flag ? 'tp-good tp-badge' : 'tp-muted' },
				[flag == null ? _('Unknown') : flag ? _('Enabled') : _('Disabled')])
		]);
	}
	panel.addEventListener('toggle', function () {
		if (!panel.open) return;
		output.textContent = '…';
		inspect('igmp', {}).then(function (res) {
			if (!res.ok || !Array.isArray(res.bridges)) throw Error(_('Unreachable'));
			if (!res.bridges.length) return output.textContent = _('No local bridge detected');
			output.replaceChildren(...res.bridges.map(function (bridge) {
				return E('div', { 'class': 'tp-bridge' }, [
					E('strong', { 'class': 'tp-number' }, [bridge.name]),
					state(_('IGMP snooping'), bridge.multicast_snooping),
					state(_('Querier'), bridge.multicast_querier),
					state(_('VLAN filtering'), bridge.vlan_filtering),
					E('div',{'class':'tp-muted tp-mdb-heading'},[!bridge.members ? _('Multicast table unavailable') :
						bridge.members.length ? _('IPv4 multicast forwarding') : _('No IPv4 multicast entries')]),
					...(bridge.members || []).map(function (row) {
						return E('div',{'class':'tp-mdb-entry'},[
							E('span',{'class':'tp-number'},[row.group]),
							E('span',{'class':'tp-muted'},[row.port+(row.vlan ? ' · VLAN '+row.vlan : '')])
						]);
					}), bridge.truncated ? _('Showing the first 64 entries') : ''
				]);
			}));
		}).catch(function () { output.textContent = _('Unreachable'); });
	});
	return panel;
}

function editor(profile, slots, legacy, members) {
	var w = profile.wlans[slots[0]], inputs = {}, initial = {}, labels = {}, general = [], advanced = [];
	function add(group, key, label, control, fallback) {
		var value = initial[key] = w[key] == null ? fallback : w[key];
		if (control.type === 'number') {
			control.type = 'text';
			control.inputmode = 'numeric';
		}
		var node = inputs[key] = control === 'check' ? check(value) :
			control.tagName ? control : E('input', Object.assign({ value: value }, control));
		node.name = key;
		if (node.inputMode === 'numeric' && key !== 'rekey' && key !== 'vlan' && !value)
			node.value = '';
		labels[key] = field(label, node);
		group.push(labels[key]);
		return node;
	}
	var extend = check(false);
	var bands = slots.map(function (slot) {
		var item = profile.wlans[slot], node = check(item.enabled);
		general.push(field(_('Enable %s').format(item.band.replace('GHz', ' GHz')), node));
		return node;
	});
	if (slots.length === 1 && !profile.builtin && !Object.values(profile.wlans).some(function (other) {
		return other.ssid === w.ssid && other.band !== w.band;
	}))
		general.push(field(_('Enable %s').format(w.band === '2.4GHz' ? '5 GHz' : '2.4 GHz'), extend));
	initial.ssid = w.ssid;
	inputs.ssid = E('input', { name: 'ssid', type: 'text', value: w.ssid, required: true });
	var codec = ssidField(inputs.ssid, 'SSID', w.encoding);
	labels.ssid = codec.node;
	general.push(codec.node);
	add(general, 'description', _('Description'), { type: 'text', maxlength: 50 }, '');
	add(general, 'vlan', 'VLAN', { type: 'number', min: 0, max: 4094 }, 0);
	add(general, 'hidden', _('Hide SSID'), 'check', false);

	var security = add(advanced, 'security', _('Security'), select({
		psk: 'WPA-PSK / WPA2-PSK', sae: 'WPA2-PSK / WPA3-SAE', radius: 'WPA / WPA2 · RADIUS', open: _('Open network')
	}, w.security));
	function checkSupport(blocked) {
		security.querySelector('[value="sae"]').disabled = blocked;
		security.title = blocked ? _('This AP does not support WPA3') : '';
		var unavailable = members().some(function (d) { return !d.wlan_features?.gbk; });
		codec.encoding.querySelector('[value="gbk"]').disabled = unavailable;
		codec.encoding.title = unavailable ? _('GBK SSID is not verified for this AP') : '';
		if (acl) acl.sync();
	}
	checkSupport(legacy);
	var password = add(advanced, 'password', _('Password'), {
		type: 'password', autocomplete: 'new-password', maxlength: 64
	}, '');
	var auth = add(advanced, 'auth', _('Authentication'), select({
		auto: _('Automatic'), wpa2: 'WPA2', wpa: 'WPA'
	}, w.auth));
	var cipher = add(advanced, 'cipher', _('Cipher'), select({
		aes: 'AES', auto: _('Automatic'), tkip: 'TKIP'
	}, w.cipher));
	add(advanced, 'radius_ip', _('RADIUS IPv4 address'), { type: 'text', required: true }, '');
	add(advanced, 'radius_port', _('RADIUS port'), { type: 'number', min: 1, max: 65535 }, 1812);
	add(advanced, 'rekey', _('Group rekey interval (s)'), {
		type: 'number', min: 0, max: 604800, title: _('Use 0 or 30 to 604800 seconds')
	}, 86400);
	add(advanced, 'max_clients', _('Maximum clients'), { type: 'number', min: 1, max: 255 }, 100);
	var limit = add(advanced, 'bandwidth', _('Bandwidth control'), select({
		off: _('Disabled'), shared: _('Shared by SSID'), individual: _('Per client')
	}, w.bandwidth || 'off'), 'off');
	add(advanced, 'isolate', _('Client isolation'), 'check', false);
	add(advanced, 'upstream', _('Upload (Kbit/s)'), { type: 'number', min: 8, max: 1048576000, step: 8 }, 0);
	add(advanced, 'downstream', _('Download (Kbit/s)'), { type: 'number', min: 8, max: 1048576000, step: 8 }, 0);
	var acl = admission(w, slots.map(function (slot) {
		return profile.wlans[slot].band === '5GHz' ? 2 : 1;
	}), members);
	advanced.push(acl.node);

	function sync() {
		var open = security.value === 'open', radius = security.value === 'radius';
		labels.password.hidden = labels.auth.hidden = labels.cipher.hidden = labels.rekey.hidden = open;
		labels.radius_ip.hidden = labels.radius_port.hidden = !radius;
		labels.password.firstChild.textContent = radius ? _('RADIUS secret') : _('Password');
		password.placeholder = w.security === security.value ? _('Leave blank to keep') : _('Required');
		auth.disabled = cipher.disabled = security.value === 'sae';
		if (auth.disabled) { auth.value = 'auto'; cipher.value = 'aes'; }
		labels.upstream.hidden = labels.downstream.hidden = limit.value === 'off';
	}
	security.addEventListener('change', function () { password.value = ''; sync(); });
	limit.addEventListener('change', sync);
	sync();

	var panels = [general, advanced].map(function (items) {
		return E('div', { 'class': 'tp-fields', role: 'tabpanel' }, items);
	});
	return {
		panels: panels,
		checkSupport: checkSupport,
		read: function (changes) {
			var patch = codec.patch({}, w.encoding);
			acl.patch(patch);
			Object.keys(inputs).forEach(function (key) {
				var node = inputs[key];
				if (labels[key].hidden) return;
				var value = node.type === 'checkbox' ? node.checked :
					node.inputMode === 'numeric' ? (/^\d+$/.test(node.value) ? Number(node.value) : null) : node.value;
				if (key === 'password' ? value : value !== initial[key]) patch[key] = value;
			});
			slots.forEach(function (slot, i) {
				var row = Object.assign({}, patch);
				if (extend.checked) row.extend_band = true;
				if (bands[i].checked !== profile.wlans[slot].enabled) row.enabled = bands[i].checked;
				if (Object.keys(row).length) changes[slot] = row;
			});
			return patch.security === 'open';
		}
	};
}

return baseclass.extend({
	open: function (view, profile, devices, ensureOk, selectedSlot) {
		var groups = new Map(), choices = {}, editors = [], initial = 0;
		var auto = check(Boolean(profile.builtin || profile.auto_bind));
		auto.disabled = profile.builtin;
		function members() {
			return devices.filter(function (d) { return auto.checked || (d.profiles || []).includes(profile.name); });
		}
		function unsupported(d) {
			return d.radio_admin_only || !/^TL-(X|7)/i.test(d.model || '');
		}
		var legacy = devices.some(function (d) {
			return (profile.builtin || auto.checked || (d.profiles || []).includes(profile.name)) && unsupported(d);
		});
		Object.keys(profile.wlans).forEach(function (slot) {
			var w = profile.wlans[slot];
			// The same visible SSID can have distinct access policies or
			// encodings. Only combine fields that can be safely edited together.
			var signature = JSON.stringify(Object.keys(w).sort().filter(function (k) {
				return !['band','enabled','ssid_bytes'].includes(k);
			}).map(function (k) { return [k,w[k]]; }));
			if (!groups.has(signature)) groups.set(signature, []);
			groups.get(signature).push(slot);
		});
		groups.forEach(function (slots) {
			var ssid = profile.wlans[slots[0]].ssid;
			if (slots.includes(selectedSlot)) initial = editors.length;
			choices[editors.length] = ssid + ' · ' + slots.map(function (slot) {
				return profile.wlans[slot].band.replace('GHz', ' GHz');
			}).join(' / ');
			editors.push(editor(profile, slots, legacy, members));
		});
		auto.addEventListener('change', function () {
			var blocked = devices.some(function (d) {
				return (auto.checked || (d.profiles || []).includes(profile.name)) && unsupported(d);
			});
			editors.forEach(function (edit) { edit.checkSupport(blocked); });
		});
		var pick = select(choices, String(initial));
		pick.hidden = editors.length < 2;
		pick.setAttribute('aria-label', _('Wireless network'));
		var mlo = check(false);
		mlo.disabled = true;
		var common = E('div', { 'class': 'tp-fields tp-common' }, [
			field(_('Automatically assign to all APs'), auto), field(_('MLO requires Wi-Fi 7 controller support'), mlo),
			igmpPanel()
		]);
		var active = selectedSlot ? 0 : 1;
		var tabs = [_('General'), _('Advanced')].map(function (text, i) {
			return E('button', { 'class': 'btn', role: 'tab', click: function () { active = i; sync(); } }, text);
		});
		function sync() {
			tabs.forEach(function (tab, i) { tab.setAttribute('aria-selected', String(active === i)); });
			editors.forEach(function (edit, i) {
				edit.panels.forEach(function (panel, j) { panel.hidden = Number(pick.value) !== i || j !== active; });
			});
			common.hidden = active !== 1;
		}
		pick.addEventListener('change', sync);
		sync();
		var error = E('div', { role: 'alert' });
		var save = E('button', { 'class': 'btn cbi-button-positive', click: ui.createHandlerFn(view, function () {
			var options = { wlans: {} }, opening = false;
			try {
				for (var i = 0; i < editors.length; i++)
					if (editors[i].read(options.wlans)) opening = true;
			} catch (err) {
				pick.value = String(i);
				active = err.general ? 0 : 1;
				sync();
				error.textContent = err.message;
				return;
			}
			if (opening && !confirm(_('Allow connections without a password?'))) return;
			if (!profile.builtin && auto.checked !== Boolean(profile.auto_bind)) {
				if (auto.checked && !confirm(_('Assign this profile to all current and future APs?'))) return;
				options.auto_bind = auto.checked;
			}
			if (!Object.keys(options.wlans).length && options.auto_bind == null) return ui.hideModal();
			return saveOptions(profile.name, options).then(function (res) {
				ensureOk(res, _('Save failed'));
				location.reload();
			}).catch(function (err) { error.textContent = err.message; });
		}) }, _('Save and apply'));
		ui.showModal(tr.profile(profile), [E('div', { 'class': 'tpac tp-editor tp-options tp-stack' }, [
			E('div', { 'class': 'tp-row tp-tabs', role: 'tablist' }, tabs), pick,
			E('div', { 'class': 'tp-options-body' }, editors.reduce(function (all, edit) {
				return all.concat(edit.panels);
			}, []).concat(common)), error,
			E('div', { 'class': 'tp-row tp-modal-actions' }, [E('button', { 'class': 'btn', click: ui.hideModal }, _('Cancel')), save])
		])]);
	},
	ssidField: ssidField
});
