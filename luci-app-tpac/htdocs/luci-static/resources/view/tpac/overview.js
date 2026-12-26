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
var callAdopt = rpc.declare({ object: 'tpac', method: 'adopt', params: ['identity','group','preview'], expect: {} });
var callPreview = rpc.declare({object:'tpac',method:'fleet',params:['action','payload'],expect:{}});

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
			var options = Object.entries(data[1].groups || {});
			var group = options.length ? E('select',{'aria-label':_('AP group')},
				[E('option',{value:''},[_('Automatic or ungrouped')])].concat(options.map(function (g) {
					return E('option',{value:g[0]},[g[1]]);
				}))) : null;
			function submit(selected, token) {
				return (token ? callAdopt(id, selected || '', token) : callAdopt(id)).then(function (res) {
					if (res.ok === false || res.error) throw new Error(tr.error(res, _('Adopt failed')));
					if (token) ui.hideModal();
					// A poll started before adoption may still contain the old candidate.
					return Promise.resolve(loading).then(refresh);
				});
			}
			function inspect(selected) {
				if (!group) return submit('');
				return callPreview('enrollment',{identity:id,group:selected}).then(function (res) {
					if (res.ok === false || res.error || !res.preview) throw new Error(tr.error(res, _('Adopt failed')));
					var error = box('problem');
					ui.showModal(_('Review adoption'),[box('op-modal tpac',[
						cards.heading(dev.model || id,cards.badge(data[1].groups[res.group] || _('Ungrouped'),'blue')),
						box('meta',[id]),box('row',res.profiles.map(function (name) { return cards.badge(name,'neutral'); })),
						box('stack',res.ssids.map(function (wlan) { return box('row tp-between',[
							box('name',[wlan.ssid]),box('meta',[wlan.number === 1 ? '2.4 GHz' : '5 GHz',
								wlan.vlan ? 'VLAN '+wlan.vlan : _('Untagged')])]); })),
						res.first_led != null ? box('row',[_('LED after WLAN confirmation'),cards.badge(res.first_led ? _('On') : _('Off'),'blue')]) : '',
						res.review ? box('muted',[_('Review membership')]) : '',
						Object.keys(res.deferred).length ? box('muted',[_('Review remaining settings in AP groups after adoption.')]) : '',
						Object.keys(res.deferred).some(function (path) { return path.startsWith('radio/'); }) ?
							box('muted',[_('Radio changes require a separate trial.')]) : '',
						error,box('row tp-modal-actions',[
							E('button',{type:'button','class':'btn cbi-button',click:ui.hideModal},[_('Cancel')]),
							E('button',{type:'button','class':'btn cbi-button cbi-button-action',click:ui.createHandlerFn(self,function () {
								return submit(selected,res.preview).catch(function (err) { error.textContent = err.message; });
							})},[_('Adopt')])])
					])]);
				});
			}
			var adopt = E('button', {
				'class':'btn cbi-button cbi-button-action', type:'button', disabled:id ? null : 'disabled',
				click:ui.createHandlerFn(self, function () {
					return inspect(group?.value || '').catch(function (err) { ui.addNotification(null, E('p', {}, [err.message])); });
				})
			}, [_('Adopt')]);
			return box('card tp-row tp-between', [
				box('row', [cards.productImage(dev), box('stack', [box('name', [dev.model || id]),
					box('meta', [[dev.source_ip, dev.model && id].filter(Boolean).join(' · ')])])]),
				box('row', group ? [group,adopt] : [adopt])
			]);
		}

		function paint(payload) {
			var status = payload[0], aps = payload[1], events = payload[2];
			var devices = aps.ok !== false && Array.isArray(aps.devices) ? aps.devices : null;
			var ok = devices && status.ok !== false;
			dom.content(health, [ok ? cards.badge(_('Running'),'good') :
				cards.badge(tr.error(devices ? status : aps, _('Unreachable')), 'bad')]);
			if (aps.task_attention) health.appendChild(cards.link('logs',_('Task needs attention')));
			data = payload;
			count.textContent = status.profiles ?? '—';
			var now = new Date();
			updated.dateTime = now.toISOString();
			updated.textContent = devices ? now.toTimeString().slice(0,8) : '';
			chart.update(devices);
			var found = (devices || []).filter(function (d) { return d.status !== 'adopted'; });
			var key = JSON.stringify(aps.groups) + JSON.stringify(found.map(function (d) { return [d.identity,d.base_mac,d.model,d.source_ip]; }));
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
