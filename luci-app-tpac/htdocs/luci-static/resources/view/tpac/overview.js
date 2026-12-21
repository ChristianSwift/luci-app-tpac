'use strict';
'require view';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require tpac_topology as charts';
'require poll';
'require dom';

var callStatus = rpc.declare({ object: 'tpac', method: 'status', expect: {} });
var callAps = rpc.declare({ object: 'tpac', method: 'aps', expect: {} });
var callEvents = rpc.declare({ object: 'tpac', method: 'events', params: ['history'], expect: {} });
var callAdopt = rpc.declare({ object: 'tpac', method: 'adopt', params: ['identity'], expect: {} });

function unavailable() { return {ok:false}; }

return view.extend({
	load: function () {
		return Promise.all([callStatus().catch(unavailable), callAps().catch(unavailable), callEvents(5).catch(unavailable)]);
	},

	render: function (data) {
		// LuCI caches the navigation tree for the lifetime of each browser tab.
		// Expire only a tree still advertising the retired standalone view.
		if (ui.menu && ui.menu.flushCache) ui.menu.load().then(function (tree) {
			var old = tree?.children?.admin?.children?.services?.children?.tpac?.children?.topology;
			if (old?.action?.path === 'tpac/topology') ui.menu.flushCache();
		}).catch(function () { /* The current view can render without the menu. */ });

		var self = this, box = cards.box, root = cards.root('overview'), chart = charts.attach(null);
		var health = box('row'), profiles = cards.link('profiles', _('Profiles'));
		var count = E('span', {'class':'tp-profile-count'});
		profiles.insertBefore(count,profiles.lastChild);
		var pending = box('column tp-discovery'), feed = box('card tp-feed');
		pending.id = 'tpac-discovery';
		var updated = E('time', {'class':'tp-number'}), loading, stopped = false, lastPending, lastEvents;
		var refreshButton = E('button', {type:'button', 'class':'btn cbi-button tp-refresh',
			click:ui.createHandlerFn(self, refresh)}, [cards.icon('refresh'), _('Refresh')]);

		function refresh() {
			if (loading || stopped) return loading;
			loading = self.load().then(function (payload) {
				if (!stopped && root.isConnected) paint(payload);
			}).finally(function () { loading = null; });
			return loading;
		}

		function candidate(dev) {
			var id = dev.identity || dev.base_mac || '';
			var adopt = E('button', {
				'class':'btn cbi-button cbi-button-action', type:'button', disabled:id ? null : 'disabled',
				click:ui.createHandlerFn(self, function () {
					return callAdopt(id).then(function (res) {
						if (res.ok === false) throw new Error(tr.error(res, _('Adopt failed')));
						// A poll started before adoption may still contain the old candidate.
						return Promise.resolve(loading).then(refresh);
					}).catch(function (err) { ui.addNotification(null, E('p', {}, [err.message])); });
				})
			}, [_('Adopt')]);
			return box('card tp-row tp-between', [
				box('row', [cards.productImage(dev), box('stack', [box('name', [dev.model || id]),
					box('meta', [[dev.source_ip, dev.model && id].filter(Boolean).join(' · ')])])]),
				box('row', [adopt])
			]);
		}

		function paint(payload) {
			var status = payload[0], aps = payload[1], events = payload[2];
			var devices = aps.ok !== false && Array.isArray(aps.devices) ? aps.devices : null;
			var ok = devices && status.ok !== false;
			dom.content(health, [ok ? cards.badge(_('Running'),'good') :
				cards.badge(tr.error(devices ? status : aps, _('Unreachable')), 'bad')]);
			count.textContent = status.profiles ?? '—';
			var now = new Date();
			updated.dateTime = now.toISOString();
			updated.textContent = devices ? now.toTimeString().slice(0,8) : '';
			chart.update(devices);
			var found = (devices || []).filter(function (d) { return d.status !== 'adopted'; });
			var key = JSON.stringify(found.map(function (d) { return [d.identity,d.base_mac,d.model,d.source_ip]; }));
			if (key !== lastPending) {
				dom.content(pending, found.length ? [cards.heading(_('Pending adoption'))].concat(found.map(candidate)) : []);
				lastPending = key;
			}
			key = JSON.stringify(events);
			if (key !== lastEvents) {
				dom.content(feed, [events.ok === false || !Array.isArray(events.events) ?
					box('empty', [tr.error(events, _('Log unavailable'))]) : cards.events(events.events, 5)]);
				lastEvents = key;
			}
		}

		root.append(box('row tp-between tp-header', [
			box('row', [box('title', [_('TPAC Overview')]), health]),
			box('row tp-overview-tools', [profiles,chart.picker,updated,refreshButton])
		]), pending, chart.root, box('column', [cards.heading(_('Recent events'), cards.link('logs', _('View all'))),feed]));
		paint(data);
		function tick() {
			if (!root.isConnected) {
				stopped = true;
				chart.destroy();
				document.removeEventListener('visibilitychange',tick);
				poll.remove(tick);
				return;
			}
			if (!document.hidden) return refresh();
		}
		requestAnimationFrame(function () {
			if (!root.isConnected) { tick(); return; }
			document.addEventListener('visibilitychange',tick);
			poll.add(tick,10);
		});
		return root;
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
