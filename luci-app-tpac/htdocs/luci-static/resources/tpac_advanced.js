'use strict';
'require baseclass';
'require rpc';
'require ui';
'require tpac_i18n as tr';

var saveOptions = rpc.declare({ object: 'tpac', method: 'profile_options', params: ['name', 'options'], expect: {} });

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

function editor(profile, slots, legacy) {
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
	if (slots.length === 1 && !profile.builtin)
		general.push(field(_('Enable %s').format(w.band === '2.4GHz' ? '5 GHz' : '2.4 GHz'), extend));
	add(general, 'ssid', 'SSID', { type: 'text', maxlength: 32, required: true });
	add(general, 'description', _('Description'), { type: 'text', maxlength: 50 }, '');
	add(general, 'vlan', 'VLAN', { type: 'number', min: 0, max: 4094 }, 0);
	add(general, 'hidden', _('Hide SSID'), 'check', false);

	var security = add(advanced, 'security', _('Security'), select({
		psk: 'WPA-PSK / WPA2-PSK', sae: 'WPA2-PSK / WPA3-SAE', radius: 'WPA / WPA2 · RADIUS', open: _('Open network')
	}, w.security));
	function checkSupport(blocked) {
		security.querySelector('[value="sae"]').disabled = blocked;
		security.title = blocked ? _('This AP does not support WPA3') : '';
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
			var patch = {};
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
		function unsupported(d) {
			return d.radio_admin_only || !/^TL-(X|7)/i.test(d.model || '');
		}
		var legacy = devices.some(function (d) {
			return (profile.builtin || auto.checked || (d.profiles || []).includes(profile.name)) && unsupported(d);
		});
		Object.keys(profile.wlans).forEach(function (slot) {
			var w = profile.wlans[slot];
			if (!groups.has(w.ssid)) groups.set(w.ssid, []);
			groups.get(w.ssid).push(slot);
		});
		groups.forEach(function (slots, ssid) {
			if (slots.includes(selectedSlot)) initial = editors.length;
			choices[editors.length] = ssid + ' · ' + slots.map(function (slot) {
				return profile.wlans[slot].band.replace('GHz', ' GHz');
			}).join(' / ');
			editors.push(editor(profile, slots, legacy));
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
			field(_('Automatically assign to all APs'), auto), field(_('MLO requires Wi-Fi 7 controller support'), mlo)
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
			editors.forEach(function (edit) { if (edit.read(options.wlans)) opening = true; });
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
	}
});
