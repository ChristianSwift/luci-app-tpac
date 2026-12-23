'use strict';
'require view';
'require rpc';
'require poll';
'require dom';
'require tpac_ui as cards';
'require tpac_i18n as tr';

var callEvents = rpc.declare({object:'tpac', method:'events', params:['history'], expect:{}});
var pageSize = 25;

return view.extend({
	render: function () {
		var box = cards.box, root = cards.root('logs');
		var zone = typeof Intl !== 'undefined' && Intl.DateTimeFormat().resolvedOptions().timeZone;
		var items = [], page = 0, category = 'all', loading, previous;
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
			['config',_('Configuration events')],['issue',_('Errors and timeouts')]];
		var tabs = options.map(function (opt) {
			var btn = button(opt[1], function () { category = opt[0]; page = 0; paint(); }, 'tp-log-filter');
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
			loading = callEvents(500).then(function (res) {
				if (!res || res.ok === false || !Array.isArray(res.events))
					throw new Error(tr.error(res || {}, _('Log unavailable')));
				notice.textContent = '';
				var key = JSON.stringify(res.events);
				if (key === previous) return;
				items = res.events.slice().reverse().map(cards.eventInfo);
				paint();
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
			if (!document.hidden && !page) return update();
		}
		requestAnimationFrame(function () { if (root.isConnected) poll.add(tick, 15); });
		return root;
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
