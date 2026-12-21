'use strict';
'require view';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require poll';
'require dom';

var callClients = rpc.declare({ object: 'tpac', method: 'clients', expect: { } });
var callEvents = rpc.declare({ object: 'tpac', method: 'events', params: ['since'], expect: { } });
var callName = rpc.declare({ object: 'tpac', method: 'client_name', params: ['mac', 'name'], expect: { } });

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
		return Promise.all([callClients(), callEvents(0)]);
	},

	render: function (data) {
		var viewSelf = this;
		var root = cards.root('clients'), box = cards.box;
		var drafts = new Map();

		function paint(payload) {
			var clients = (payload[0] && payload[0].clients) || [];
			var events = (payload[1] && payload[1].events) || [];

			var rows = clients.map(function (c) {
				var input = E('input', { 'type': 'text', 'value': drafts.has(c.mac) ? drafts.get(c.mac) : c.name || '',
					'placeholder': _('friendly name'), 'aria-label': _('Rename') });
				input.addEventListener('input', function () { drafts.set(c.mac, input.value); });
				return cards.section(c.name || c.mac, [
					box('facts tp-client-facts', [
						c.name ? cards.fact(_('MAC'), c.mac) : '',
						cards.fact(_('IP'), box('row', [E('span', {}, [c.ip || '—']),
							c.ip && c.ip_source ? cards.badge(c.ip_source.toUpperCase(), 'blue') : ''])),
						cards.fact(_('SSID'), c.ssid || '—'),
						cards.fact('VLAN', c.vlan == null ? '—' : c.vlan ? String(c.vlan) : _('Untagged')),
						cards.fact(_('AP'), c.ap_alias || c.ap || '—'), cards.fact(_('Signal'), c.rssi != null ? String(c.rssi) : '—')]),
					E('details', { 'class': 'tp-rename' }, [E('summary', {}, [_('Rename')]), box('row', [
						input,
						E('button', {
							'class': 'btn cbi-button cbi-button-save',
							'click': ui.createHandlerFn(viewSelf, function () {
								return callName(c.mac, input.value).then(function (res) {
									ensureOk(res, _('Rename failed'));
									drafts.delete(c.mac);
									return viewSelf.load().then(paint);
								}).catch(notifyError);
							})
						}, _('Save'))
					])])
				]);
			});
			if (!rows.length)
				rows.push(box('card tp-empty', [cards.icon('clients'), payload[0].ok === false ?
					tr.error(payload[0], _('Unreachable')) : _('No connected clients')]));
			dom.content(root, [
				box('row', [box('title', [_('Wi-Fi clients')]), cards.badge(String(clients.length))]),
				box('column', rows),
				cards.heading(_('Recent events')),
				box('card tp-feed', [payload[1].ok === false ? box('empty', [tr.error(payload[1], _('Unreachable'))]) : cards.events(events, 30)])
			]);
		}

		paint(data || [{ clients: [] }, { events: [] }]);

		if (!viewSelf._tpacPolling) {
			viewSelf._tpacPolling = true;
			poll.add(function () {
				if (!root.isConnected || root.contains(document.activeElement) || root.querySelector('details[open]')) return;
				return viewSelf.load().then(function (next) {
					if (!root.contains(document.activeElement) && !root.querySelector('details[open]')) paint(next);
				}).catch(notifyError);
			}, 10);
		}

		return root;
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
