'use strict';
'require view';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require poll';
'require dom';

var callStatus = rpc.declare({ object: 'tpac', method: 'status', expect: {} });
var callDiscovery = rpc.declare({ object: 'tpac', method: 'discovery', expect: {} });
var callAps = rpc.declare({ object: 'tpac', method: 'aps', expect: {} });
var callEvents = rpc.declare({ object: 'tpac', method: 'events', params: ['history'], expect: {} });
var callClients = rpc.declare({ object: 'tpac', method: 'clients', expect: {} });
var callAdopt = rpc.declare({ object: 'tpac', method: 'adopt', params: ['identity'], expect: {} });
var callForget = rpc.declare({ object: 'tpac', method: 'forget', params: ['identity'], expect: {} });

function metric(icon, color, title, value, target) {
	return E(target ? 'a' : 'div', { 'class': 'tp-card tp-metric', 'href': !target || target[0] === '#' ? target : L.url('admin', 'services', 'tpac', target) }, [
		cards.box('tile tp-' + color, [cards.icon(icon)]),
		cards.box('stack', [cards.box('muted', [title]), cards.box('count', value)]),
		target ? cards.icon('arrow') : ''
	]);
}

return view.extend({
	load: function () {
		return Promise.all([callStatus(), callDiscovery(), callAps(), callEvents(5), callClients()]);
	},

	render: function (data) {
		var self = this, box = cards.box, root = cards.root('overview');
		var body = box('stack tp-body'), health = box('row');
		var seq = 0;
		function refresh() {
			var ticket = ++seq;
			return self.load().then(function (payload) {
				if (ticket === seq) paint(payload);
			}).catch(function () {
				if (ticket === seq) dom.content(health, [cards.badge(_('Unreachable'), 'bad')]);
			});
		}
		function action(dev, adopt) {
			var id = dev.identity || dev.base_mac || '';
			return E('button', {
				'class': 'btn cbi-button ' + (adopt ? 'cbi-button-action' : 'tp-forget'),
				'disabled': id ? null : 'disabled',
				'click': ui.createHandlerFn(self, function () {
					if (!adopt && !confirm(_('Forget access point %s?').format(id))) return;
					return (adopt ? callAdopt(id) : callForget(id)).then(function (res) {
						if (res.ok === false) throw new Error(tr.error(res, adopt ? _('Adopt failed') : _('Forget failed')));
						return refresh();
					}).catch(function (err) { ui.addNotification(null, E('p', {}, [err.message])); });
				})
			}, [adopt ? _('Adopt') : _('Forget')]);
		}
		dom.content(root, [
			box('row tp-between tp-header', [
				box('row', [box('title', [_('TPAC Overview')]), health]),
				box('row', [E('button', { 'class': 'btn cbi-button tp-refresh', 'click': ui.createHandlerFn(self, refresh) },
					[cards.icon('refresh'), _('Refresh')])])
			]), body
		]);

		function paint(payload) {
			var status = payload[0], pending = (payload[1].devices || []).filter(function (d) { return d.status !== 'adopted'; });
			var aps = (payload[2].devices || []).filter(function (d) { return d.status === 'adopted'; });
			var error = payload.find(function (r) { return r.ok === false; });
			var items = pending.map(function (dev) {
				return box('card tp-row tp-between', [
					box('row', [cards.productImage(dev), box('stack', [box('name', [dev.model || dev.identity]), box('meta', [[dev.source_ip, dev.model && (dev.identity || dev.base_mac)].filter(Boolean).join(' · ')])])]),
					box('row', [action(dev, true)])
				]);
			});
			var list = aps.map(function (d) { return cards.device(d, [action(d, false), cards.link('aps', _('Manage'))]); });
			dom.content(health, [error ? cards.badge(tr.error(error, _('Unreachable')), 'bad') : cards.badge(_('Running'), 'good')]);
			dom.content(body, [
				box('metrics', [
					metric('ap', 'lime', _('Online access points'), [status.connected ?? '—', E('small', {}, [' / ' + (status.adopted ?? '—')])], 'aps'),
					metric('clients', 'blue', _('Clients'), [payload[4].clients ? payload[4].clients.length : '—'], 'clients'),
					metric('wifi', 'green', _('Profiles'), [status.profiles ?? '—'], 'profiles'),
					metric('scan', pending.length ? 'warn' : 'neutral', _('Pending adoption'), [payload[1].devices ? pending.length : '—'], pending.length ? '#tpac-discovery' : null)
				]),
				items.length ? E('div', { id: 'tpac-discovery', 'class': 'tp-column' }, [cards.heading(_('Pending adoption'))].concat(items)) : '',
				box('layout', [
					box('column', [cards.heading(_('Adopted access points'), cards.link('profiles', _('Wi-Fi profiles')))].concat(list.length ? list :
						[box('card tp-empty', [cards.icon('ap'), _('No adopted access points')])])),
					box('column', [cards.heading(_('Recent events'), cards.link('logs', _('View all'))),
						box('card tp-feed', [payload[3].ok === false ? box('empty', [tr.error(payload[3], _('Log unavailable'))]) : cards.events(payload[3].events || [], 5)])])
				])
			]);
		}
		paint(data);
		poll.add(function () {
			if (root.isConnected && !body.contains(document.activeElement)) return refresh();
		}, 15);
		return root;
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
