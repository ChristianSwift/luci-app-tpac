'use strict';
'require view';
'require form';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require uci';

var callDhcpStatus = rpc.declare({ object: 'tpac', method: 'dhcp_status', expect: { } });
var callDhcpSync = rpc.declare({ object: 'tpac', method: 'dhcp_sync', expect: { } });
var callDhcpCleanup = rpc.declare({ object: 'tpac', method: 'dhcp_cleanup', expect: { } });

function ensureOk(res, fallback) {
	if (res && res.ok === false)
		throw new Error(tr.error(res, fallback));
	return res;
}

function notifyError(err) {
	ui.addNotification(null, E('p', {}, document.createTextNode(err.message || String(err))), 5000);
}

return view.extend({
	load: function () {
		return Promise.all([uci.load('tpac'), callDhcpStatus()]);
	},

	render: function (data) {
		var dhcp = data[1] || {};
		var m, s, o;

		m = new form.Map('tpac', _('TPAC settings'));

		s = m.section(form.TypedSection, 'tpac', _('General'));
		s.anonymous = true;

		o = s.option(form.Flag, 'enabled', _('Enable controller'));
		o.rmempty = false;

		o = s.option(form.Value, 'interface', _('Listen interface'));
		o.datatype = 'network';
		o.placeholder = 'br-lan';

		o = s.option(form.Value, 'port', _('CAPWAP UDP port'));
		o.datatype = 'port';
		o.placeholder = '5246';

		s = m.section(form.TypedSection, 'tpac', _('DHCP discovery'));
		s.anonymous = true;
		o = s.option(form.Flag, 'dhcp_assist', _('Advertise controller'));
		o.rmempty = false;

		function assisted(type, key, title) {
			var field = s.option(type, key, title);
			field.depends('dhcp_assist', '1');
			field.retain = true;
			return field;
		}

		o = assisted(form.DynamicList, 'dhcp_network', _('DHCP networks'));
		o.placeholder = 'lan';
		o.validate = function (sid, value) {
			return !value || /^([A-Za-z0-9_]+|@dhcp\[[0-9]+\])$/.test(value) || _('Invalid DHCP network');
		};

		o = assisted(form.Value, 'controller_ip', _('Controller IP'));
		o.datatype = 'ip4addr("nomask")';
		o.placeholder = dhcp.controller_ip || _('auto from interface');

		o = assisted(form.Flag, 'dhcp_scope', _('Only TP-LINK APs'));
		o.enabled = 'tag';
		o.disabled = 'network';
		o.default = 'network';
		o.rmempty = false;
		o.description = _('Match TP-LINK clients requesting option 138.');

		o = s.option(form.Value, 'dhcp_vendor_class', _('Vendor class (option 60)'));
		o.depends({ dhcp_assist: '1', dhcp_scope: 'network' });
		o.retain = true;
		o.placeholder = 'TP-LINK';

		o = s.option(form.Flag, 'dhcp_cleanup', _('Cleanup options on stop'));
		o.rmempty = false;

		s = m.section(form.TypedSection, 'tpac', _('ISAPI'));
		s.anonymous = true;

		o = s.option(form.Value, 'isapi_bind', _('Bind address'));
		o.placeholder = '127.0.0.1';
		o.description = _('Non-loopback bind requires a non-empty API token.');

		o = s.option(form.Value, 'isapi_port', _('HTTP port'));
		o.datatype = 'port';
		o.placeholder = '8746';

		o = s.option(form.Value, 'isapi_token', _('API token'));
		o.password = true;
		o.placeholder = _('empty = no auth (loopback only)');

		var box = cards.box;
		var status = dhcp.ok === false ? cards.badge(tr.error(dhcp, _('DHCP sync failed')), 'bad') :
			!dhcp.dhcp_assist ? cards.badge(_('Disabled')) :
			dhcp.applied ? cards.badge(_('Synced'), 'good') : cards.badge(_('Not synced'), 'warn');
		var dhcpInfo = cards.root('dhcp', [box('row tp-sync', [
			box('row', [status, dhcp.dhcp_assist && dhcp.controller_ip ? box('muted', [
				(dhcp.networks || []).map(function (o) { return o.section; }).join(', ') + ' → ' + dhcp.controller_ip
			]) : '']),
			box('row', [
				E('button', {
					'class': 'btn cbi-button cbi-button-action',
					'click': ui.createHandlerFn(this, function () {
						return callDhcpSync().then(function (res) {
							ensureOk(res, _('DHCP sync failed'));
							location.reload();
						}).catch(notifyError);
					})
				}, _('Sync now')),
				' ',
				E('button', {
					'class': 'btn cbi-button cbi-button-negative',
					'click': ui.createHandlerFn(this, function () {
						if (!confirm(_('Remove TPAC DHCP rules?'))) return;
						return callDhcpCleanup().then(function (res) {
							ensureOk(res, _('DHCP cleanup failed'));
							location.reload();
						}).catch(notifyError);
					})
				}, _('Cleanup now'))
			])
		])]);

		return m.render().then(function (node) {
			var sections = node.querySelectorAll('.cbi-section');
			if (sections.length < 3) return E([], [node, dhcpInfo]);
			sections[1].appendChild(dhcpInfo);
			var api = sections[2], title = api.querySelector('h3');
			var panel = E('details', { 'class': 'tp-api' }, [E('summary', {}, [_('ISAPI')])]);
			api.before(panel);
			if (title) title.remove();
			panel.appendChild(api);
			return node;
		});
	}
});
