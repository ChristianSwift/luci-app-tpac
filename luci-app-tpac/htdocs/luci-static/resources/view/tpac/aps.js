'use strict';
'require view';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';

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

function portPanel(viewSelf, dev, devices) {
	var box = cards.box;
	if (!dev.port_vlan_supported)
		return '';
	var inputs = (dev.port_vlans || [0, 0, 0, 0]).map(cards.vlanField);
	var busy = dev.port_vlan_status === 'pending';
	var disabled = !dev.connected || busy || dev.apply_status !== 'confirmed';
	var status = dev.port_vlan_status ? tr.state(dev.port_vlan_status, 'apply') :
		(dev.port_vlans ? _('Last confirmed') : _('Not configured by TPAC'));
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
	apply.disabled = disabled;
	return box('stack tp-foot', [
		box('row tp-between', [E('strong', {}, [_('LAN port VLANs')]), cards.badge(status,
			dev.port_vlan_status === 'confirmed' ? 'good' : dev.port_vlan_status ? 'warn' : 'neutral')]),
		box('ports', inputs.map(function (field, i) {
			field.disabled = disabled;
			return E('label', { 'class': 'tp-stack' }, ['LAN ' + (i + 1), field]);
		})),
		cards.vlanHelp(devices),
		disabled ? box('muted', [_('Wait for the AP to be online and wireless configuration to finish.')]) :
			box('row', [apply, E('button', { 'class': 'btn cbi-button', 'click': function () {
				inputs.forEach(function (field) { field.value = ''; });
			} }, _('Clear fields'))])
	]);
}

return view.extend({
	load: function () {
		return callAps();
	},

	render: function (data) {
		var devices = (data && data.devices) || [];
		var viewSelf = this;
		var box = cards.box;
		var blocks = [box('row tp-between', [box('title', [_('Access points')]), cards.link('profiles', _('Wi-Fi profiles'))])];

		devices.filter(function (d) { return d.status === 'adopted'; }).forEach(function (dev) {
			var id = idOf(dev);
			var countryInput = E('input', { 'type': 'text', 'value': dev.country || 'CN', 'style': 'width:4em' });
			countryInput.disabled = !!dev.radio_admin_only;
			var pkgInput = E('input', { 'type': 'text', 'placeholder': _('firmware zip name') });
			var updateBox = E('pre', { 'style': 'white-space:pre-wrap' }, '');

			var deviceCard = cards.device(dev, [], [
				portPanel(viewSelf, dev, data.vlan_devices),
				E('details', { 'class': 'tp-foot' }, [
					E('summary', {}, [_('Maintenance')]),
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
				E('details', { 'class': 'tp-foot' }, [
					E('summary', {}, [_('Firmware')]),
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

		return cards.root('aps', blocks);
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
