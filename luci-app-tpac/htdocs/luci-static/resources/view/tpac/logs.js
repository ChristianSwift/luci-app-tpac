'use strict';
'require view';
'require tpac_tasks as taskPanels';
'require rpc';
'require poll';
'require dom';
'require tpac_ui as cards';
'require tpac_i18n as tr';

var callEvents = rpc.declare({object:'tpac', method:'events', params:['history'], expect:{}});
var pageSize = 25;

// LuCI aliases retain the old address and omit the active tab.
if (typeof location !== 'undefined' && /\/jobs\/?$/.test(location.pathname))
	location.replace(L.url('admin','services','tpac','logs') + location.search + (location.hash || '#tasks'));

return view.extend({
	render: function () {
		var box = cards.box, root = cards.root('logs');
		var zone = typeof Intl !== 'undefined' && Intl.DateTimeFormat().resolvedOptions().timeZone;
		var items = [], page = 0, category = 'all', loading, previous;
		var focus = location.hash.slice(1), active = false, last = 0;
		if (focus === 'tasks' || /^[a-f0-9]{32}$/.test(focus)) category = 'tasks';
		var list = box('log-list', []), count = box('log-count tp-muted', []);
		var notice = E('div', {role:'status', 'class':'tp-log-notice'}, [_('Loading…')]);
		var filters = box('row tp-log-filters', []);
		var search = E('input', {type:'search', maxlength:128, 'class':'tp-log-search',
			placeholder:_('Search events, AP, SSID or MAC'), 'aria-label':_('Search events, AP, SSID or MAC'),
			input:function () { page = 0; paint(); }});
		var target = new URLSearchParams(location.hash.slice(1)).get('client');
		if (target) { search.value = target.slice(0,128); category = 'client'; }
		var ap = new URLSearchParams(location.hash.slice(1)).get('ap');
		if (ap) search.value = ap.slice(0,128);
		function button(label, fn, cls, contents) {
			return E('button', {type:'button', 'class':cls || 'btn cbi-button', click:fn,
				'aria-label':label, title:label}, contents || [label]);
		}
		var refresh = button(_('Refresh'), update, 'btn cbi-button tp-refresh', [cards.icon('refresh'), _('Refresh')]);
		function turn(delta) {
			page += delta;
			paint();
			filters.scrollIntoView({block:'start'});
		}
		var back = button(_('Previous page'), function () { turn(-1); }, null, [cards.icon('left')]);
		var next = button(_('Next page'), function () { turn(1); }, null, [cards.icon('arrow')]);
		var counter = box('number', []), pager = box('row tp-log-pager', [back, counter, next]);
		var options = [['all',_('All events')],['client',_('Client events')],['ap',_('AP events')],
			['config',_('Configuration events')],['tasks',_('Task history')],['issue',_('Errors and timeouts')]];
		var tabs = options.map(function (opt) {
			var btn = button(opt[1], function () { category = opt[0]; page = 0; focus = '';
				history.replaceState(history.state,'',location.pathname+location.search+(category === 'tasks' ? '#tasks' : ''));
				paint(); }, 'tp-log-filter');
			filters.appendChild(btn);
			return btn;
		});

		function paint() {
			var query = search.value.trim().toLowerCase();
			var matched = items.filter(function (it) {
				return (category === 'all' || (category === 'issue' ? it.issue : it.category === category))
					&& (!query || it.search.indexOf(query) >= 0);
			});
			var pages = Math.max(1, Math.ceil(matched.length/pageSize));
			page = Math.max(0, Math.min(page, pages-1));
			tabs.forEach(function (btn,i) { btn.setAttribute('aria-pressed', String(options[i][0] === category)); });
			count.textContent = String(matched.length) + (zone ? ' · ' + zone : '');
			counter.textContent = (page+1) + ' / ' + pages;
			pager.hidden = pages < 2;
			back.disabled = page === 0;
			next.disabled = page === pages-1;
			dom.content(list, [matched.length ? cards.eventRows(matched.slice(page*pageSize,(page+1)*pageSize)) :
				box('empty', [cards.icon('pulse'), items.length ? _('No matching events') : _('No events')])]);
		}

		function update() {
			if (loading) return loading;
			refresh.disabled = true;
			loading = Promise.all([callEvents(500).catch(function () { return null; }),
				taskPanels.load().catch(function () { return null; })]).then(function (results) {
				var res = results[0], data = results[1];
				var events = res && res.ok !== false && Array.isArray(res.events) ? res.events : null;
				notice.textContent = [events ? '' : _('Log unavailable'),data ? '' : _('Task history')+' · '+_('Request failed')].filter(Boolean).join(' · ');
				var key = JSON.stringify([events,data && [data.jobs,data.audit,data.revision,data.devices.map(function (d) {
					return [d.identity,d.name,d.blocked];
				})]]);
				if (key === previous) return;
				var jobs = data ? taskPanels.records(data,update) : [];
				active = jobs.some(function (row) { return row.active; });
				var known = new Set(jobs.map(function (row) { return row.task; }).filter(Boolean));
				items = jobs.concat((events || []).slice().reverse().filter(function (ev) {
					return ev.event !== 'fleet_job' || !known.has(ev.data?.job);
				}).map(function (ev) {
					var row = cards.eventInfo(ev);
					row.timestamp = ev.timestamp || 0;
					if (ev.event === 'fleet_job') row.category = 'tasks';
					return row;
				})).sort(function (a,b) { return Number(!!b.active)-Number(!!a.active) || b.timestamp-a.timestamp; });
				var selected = focus && jobs.find(function (row) { return row.task === focus; });
				if (selected) {
					page = Math.floor(items.filter(function (row) { return row.category === 'tasks'; }).indexOf(selected)/pageSize);
					focus = '';
				}
				paint();
				if (selected && !selected.active) selected.open();
				previous = key;
			}).catch(function (err) {
				notice.textContent = err.message || _('Log unavailable');
			}).finally(function () { refresh.disabled = false; loading = null; });
			return loading;
		}

		dom.content(root, [
			box('row tp-between', [box('row', [box('title', [_('Event log')]),count]), refresh]),
			box('card tp-feed tp-log-card', [
				box('row tp-between tp-log-toolbar', [filters, search]), notice, list, pager
			])
		]);
		pager.hidden = true;
		paint();
		update();
		function tick() {
			if (!root.isConnected) { poll.remove(tick); return; }
			if (document.hidden || page || performance.now() < last) return;
			last = performance.now() + (active ? 1500 : 14000);
			return update();
		}
		requestAnimationFrame(function () { if (root.isConnected) poll.add(tick, 2); });
		return root;
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
