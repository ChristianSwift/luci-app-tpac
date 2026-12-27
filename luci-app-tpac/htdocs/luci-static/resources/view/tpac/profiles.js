'use strict';
'require view';
'require tpac_tuning as optimization';
'require tpac_fleet as fleet';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require tpac_advanced as advanced';

var callOptions = rpc.declare({ object: 'tpac', method: 'profile_options', params: ['name', 'options'], expect: {} });
var callVlans = rpc.declare({ object: 'tpac', method: 'profile_vlans', params: ['name', 'vlans'], expect: {} });
var callProfiles = rpc.declare({ object: 'tpac', method: 'profiles', expect: { } });
var callProfileSave = rpc.declare({
	object: 'tpac',
	method: 'profile_save',
	params: ['name', 'wlans', 'replace', 'push', 'edit_band'],
	expect: { }
});
var callProfileDelete = rpc.declare({ object: 'tpac', method: 'profile_delete', params: ['name'], expect: { } });
var callExport = rpc.declare({ object: 'tpac', method: 'profiles_export', expect: { } });
var callImport = rpc.declare({ object: 'tpac', method: 'profiles_import', params: ['data'], expect: { } });
var callMembers = rpc.declare({ object: 'tpac', method: 'profile_members', params: ['name', 'add', 'remove'], expect: { } });
var callAps = rpc.declare({ object: 'tpac', method: 'aps', expect: { } });

function ensureOk(res, fallback) {
	if (res && res.ok === false)
		throw new Error(tr.error(res, fallback));
	Object.keys(res && res.push || {}).forEach(function (id) {
		if (res.push[id] !== true)
			throw new Error(_('Profile saved. Could not apply to %s.').format(id) + ' ' +
				(typeof res.push[id] === 'string' ? tr.message(res.push[id]) : _('Assign failed')));
	});
	return res;
}

function notifyError(err) {
	ui.addNotification(null, E('p', {}, document.createTextNode(err.message || String(err))), 5000);
}

function profileSwitch(p, refresh) {
	var box = cards.box, wlans = p.wlans || {}, keys = Object.keys(wlans);
	var active = keys.filter(function (k) { return wlans[k].enabled; });
	var on = active.length > 0, targets = on ? active : (p.resume_slots || []);
	var label = (on ? _('Disable %s') : _('Enable %s')).format(tr.profile(p));
	var button = E('button', {
		'class':'tp-power', type:'button', role:'switch', 'aria-checked':String(on),
		'aria-label':label, title:label, click:function () {
			if (!targets.length) return setup();
			return submit(targets);
		}
	}, [E('span', {'class':'tp-track', 'aria-hidden':'true'})]);
	button.disabled = !keys.length;

	function submit(slots, password, modal) {
		if (button.disabled || !slots.length) return;
		if (!on && slots.some(function (k) { return wlans[k].security === 'open'; }) &&
			!confirm(_('Allow connections without a password?'))) return;
		var changes = {};
		slots.forEach(function (k) {
			changes[k] = {enabled: !on};
			if (!on && wlans[k].needs_password) changes[k].password = password;
		});
		button.disabled = true;
		button.setAttribute('aria-busy', 'true');
		if (modal) modal.save.disabled = modal.cancel.disabled = true;
		return callOptions(p.name, {wlans:changes}).then(function (res) {
			ensureOk(res, _('Save failed'));
			button.setAttribute('aria-checked', String(!on));
			if (modal) ui.hideModal();
			return refresh();
		}).catch(function (err) {
			if (modal) {
				modal.error.textContent = err.message;
				modal.save.disabled = modal.cancel.disabled = false;
			} else notifyError(err);
		}).finally(function () {
			button.disabled = false;
			button.setAttribute('aria-busy', 'false');
		});
	}

	function setup() {
		var modal = {error:E('div', {'class':'tp-problem', role:'alert'})};
		var password = E('input', {type:'password', autocomplete:'new-password', maxlength:64, placeholder:_('8–63 bytes')});
		var field = E('label', {'class':'tp-stack'}, [_('Wi-Fi password'), password]);
		var checks = keys.map(function () {
			var check = E('input', {type:'checkbox', change:sync});
			check.checked = keys.length === 1;
			return check;
		});
		function selected() { return keys.filter(function (_, i) { return checks[i].checked; }); }
		function sync() {
			var slots = selected();
			field.hidden = !slots.some(function (k) { return wlans[k].needs_password; });
			modal.save.disabled = !slots.length || (!field.hidden && !password.value);
			modal.error.textContent = '';
		}
		password.addEventListener('input', sync);
		modal.cancel = E('button', {'class':'btn', type:'button', click:ui.hideModal}, _('Cancel'));
		modal.save = E('button', {'class':'btn cbi-button-positive', type:'button', click:function () {
			return submit(selected(), password.value, modal);
		}}, _('Save and apply'));
		sync();
		ui.showModal(label, [box('stack tp-editor tp-options tpac', [
			box('choices', keys.map(function (k, i) {
				var w = wlans[k];
				return E('label', {'class':'tp-choice tp-row'}, [
					checks[i], box('stack', [E('span', {}, [w.ssid]), box('muted', [w.band.replace(/\s*GHz$/, ' GHz')])]),
					box('row', [w.vlan ? cards.badge('VLAN ' + w.vlan, 'blue') : '',
						w.security === 'open' ? cards.badge(_('Open network'), 'warn') : ''])
				]);
			})), field, modal.error, box('row tp-modal-actions', [modal.cancel, modal.save])
		])]);
	}
	return button;
}

function vlanButton(viewSelf, profile, devices) {
	return E('button', {
		'class': 'btn cbi-button',
		'click': function () {
			var groups = new Map(), fields = [];
			Object.keys(profile.wlans).forEach(function (slot) {
				var wlan = profile.wlans[slot];
				if (!groups.has(wlan.ssid))
					groups.set(wlan.ssid, { slots: [], bands: [], field: cards.vlanField(wlan.vlan) });
				var group = groups.get(wlan.ssid);
				group.slots.push(slot);
				group.bands.push(wlan.band || slot);
			});
			groups.forEach(function (group, ssid) {
				fields.push(E('label', { 'class': 'tp-stack' }, [
					E('strong', {}, [ssid]), group.bands.join(' / '), group.field
				]));
			});
			ui.showModal(_('Bind VLAN') + ' · ' + tr.profile(profile), [
				E('div', { 'class': 'tpac' }, [
					cards.box('fields', fields),
					cards.box('row tp-vlan-note', [cards.vlanHelp(devices),
						cards.box('muted', [_('Applies to all APs using this profile. Clients may need to renew DHCP.')])]),
					cards.box('row', [
						E('button', { 'class': 'btn', 'click': ui.hideModal }, _('Cancel')),
						E('button', { 'class': 'btn cbi-button cbi-button-save',
							'click': ui.createHandlerFn(viewSelf, function () {
								var vlans = {};
								try {
									groups.forEach(function (g) {
										g.slots.forEach(function (slot) { vlans[slot] = cards.readVlan(g.field); });
									});
								} catch (err) { return notifyError(err); }
								return callVlans(profile.name, vlans).then(function (res) {
									ensureOk(res, _('Save failed'));
									ui.hideModal();
									location.reload();
								}).catch(notifyError);
							})
						}, _('Save and apply'))
					])
				])
			]);
		}
	}, _('Bind VLAN'));
}

function editProfile(viewSelf, profiles, profile) {
	var box = cards.box, fields = {};
	if (profile) Object.values(profile.wlans).forEach(function (w) { fields[w.band] = w; });
	var name = E('input', { type: 'text', autocomplete: 'off' });
	var combined = E('input', { type: 'checkbox', 'role': 'switch' });
	combined.checked = !profile || profile.dual_mode === 'unified';
	var low = E('input', { type: 'text', value: fields['2.4GHz']?.ssid || '' });
	var high = E('input', { type: 'text', value: combined.checked ? '' : fields['5GHz'].ssid });
	var password = E('input', { type: 'password', autocomplete: 'new-password',
		placeholder: profile ? _('Leave blank to keep') : _('8–63 bytes') });
	var vlan = E('input', { type: 'text', inputmode: 'numeric', maxlength: 4,
		placeholder: profile ? _('Leave blank to keep') : _('Untagged') });
	var label = E('span');
	var firstField = advanced.ssidField(low, label, fields['2.4GHz']?.encoding);
	var secondField = advanced.ssidField(high, _('5 GHz SSID'), fields['5GHz']?.encoding);
	var error = E('div', { 'class': 'tp-problem', role: 'alert' });
	function update() {
		secondField.node.hidden = high.disabled = combined.checked;
		label.textContent = combined.checked ? _('SSID') : _('2.4 GHz SSID');
		error.textContent = '';
	}
	combined.addEventListener('change', update);
	update();
	var save = E('button', { 'class': 'btn cbi-button cbi-button-save',
		'click': ui.createHandlerFn(viewSelf, function () {
			var id = profile ? profile.name : name.value.trim();
			var first = low.value.trim(), other = combined.checked ? first : high.value.trim();
			if (!id || !first || !other) return error.textContent = _('Name and SSID required');
			if (!profile && profiles.some(function (p) { return p.name === id; }))
				return error.textContent = _('Profile name already exists');
			if (!combined.checked && first === other)
				return error.textContent = _('Enter different 2.4 GHz and 5 GHz SSIDs.');
			var common = { password: password.value };
			try {
				if (vlan.value.trim()) common.vlan = cards.readVlan(vlan);
				var wlans = {
					'2.4GHz': firstField.patch(Object.assign({ ssid: first }, common), fields['2.4GHz']?.encoding),
					'5GHz': (combined.checked ? firstField : secondField).patch(
						Object.assign({ ssid: other }, common), fields['5GHz']?.encoding)
				};
			} catch (err) { error.textContent = err.message; return; }
			return callProfileSave(id, wlans, !!profile, true, false).then(function (res) {
				ensureOk(res, _('Save failed'));
				ui.hideModal();
				location.reload();
			}).catch(function (err) { error.textContent = err.message; });
		})
	}, _('Save and apply'));
	ui.showModal(profile ? _('Edit profile') + ' · ' + tr.profile(profile) : _('New profile'), [
		E('div', { 'class': 'tpac tp-editor' }, [
			profile ? '' : E('label', { 'class': 'tp-stack' }, [_('Name'), name]),
			E('label', { 'class': 'tp-row tp-between tp-combine' }, [_('Combine bands'), combined]),
			box('column', [firstField.node, secondField.node]),
			box('fields', [
				E('label', { 'class': 'tp-stack' }, [_('Wi-Fi password'), password]),
				E('label', { 'class': 'tp-stack' }, [_('VLAN ID (both bands)'), vlan])
			]),
			error, box('row tp-modal-actions', [E('button', { 'class': 'btn', click: ui.hideModal }, _('Cancel')), save])
		])
	]);
}

function bandButton(viewSelf, profile, w, label) {
	return E('button', {
		'class': 'tp-edit', title: label, 'aria-label': label,
		'click': ui.createHandlerFn(viewSelf, function () {
			var ssid = E('input', { 'type': 'text', 'value': w.ssid });
			var pass = E('input', { 'type': 'password', 'autocomplete': 'new-password' });
			var name = advanced.ssidField(ssid, _('SSID'), w.encoding);
			ui.showModal(label, [
				E('p', {}, _('Clients on the edited band may briefly disconnect.')),
				E('div', { 'class': 'tpac tp-editor' }, [name.node]),
				E('p', {}, [E('label', {}, [_('New password (leave blank to keep)'), ' ', pass])]),
				E('div', { 'class': 'right' }, [
					E('button', { 'class': 'btn', 'click': ui.hideModal }, _('Cancel')), ' ',
					E('button', {
						'class': 'btn cbi-button cbi-button-save',
						'click': ui.createHandlerFn(viewSelf, function () {
							var wlans = {};
							try {
								wlans[w.band] = name.patch({ ssid: ssid.value.trim(), password: pass.value }, w.encoding);
							} catch (err) { return notifyError(err); }
							return callProfileSave(profile.name, wlans, false, true, true).then(function (res) {
								ensureOk(res, _('Save failed'));
								ui.hideModal();
								location.reload();
							}).catch(notifyError);
						})
					}, _('Save and apply'))
				])
			]);
		})
	}, [cards.icon('edit')]);
}

function apLabel(dev) {
	return dev.alias || dev.wtp_name || [dev.model, dev.source_ip || dev.identity].filter(Boolean).join(' · ');
}

function bindGroups(profile, devices, refresh) {
	return fleet.load().then(function (data) {
		var groups = data.config.groups, selectors = [], singles = [], box = cards.box;
		function choice(key, text, settings, items) {
			var bound = settings?.profiles?.[profile.name];
			var input = fleet.select([['',_('Inherit')],['true',_('Bind')],['false',_('Exclude')]],bound ?? '');
			items.push({id:key,input:input,initial:input.value});
			return fleet.field(text,input);
		}
		var groupRows = Object.keys(groups).map(function (gid) {
			return choice(gid,groups[gid].name+' · '+groups[gid].members.length,groups[gid].settings,selectors);
		});
		function submit() {
			var changes = [];
			function collect(items,kind) {
				items.forEach(function (c) {
					if (c.initial === c.input.value) return;
					var value = JSON.parse(JSON.stringify(data.config[kind][c.id] || {}));
					var layer = kind === 'groups' ? value.settings : value;
					layer.profiles ||= Object.create(null);
					if (c.input.value === '') delete layer.profiles[profile.name];
					else layer.profiles[profile.name] = c.input.value === 'true';
					changes.push({kind:kind,id:c.id,value:value});
				});
			}
			collect(selectors,'groups'); collect(singles,'overrides');
			return fleet.preview(data,changes,null,refresh,show);
		}
		function show() { ui.showModal(_('Group bindings'),[body]); }
		var body = box('op-modal tpac',[cards.heading(tr.profile(profile),cards.link('groups',_('AP groups'))),
			box('op-grid',groupRows),fleet.more(_('Individual exceptions'),[box('op-grid',data.devices.map(function (d) {
				return choice(d.identity,d.name+' · '+(d.source_ip || d.identity),data.config.overrides[d.identity],singles);
			}))],!groupRows.length),box('row tp-modal-actions',[
				fleet.button(_('Cancel'),ui.hideModal,'',true),fleet.button(_('Preview changes'),submit,'cbi-button-action')])]);
		show();
	});
}
function manageAPs(view, profile, devices, refresh) {
	var box = cards.box;
	var choices = [];
	var info = box('muted');
	var problem = E('div', { 'class': 'tp-problem', 'role': 'alert' });
	var demand = [0, 0];
	Object.keys(profile.wlans || {}).forEach(function (key) {
		if (profile.wlans[key].enabled !== false) demand[key.startsWith('radio2_') ? 1 : 0]++;
	});
	var rows = devices.map(function (dev) {
		var id = dev.identity || dev.base_mac;
		var assigned = (dev.profiles || []).includes(profile.name);
		var limit = dev.slot_limit, slots = dev.slot_limits || {};
		var capacity = [slots['2.4'] ?? limit, slots['5'] ?? limit];
		var used = [1, 2].map(function (radio) {
			return (dev.assigned_slots || []).filter(function (slot) { return slot.startsWith('radio' + radio + '_'); }).length;
		});
		var full = !assigned && used.some(function (n, i) { return n + demand[i] > capacity[i]; });
		var unsupported = !assigned && Object.values(profile.wlans || {}).some(function (w) {
			return w.enabled && ((w.encoding === 'gbk' && !dev.wlan_features?.gbk) ||
				(w.mac_mode && w.mac_mode !== 'off' && !dev.wlan_features?.mac_acl));
		});
		var checkbox = E('input', { 'type': 'checkbox', 'value': id, 'aria-label': apLabel(dev) });
		checkbox.checked = assigned;
		checkbox.disabled = full || unsupported;
		var estimate = box('muted');
		function preview() {
			var change = Number(checkbox.checked) - Number(assigned);
			var summary = [1, 2].map(function (radio, i) {
				var entry = dev.slot_usage?.[radio], target = Math.max(0, used[i] + demand[i] * change);
				var value = (target === used[i] ? '' : used[i] + ' → ') + target + '/' + capacity[i];
				if (entry?.reserved?.length && entry.limit > 0)
					value += ' (' + _('Reserved slots') + ' ' + entry.reserved.join(', ') + ')';
				return (i ? '5 GHz ' : '2.4 GHz ') + value;
			});
			estimate.textContent = _('Slots in use') + ' · ' + summary.join(' · ');
		}
		preview();
		choices.push({ id: id, checkbox: checkbox, assigned: assigned });
		checkbox.addEventListener('change', function () { preview(); update(); });
		return E('label', { 'class': 'tp-choice' }, [
			checkbox, box('stack', [
				box('name', [dev.alias || dev.wtp_name || dev.model || _('Access point')]),
				box('meta', [[dev.source_ip, id].filter(Boolean).join(' · ')]),
				full ? box('problem', [_('Not enough WLAN slots')]) : unsupported ?
					box('problem', [_('This AP does not support the selected WLAN settings')]) : '',
				limit != null ? estimate : ''
			]),
			cards.badge(dev.connected ? _('Online') : _('Offline'), dev.connected ? 'good' : 'neutral')
		]);
	});
	function changes(value) {
		return choices.filter(function (item) {
			return item.checkbox.checked === value && item.assigned !== value;
		}).map(function (item) { return item.id; });
	}
	function update() {
		var add = changes(true), remove = changes(false);
		save.disabled = !add.length && !remove.length;
		info.textContent = _('Add %s · Remove %s').format(add.length, remove.length);
		problem.textContent = '';
	}
	var save = E('button', { 'class': 'btn cbi-button cbi-button-save',
		'click': ui.createHandlerFn(view, function () {
			var add = changes(true), remove = changes(false);
			if (!add.length && !remove.length) return;
			return callMembers(profile.name, add, remove).then(function (res) {
				ensureOk(res, _('Assign failed'));
				if (!res.ok || !Array.isArray(res.members)) throw new Error(_('Assign failed'));
				ui.hideModal();
				var queued = Object.values(res.results || {}).filter(function (v) { return v === 'next_join'; }).length;
				ui.addNotification(null, E('p', {}, [_('AP assignments saved'),
					queued ? ' · ' + _('Apply on next join: %s').format(queued) : '']), 4000);
				return refresh().catch(notifyError);
			}).catch(function (err) { problem.textContent = err.message; });
		})
	}, _('Save and apply'));
	update();
	ui.showModal(_('Manage APs'), [
		E('div', { 'class': 'tpac' }, [
			cards.heading(tr.profile(profile), info),
			box('row',[fleet.button(_('Group bindings'),function () { return bindGroups(profile,devices,refresh); })]),
			box('muted', [_('Only this profile changes. Offline APs will apply it on their next join.')]),
			demand[0] + demand[1] === 0 ? cards.badge(_('All WLANs in this profile are disabled'), 'warn') : '',
			box('choices', rows.length ? rows : [box('empty', [_('No adopted access points')])]),
			problem, box('row tp-modal-actions', [E('button', { 'class': 'btn', 'click': ui.hideModal }, _('Cancel')), save])
		])
	]);
}

// LuCI aliases retain the old address and omit the active tab.
if (typeof location !== 'undefined' && /\/tuning\/?$/.test(location.pathname))
	location.replace(L.url('admin','services','tpac','profiles') + location.search + (location.hash || '#tuning'));

return view.extend({
	load: function () {
		return Promise.all([callProfiles(), callAps(), optimization.load().catch(function (err) { return {error:err.message}; })]);
	},

	render: function (data) {
		var profiles = (data[0] && data[0].profiles) || [];
		var aps = ((data[1] && data[1].devices) || []).filter(function (d) { return d.status === 'adopted'; });
		var viewSelf = this;

		var box = cards.box;
		var counts = [];
		function reloadAPs() {
			return callAps().then(function (data) {
				ensureOk(data, _('Unreachable'));
				aps = data.devices.filter(function (dev) { return dev.status === 'adopted'; });
				counts.forEach(function (refresh) { refresh(); });
			});
		}
		// Pin the built-in card without changing the API order used by the editor.
		var ordered = profiles.slice().sort(function (a, b) {
			return Number(!!b.builtin) - Number(!!a.builtin);
		});
		var root;
		var rows = ordered.map(function (p, index) {
			var wlans = p.wlans || {}, actions = [];
			var assignment = box('row');
			function updateCount() {
				var members = aps.filter(function (dev) { return (dev.profiles || []).includes(p.name); });
				var count = members.length;
				assignment.replaceChildren(cards.badge(_('Assigned APs: %s').format(count), count ? 'good' : 'neutral'));
			}
			if (!p.builtin) {
				counts.push(updateCount);
				updateCount();
			}
			var networks = Object.values(wlans);
			var anyOn = networks.some(function (w) { return w.enabled; });
			var unified = p.dual_mode === 'unified' || (!anyOn && networks.length === 2 &&
				networks[0].band !== networks[1].band && networks[0].ssid === networks[1].ssid &&
				networks[0].vlan === networks[1].vlan && networks[0].hidden === networks[1].hidden);
			var ssids = Object.keys(wlans).slice(0, unified ? 1 : undefined).map(function (slot) {
				var w = wlans[slot];
				var five = w.band && w.band.indexOf('5') === 0;
				return box('row tp-between tp-network', [
					box('row', [
						box('band-label tp-row ' + (five ? 'tp-blue' : 'tp-green'),
							[cards.icon('wifi'), unified ? _('Dual band') : (w.band || '—').replace(/\s*GHz$/, ' GHz')]),
						E('span', {}, [w.ssid || slot])
					]),
					box('row', [w.vlan ? cards.badge('VLAN ' + w.vlan, 'blue') : '', w.hidden ? cards.badge(_('Hidden')) : '',
						w.encoding === 'gbk' ? cards.badge('GBK') : '',
						w.mac_mode === 'allow' ? cards.badge(_('Allow list')) : w.mac_mode === 'deny' ? cards.badge(_('Deny list')) : '',
						anyOn && w.enabled === false ? cards.badge(_('Disabled')) : '',
						p.dual_mode === 'split' ? bandButton(viewSelf, p, w, five ? _('Edit 5 GHz') : _('Edit 2.4 GHz')) : ''])
				]);
			});
			if (p.dual_mode)
				actions.push(E('button', { 'class': 'btn cbi-button',
					'click': function () { editProfile(viewSelf, profiles, p); }
				}, _('Edit profile')));
			actions.push(E('button', { 'class': 'btn cbi-button',
				click: function () { advanced.open(viewSelf, p, aps, ensureOk); }
			}, _('Advanced')));
			actions.push(vlanButton(viewSelf, p, (data[1] || {}).vlan_devices));
			if (!p.builtin) {
				actions.push(E('button', {
					'class': 'btn cbi-button cbi-button-negative',
					'click': ui.createHandlerFn(viewSelf, function () {
						if (!confirm(_('Delete profile %s?').format(tr.profile(p)))) return;
						return callProfileDelete(p.name).then(function (res) {
							ensureOk(res, _('Delete failed'));
							location.reload();
						}).catch(notifyError);
					})
				}, _('Delete')));
			}
			if (!p.builtin && !p.auto_bind) {
				actions.push(E('button', {
					'class': 'btn cbi-button cbi-button-action',
					'click': ui.createHandlerFn(viewSelf, function () {
						return reloadAPs().then(function () {
							manageAPs(viewSelf, p, aps, reloadAPs);
						}).catch(notifyError);
					})
				}, _('Manage APs')));
			}
			var toggle = profileSwitch(p, function () {
				return viewSelf.load().then(function (next) {
					ensureOk(next[0], _('Unreachable'));
					ensureOk(next[1], _('Unreachable'));
					var fresh = viewSelf.render(next);
					root.replaceWith(fresh);
					var current = fresh.querySelectorAll('.tp-power')[index];
					if (current) current.focus({preventScroll:true});
				}).catch(function () { location.reload(); });
			});
			return box('card tp-profile', [
				cards.heading(tr.profile(p), box('row', [
					p.builtin || p.auto_bind ? cards.badge(_('All APs')) : assignment, toggle
				])),
				box('stack', ssids),
				box('row tp-foot', actions)
			]);
		});

		var importArea = E('textarea', { 'style': 'width:100%;min-height:8em', 'placeholder': _('TPAC profiles (JSON)') });

		root = cards.root('profiles', [
			box('row tp-between', [box('title', [_('Wi-Fi profiles')]),
				E('button', { 'class': 'btn cbi-button cbi-button-action',
					'click': function () { editProfile(viewSelf, profiles, null); }
				}, _('New profile'))]),
			box('grid', rows),
			E('details', { 'class': 'tp-card' }, [
				E('summary', {}, [_('Import / export')]),
				E('p', {}, [
					E('button', {
						'class': 'btn cbi-button',
						'click': ui.createHandlerFn(viewSelf, function () {
							return callExport().then(function (data) {
								ensureOk(data, _('Export failed'));
								importArea.value = JSON.stringify(data, null, 2);
							}).catch(notifyError);
						})
					}, _('Export')),
					' ',
					E('button', {
						'class': 'btn cbi-button cbi-button-save',
						'click': ui.createHandlerFn(viewSelf, function () {
							var parsed;
							try { parsed = JSON.parse(importArea.value); }
							catch (e) { return ui.addNotification(null, E('p', _('Invalid JSON')), 3000); }
							return callImport(parsed).then(function (res) {
								ensureOk(res, _('Import failed'));
								location.reload();
							}).catch(notifyError);
						})
					}, _('Import'))
				]),
				importArea
			])
		]);
		if (data[2]) root.append(data[2].error ? box('problem',[data[2].error]) : optimization.render(data[2]));
		// A slot can be reused by other profiles. Never open an ambiguous match.
		if (typeof location !== 'undefined' && location.hash && L.hasViewPermission() === true) {
			var params = new URLSearchParams(location.hash.slice(1));
			var slot = params.get('slot'), ap = aps.find(function (d) {
				return (d.identity || d.base_mac) === params.get('ap');
			});
			if (params.has('new') || (ap && slot)) {
				history.replaceState(history.state, '', location.pathname + location.search);
				if (params.has('new')) editProfile(viewSelf, profiles, null);
				else {
					var matches = profiles.filter(function (profile) {
						var w = (profile.wlans || {})[slot];
						return w && w.enabled && w.ssid === params.get('ssid') &&
							(profile.builtin || profile.auto_bind || (ap.profiles || []).includes(profile.name));
					});
					if (matches.length === 1) advanced.open(viewSelf, matches[0], aps, ensureOk, slot);
				}
			}
		}
		return root;
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
