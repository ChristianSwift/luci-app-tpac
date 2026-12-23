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
		header.querySelector('.tp-ap-summary').replaceChildren(
			box('row tp-ap-clients',[cards.icon('clients'),_('Clients'),E('strong',{},[dev.connected ? String((dev.stations || []).length) : '—'])]),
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

function apCard(viewSelf, dev, actions) {
	var box = cards.box, choices = [], id = 'panel-' + encodeURIComponent(idOf(dev));
	var ports = actions[0], maintenance = actions[1], country = actions[2], firmware = actions[3];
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
	section(_('Wireless networks'),'wifi',[cards.networks(dev)]);
	if (ports) {
		section(_('LAN ports'),'ethernet',[ports]);
		choices[1].tab.append(warning);
	}
	var rf = radios.panel(dev);
	section(_('Radio management'),'scan',[rf]);
	var radioWarning = E('span',{'class':'tp-alert-dot',title:_('Check radio reports')},['!']);
	choices[choices.length-1].tab.append(radioWarning);
	section(_('Maintenance'),'settings',[
		box('row tp-equipment',[cards.fact(_('Hardware'),dev.hardware || '—'),cards.fact(_('Indicator light'),tr.state(dev.led))]),
		country,maintenance
	]);
	section(_('Firmware'),'server',[cards.fact(_('Firmware'),dev.firmware || '—'),firmware]);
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
	card.refresh = function (latest) {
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
		choices[0].panel.replaceChildren(cards.networks(dev));
		card.querySelector('.tp-equipment').replaceChildren(cards.fact(_('Hardware'),dev.hardware || '—'),
			cards.fact(_('Indicator light'),tr.state(dev.led)));
		if (ports) ports.refresh();
		rf.refresh();
	};
	return card;
}

function portPanel(viewSelf, dev, devices) {
	var box = cards.box;
	if (!dev.port_vlan_supported)
		return '';
	var inputs = (dev.port_vlans || [0, 0, 0, 0]).map(cards.vlanField);
	var dirty = false;
	inputs.forEach(function (field) { field.addEventListener('input',function () { dirty = true; }); });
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
	var buttons = box('row', [apply, E('button', { 'class': 'btn cbi-button', 'click': function () {
		dirty = true;
		inputs.forEach(function (field) { field.value = ''; });
	} }, _('Clear fields'))]);
	var editor = box('stack tp-port-editor', [
		box('row tp-between', [E('strong', {}, [_('LAN port VLANs')]), state]),
		box('ports', inputs.map(function (field, i) {
			return E('label', { 'class': 'tp-stack' }, [box('row tp-jack', [cards.icon('ethernet'), 'LAN ' + (i + 1)]), field]);
		})),
		cards.vlanHelp(devices),hint,buttons
	]);
	editor.refresh = function () {
		var disabled = !dev.connected || dev.port_vlan_status === 'pending' || dev.apply_status !== 'confirmed';
		var label = dev.port_vlan_status ? tr.state(dev.port_vlan_status, 'apply') :
			(dev.port_vlans ? _('Last confirmed') : _('Not configured by TPAC'));
		state.replaceChildren(cards.badge(label, cards.tone(dev.port_vlan_status)));
		hint.hidden = !disabled;
		buttons.hidden = disabled;
		inputs.forEach(function (field,i) {
			field.disabled = disabled;
			if (!dirty && field !== document.activeElement) field.value = (dev.port_vlans || [])[i] || '';
		});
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
		var blocks = [box('row tp-between', [box('title', [_('Access points')]), cards.link('profiles', _('Wi-Fi profiles'))])];

		devices.filter(function (d) { return d.status === 'adopted'; }).forEach(function (dev) {
			var id = idOf(dev);
			var countryInput = E('input', { 'type': 'text', 'value': dev.country || 'CN', 'style': 'width:4em' });
			countryInput.disabled = !!dev.radio_admin_only;
			var pkgInput = E('input', { 'type': 'text', 'placeholder': _('firmware zip name') });
			var updateBox = E('pre', { 'style': 'white-space:pre-wrap' }, '');

			var deviceCard = apCard(viewSelf, dev, [
				portPanel(viewSelf, dev, data.vlan_devices),
				box('stack tp-ap-tools', [
					box('row', [
						E('button', {
							'class': 'btn cbi-button',
							'click': ui.createHandlerFn(viewSelf, function () {
								return callLed(id, true).then(function (res) {
									ensureOk(res, _('LED request failed'));
									ui.addNotification(null, E('p', _('LED on requested')), 3000);
								}).catch(notifyError);
							})
						}, _('LED on')),
						' ',
						E('button', {
							'class': 'btn cbi-button',
							'click': ui.createHandlerFn(viewSelf, function () {
								return callLed(id, false).then(function (res) {
									ensureOk(res, _('LED request failed'));
									ui.addNotification(null, E('p', _('LED off requested')), 3000);
								}).catch(notifyError);
							})
						}, _('LED off')),
						' ',
						E('button', {
							'class': 'btn cbi-button cbi-button-action',
							'click': ui.createHandlerFn(viewSelf, function () {
								if (!confirm(_('Reboot access point %s?').format(id))) return;
								return callReboot(id).then(function (res) {
									ensureOk(res, _('Reboot failed'));
									ui.addNotification(null, E('p', _('Reboot requested')), 3000);
								}).catch(notifyError);
							})
						}, _('Reboot')),
						' ',
						E('button', {
							'class': 'btn cbi-button cbi-button-negative',
							'click': ui.createHandlerFn(viewSelf, function () {
								if (!confirm(_('Factory reset %s?').format(id)))
									return;
								return callFactory(id).then(function (res) {
									ensureOk(res, _('Factory reset failed'));
									ui.addNotification(null, E('p', _('Factory reset requested')), 3000);
								}).catch(notifyError);
							})
						}, _('Factory reset')),
						E('button', {
							'class': 'btn cbi-button cbi-button-negative',
							'disabled': id ? null : 'disabled',
							'click': ui.createHandlerFn(viewSelf, function () {
								if (!confirm(_('Forget access point %s?').format(id))) return;
								return callForget(id).then(function (res) {
									ensureOk(res, _('Forget failed'));
									byId.delete(id);
									deviceCard.remove();
									if (!byId.size) root.append(box('card tp-empty', [cards.icon('ap'), _('No adopted access points')]));
								}).catch(notifyError);
							})
						}, _('Forget')),
					])
				]),
				dev.radio_admin_only ? '' : box('row', [
					cards.fact(_('Country'), dev.country || '—'),
					countryInput,
					' ',
					E('button', {
						'class': 'btn cbi-button',
						'disabled': dev.radio_admin_only ? 'disabled' : null,
						'click': ui.createHandlerFn(viewSelf, function () {
							return callCountry(id, countryInput.value.trim()).then(function (res) {
								ensureOk(res, _('Set country failed'));
								ui.addNotification(null, E('p', _('Country updated')), 3000);
							}).catch(notifyError);
						})
					}, _('Set country'))
				]),
				box('stack tp-ap-tools', [
					box('row', [
					E('button', {
						'class': 'btn cbi-button',
						'click': ui.createHandlerFn(viewSelf, function () {
							return callCheck(id).then(function (res) {
								ensureOk(res, _('Firmware check failed'));
								updateBox.textContent = tr.firmware(res);
							}).catch(notifyError);
						})
					}, _('Check firmware')),
					' ',
					pkgInput,
					' ',
					E('button', {
						'class': 'btn cbi-button cbi-button-save',
						'click': ui.createHandlerFn(viewSelf, function () {
							return callUpgrade(id, pkgInput.value.trim(), '').then(function (res) {
								ensureOk(res, _('Upgrade failed'));
								updateBox.textContent = tr.firmware(res);
							}).catch(notifyError);
						})
					}, _('Upgrade'))
					]),
					updateBox
				])
			]);
			deviceCard.id = 'ap-' + encodeURIComponent(id);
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
					if (card && latest.status === 'adopted') card.refresh(latest);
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
