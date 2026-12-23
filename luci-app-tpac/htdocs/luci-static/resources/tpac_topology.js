'use strict';
'require baseclass';
'require rpc';
'require poll';
'require dom';
'require tpac_ui as cards';
'require tpac_counts as stats';
'require tpac_i18n as tr';

var query = rpc.declare({object:'tpac', method:'aps', expect:{}});
var air = ['2.4 GHz','5 GHz',_('Unreported')];
var grades = [_('Excellent'), _('Good'), _('Fair'), _('Weak'), _('Unreported')];
var ranges = ['≥ −55', '−67 … −56', '−75 … −68', '< −75', '—'];
var colors = ['low','high','unknown'];
function el(cls, children, tag, attrs) {
	return E(tag || 'div', Object.assign({'class':'td-' + cls}, attrs || {}), children);
}
function text(cls, value) { return el(cls, [String(value)], 'span'); }
function btn(cls, body, action, title) {
	return el(cls, body, 'button', {type:'button',click:action,title:title,'aria-label':title});
}
function go(page, label, id) {
	return el('go', [label,cards.icon('arrow')], 'a', {
		href:L.url('admin','services','tpac',page) + (id ? '#ap-' + encodeURIComponent(id) : '')
	});
}
function head(icon, label, end) {
	return el('head', [el('title',[cards.icon(icon), label]), end || '']);
}
function state(a) {
	return !a.online ? _('Offline') : a.problem ? _('Configuration error') :
		a.syncing ? _('Applying settings') : _('Online');
}
function tone(a) { return !a.online ? 'off' : a.problem || a.syncing ? 'warn' : 'on'; }
function dot(c) { return el('dot td-' + c, [], 'i', {'aria-hidden':'true'}); }
function photo(ap) {
	var img = cards.productImage(ap);
	img.querySelector('img').loading = 'eager';
	return img;
}
function linkWires(map) {
	var ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
	svg.setAttribute('class','td-wires');
	svg.setAttribute('aria-hidden','true');
	map.prepend(svg);
	var previous;
	function draw() {
		if (!map.isConnected || !map.clientWidth) return;
		var base = map.getBoundingClientRect(), hub = map.querySelector('.td-hub').getBoundingClientRect();
		var paths = [];
		function wire(x1,y1,x2,y2,level,vertical) {
			var x = (x1+x2)/2, y = (y1+y2)/2;
			var curve = vertical ? [x1,y,x2,y] : [x,y1,x,y2];
			paths.push(['M'+x1+' '+y1+' C'+curve.join(' ')+' '+x2+' '+y2,level]);
		}
		map.querySelectorAll('.td-branch').forEach(function (row) {
			var card = row.querySelector('.td-ap').getBoundingClientRect(), level = row.dataset.tone;
			var cy = card.top + card.height/2 - base.top;
			if (hub.bottom < card.top && hub.right > card.left && row.previousElementSibling) {
				var prev = row.previousElementSibling.getBoundingClientRect();
				wire(card.left+card.width/2-base.left,prev.bottom-base.top,card.left+card.width/2-base.left,card.top-base.top,level,true);
			}
			else if (hub.bottom < card.top && hub.right > card.left)
				wire(hub.left+hub.width/2-base.left,hub.bottom-base.top,card.left+card.width/2-base.left,card.top-base.top,level,true);
			else
				wire(hub.right-base.left,hub.top+hub.height/2-base.top,card.left-base.left,cy,level);
			row.querySelectorAll('.td-radio').forEach(function (chip) {
				var r = chip.getBoundingClientRect();
				if (r.top >= card.bottom)
					wire(card.left+card.width/2-base.left,card.bottom-base.top,r.left+r.width/2-base.left,r.top-base.top,level === 'on' ? chip.dataset.color : level,true);
				else if (r.left >= card.right)
					wire(card.right-base.left,cy,r.left-base.left,r.top+r.height/2-base.top,level === 'on' ? chip.dataset.color : level);
			});
		});
		var key = JSON.stringify(paths);
		if (key === previous) return;
		previous = key;
		svg.replaceChildren();
		paths.forEach(function (pair) {
			var path = document.createElementNS(ns,'path');
			path.setAttribute('d',pair[0]);
			path.setAttribute('class','td-' + pair[1]);
			svg.append(path);
			if (pair[1] !== 'off') {
				var mover = path.cloneNode();
				mover.classList.add('td-flow');
				svg.append(mover);
			}
		});
	}
	var resize = new ResizeObserver(draw);
	resize.observe(map);
	map.querySelectorAll('.td-branch,.td-hub,.td-ap').forEach(function (n) { resize.observe(n); });
	return function () { resize.disconnect(); };
}

function topology(data, selected, embedded) {
	var online = data.aps.filter(function (a) { return a.online; }).length;
	var summary = el('inline', [dot(online ? 'on':'off'),text('muted',_('%d of %d online').format(online,data.aps.length))]);
	var title = head('pulse',_('Wireless topology'),embedded ? summary :
		el('go',[summary,cards.icon('arrow')],'a',{href:L.url('admin','services','tpac','aps')}));
	if (!data.aps.length) return el('top',[title,el('empty',[_('No adopted access points'),embedded ? go('overview',_('Pending adoption')) : ''])]);
	var hub = el('hub', [el('source',[cards.icon('server')]),el('info',[text('strong','TPAC'),text('sub','OpenWrt')])]);
	var branches = data.aps.map(function (a) {
		var radios = air.slice(0,2).map(function (label,i) {
			var extra = a.unlisted?.[i], active = a.online && (a.radios[i] || a.counts.bands[i] || extra);
			var line = el('frequency',[dot(active ? colors[i] : 'off'),text('freq',label),
				el('inline',[embedded ? '' : cards.icon('clients'),text('num',active ? String(a.counts.bands[i])+(extra ? '*' : '') : '—')])]);
			var names = embedded ? [] : a.networks[i].map(function (net) {
				return el('ssid',[text('network',net.ssid),net.vlan ? cards.vlanBadge(net.vlan) : '']);
			});
			return el('radio',[line].concat(names), 'div', {
				'data-color':active ? colors[i] : 'off',
				title:extra ? _('AP client count %s · Listed clients %s').format(a.counts.bands[i]+extra,a.counts.bands[i]) :
					active ? _('Wireless clients') : _('Offline or unassigned')
			});
		});
		var card = el('ap', [photo(a),el('info',[
			text('strong',a.alias || a.model || a.id),text('sub',a.ip || a.id),
			el('status',[el('inline',[dot(tone(a)),state(a)]),
				a.online && a.delivery && !a.syncing && !a.problem ? text('delivery',tr.state(a.delivery,'apply')) : '',
				go('aps',_('Manage'),a.id)])
		])]);
		return el('branch',[card,el('radios',radios)],'div',{'data-tone':tone(a),'data-selected':selected === a.id ? 'yes':'no'});
	});
	var map = el('map',[hub,el('branches',branches)]);
	var gap = data.aps.some(function (a) { return a.unlisted?.some(Boolean); });
	return el('top',[title,el('viewport',[map]),gap ? text('unlisted','* '+_('AP client count pending verification')) : '']);
}

function distribution(c, embedded) {
	var from = 0, stops = [], labels = [];
	c.bands.forEach(function (n,i) {
		if (i === 2 && !n) return;
		var to = from + (c.total ? n/c.total*100 : 0);
		if (n) stops.push('var(--td-'+colors[i]+') '+from+'% '+to+'%');
		labels.push(el('key',[dot(colors[i]),text('freq',air[i]),text('num',n),text('pct',c.total ? Math.round(n/c.total*100)+'%' : '—')]));
		from = to;
	});
	var donut = el('donut',[el('core',[text('total',c.total),text('muted',_('Clients'))])]);
	if (stops.length) donut.style.background = 'conic-gradient('+stops.join(',')+')';
	return el('chart',[head('wifi',_('Band distribution'),embedded ? null : go('clients',_('Clients'))),el('dist',[donut,el('keys',labels)])]);
}

function signals(c) {
	var rows = [];
	c.signal.forEach(function (n,i) {
		if (i === 4 && !n) return;
		var bar = el('fill td-'+['ok','high','warn','bad','unknown'][i],[]);
		bar.style.width = (c.total ? n/c.total*100 : 0)+'%';
		rows.push(el('grade',[text('label',grades[i]),el('track',[bar]),text('num',n),text('range',ranges[i])]));
	});
	return el('chart',[head('pulse',_('Signal quality'),text('sub','dBm')),el('grades',rows)]);
}

function loadChart(data, selected, choose) {
	var list = data.aps.slice().sort(function (a,b) {return Number(b.online)-Number(a.online) || b.counts.total-a.counts.total;});
	var peak = Math.max(1,...list.map(function (a) {return a.counts.total;}));
	var rows = list.map(function (a) {
		var bars = a.counts.bands.map(function (n,i) {
			var part = el('fill td-'+colors[i],[]);
			part.style.width = n/peak*100+'%';
			return part;
		});
		var id = a.ip || a.id, title = _('Filter by AP') + ' · ' + (a.alias || id);
		var item = btn('loadrow',[
			photo(a),
			el('loadinfo',[
				el('inline',[dot(tone(a)),text('strong',a.alias || a.model || id)]),
				text('sub',a.alias || a.model ? id : state(a)),
				el('track',bars)
			]),
			text('num',a.online ? a.counts.total : '—')],
			function () { choose(selected === a.id ? '' : a.id); }, title);
		item.setAttribute('aria-pressed',String(selected === a.id));
		item.dataset.ap = a.id;
		item.dataset.tone = tone(a);
		return item;
	});
	return el('chart',[head('ap',_('AP load'),text('muted',_('Clients'))),
		rows.length ? el('loads',rows) : text('muted',_('No adopted access points'))]);
}

// Counts originate from the same deduplicated, online snapshot as the AP list.
function deviceCharts(groups) {
	var types = {phone:_('Phone'), tablet:_('Tablet'), computer:_('Computer'), network:_('Network device'),
		nas:'NAS', iot:_('Smart home'), media:_('Media device'), printer:_('Printer'), other:_('Other')};
	var palette = ['var(--td-low)','var(--td-high)','#9a77cd','#db974e','#458b9c','#df7382'];
	var total = groups.brand.reduce(function (n,g) { return n + g.count; },0);
	function link(key,label,n,children) {
		return el('category',children.concat(text('num',n)),'a',{
			href:L.url('admin','services','tpac','clients') + '#' + key + '=' + encodeURIComponent(label)
		});
	}
	var stops = [], from = 0;
	var brands = groups.brand.map(function (g,i) {
		var color = g.label ? palette[i%palette.length] : 'var(--td-unknown)';
		var mark = dot('unknown'), to = from + 100*g.count/Math.max(total,1);
		mark.style.background = color;
		stops.push(color+' '+from+'% '+to+'%');
		from = to;
		return link('brand',g.label,g.count,[mark,text('label',g.label || _('Unknown'))]);
	});
	var ring = el('donut',[el('core',[text('total',total),text('muted',_('Online'))])]);
	if (stops.length) ring.style.background = 'conic-gradient('+stops.join(',')+')';
	var byType = groups.type.map(function (g) {
		var bar = el('fill td-low',[]);
		bar.style.width = 100*g.count/Math.max(total,1) + '%';
		return link('type',g.label,g.count,[text('label',types[g.label] || _('Unknown')),el('track',[bar])]);
	});
	var counts = ['phone','computer','iot'].map(function (k) {
		var row = groups.type.find(function (g) { return g.label === k; });
		return link('type',k,row ? row.count : 0,[cards.icon(k === 'iot' ? 'wifi' : 'clients'),text('label',types[k])]);
	});
	return [
		el('chart',[head('clients',_('Brands')),el('dist',[ring,el('categories',brands.length ? brands : [_('No connected clients')])])]),
		el('chart',[head('pulse',_('Device types')),el('categories td-kind',byType.length ? byType : [_('No connected clients')])]),
		el('chart',[head('wifi',_('Online devices'),go('clients',_('Clients'))),el('categories td-totals',counts)])
	];
}

function attach(tile) {
	if (!document.getElementById('tpac-charts-style'))
		document.head.appendChild(E('link',{id:'tpac-charts-style',rel:'stylesheet',href:L.resource('tpac_topology.css')+'?v=020.1'}));
	var root = cards.root(tile ? 'embedded' : 'topology');
	root.classList.add('td-root');
	var selected = '', current, previous, fetching, dispose, summary = false;
	var layout = 'full', gridObserver, deviceMode = false, switcher;
	// Vantage writes --w on the tile when the user resizes it. It also
	// updates position and height in the same style attribute.
	function syncLayout() {
		var span = Number(tile.style.getPropertyValue('--w'));
		var next = span === 1 ? 'map' : span === 2 || span === 3 ? 'signal' : 'full';
		if (next === layout) return;
		layout = next;
		if (current && previous != null) paint();
	}
	var tools = el('tools',[]), content = el('content',[]), notice = el('notice',[],'div',{'role':'status'});

	var attention;
	var picker = E('select',{'aria-label':_('Filter by AP'),'class':'td-select',change:function () { choose(this.value); }});
	if (tile) {
		switcher = btn('toggle',[_('Device distribution')],function () {
			deviceMode = !deviceMode;
			paint();
		},_('Device distribution'));
		switcher.hidden = true;
		var toggle = btn('toggle',[_('Summary')],function () {
			summary = !summary;
			tile.classList.toggle('td-rich',!summary);
			content.hidden = summary;
			picker.hidden = summary || !current || !current.aps.length || (deviceMode && layout === 'full');
			switcher.hidden = summary || layout !== 'full' || !current || !current.distribution;
			toggle.textContent = summary ? _('Charts') : _('Summary');
			toggle.setAttribute('aria-label',toggle.textContent);
			toggle.title = toggle.textContent;
			if (!summary) refresh();
		},_('Summary'));
		attention = go('jobs',_('Task needs attention'));
		attention.hidden = true;
		tools.append(picker,switcher,toggle,attention,go('overview',_('Expand')));
		root.append(tools);
		root.hidden = true;
		tile.append(root);
	}
	root.append(notice,content);
	picker.hidden = true;
	function choose(id) {
		if (!current) return;
		selected = id;
		picker.value = id;
		paint();
	}
	function paint() {
		var focus = root.contains(document.activeElement) && document.activeElement.dataset.ap;
		var filtered = current.aps.find(function (a) { return a.id === selected; });
		if (!filtered) selected = '';
		if (dispose) dispose();
		var options = [E('option',{value:''},[_('All APs')])].concat(current.aps.map(function (a) {
			return E('option',{value:a.id},[a.alias || a.ip || a.id]);
		}));
		dom.content(picker, options);
		picker.value = selected;
		var c = filtered ? filtered.counts : current.all;
		var old = root.querySelector('.td-viewport'), scroll = old ? old.scrollTop : 0;
		if (!current.distribution) deviceMode = false;
		var showDevices = deviceMode && layout === 'full';
		if (tile) {
			switcher.hidden = summary || layout !== 'full' || !current.distribution;
			switcher.title = switcher.textContent = showDevices ? _('Radio charts') : _('Device distribution');
			switcher.setAttribute('aria-label',switcher.title);
			picker.hidden = summary || showDevices || !current.aps.length;
		}
		var top = topology(current,showDevices ? '' : selected,!!tile);
		var sections = [top];
		if (layout === 'signal') sections.push(signals(c));
		if (layout === 'full' && (tile || current.aps.length))
			sections.push(el('charts',showDevices ? deviceCharts(current.distribution) : [distribution(c,!!tile),signals(c),loadChart(current,selected,choose)]));
		content.setAttribute('data-layout',layout);
		dom.content(content,sections);
		var map = top.querySelector('.td-map');
		dispose = map ? linkWires(map) : null;
		if (map) map.parentElement.scrollTop = scroll;
		if (focus) Array.from(root.querySelectorAll('.td-loadrow')).find(function (b) {return b.dataset.ap === focus;})?.focus({preventScroll:true});
	}
	function update(devices, groups) {
		if (!devices) {
			if (dispose) dispose();
			dispose = previous = current = null;
			picker.hidden = true;
			dom.content(content,[]);
			notice.textContent = _('Controller unavailable');
			return;
		}
		var next = stats.collect(devices,!tile);
		if (tile && groups && Array.isArray(groups.brand) && Array.isArray(groups.type)) next.distribution = groups;
		var key = JSON.stringify(next);
		if (key !== previous) {
			current = next;
			paint();
			previous = key;
		}
		notice.textContent = '';
		picker.hidden = summary || !current.aps.length || (deviceMode && layout === 'full');
	}
	// The overview owns the AP snapshot and the only polling timer on its page.
	if (!tile) return {root:root, picker:picker, update:update, destroy:function () { if (dispose) dispose(); }};

	function refresh() {
		if (fetching || summary || document.hidden || !tile.getClientRects().length) return fetching;
		fetching = query().then(function (res) {
			if (res.ok === false || !Array.isArray(res.devices)) throw Error('unavailable');
			update(res.devices,res.distribution);
			attention.hidden = !res.task_attention;
			if (res.task_attention)
				attention.href = L.url('admin','services','tpac','jobs')+'#'+encodeURIComponent(res.task_attention.id);
			root.hidden = false;
			if (!summary) tile.classList.add('td-rich');
		}).catch(function () {
			tile.classList.remove('td-rich');
			root.hidden = true;
			previous = null;
		}).finally(function () { fetching = null; });
		return fetching;
	}
	// LuCI may call the first poll synchronously. A view's render() result
	// is only mounted in the following promise continuation.
	function tick() {
		if (!root.isConnected) {
			if (dispose) dispose();
			if (gridObserver) gridObserver.disconnect();
			document.removeEventListener('visibilitychange', tick);
			poll.remove(tick);
			return;
		}
		return refresh();
	}
	requestAnimationFrame(function () {
		if (!root.isConnected) return;
		gridObserver = new MutationObserver(syncLayout);
		gridObserver.observe(tile,{attributes:true,attributeFilter:['style']});
		syncLayout();
		document.addEventListener('visibilitychange', tick);
		poll.add(tick,10);
		refresh();
	});
	return root;
}
return baseclass.extend({attach:attach});
