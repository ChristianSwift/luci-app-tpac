'use strict';
'require view';
'require tpac_diagnostics as diagnostics';
'require rpc';
'require ui';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require poll';
'require dom';
'require tpac_dhcp as reservations';

function method(name, params) {
	return rpc.declare({object:'tpac', method:name, params:params || [], expect:{}});
}
var listClients = method('clients_all'), basicClients = method('clients');
var readClient = method('client',['mac']), rename = method('client_name',['mac','name']);
var saveIdentity = method('client_identity',['mac','fields']), resetIdentity = method('client_reset',['mac']);
var disconnectClient = method('client_disconnect',['mac','ap','session']);
var types = {phone:_('Phone'), tablet:_('Tablet'), computer:_('Computer'), network:_('Network device'),
	nas:'NAS', iot:_('Smart home'), media:_('Media device'), printer:_('Printer'), other:_('Other')};
var fields = {name:_('Name'), brand:_('Brand'), model:_('Model'), type:_('Device type'), os:_('Operating system'),
	nic_vendor:_('Network adapter vendor')};
var sources = {manual:_('Manual'), hostname:_('DHCP hostname'), option60:'DHCP 60', option55:'DHCP 55',
	oui:'OUI', mdns:'mDNS', ssdp:'SSDP'};
var levels = {unknown:_('Unknown'), low:_('Low'), medium:_('Inferred'), high:_('High')};
var box = cards.box;

function checked(response) {
	if (!response || response.ok === false) throw Error(tr.error(response || {}, _('Request failed')));
	return response;
}
function error(err) {
	ui.addNotification(null,E('p',{},[err.message || String(err)]),5000);
}
function title(c) {
	var id = c.identification || {};
	return (id.manual_name && id.name) || c.name || id.name || (id.model || id.brand) || (c.identification ? _('Unknown device') : c.mac);
}
function band(c) { return c.radio === 1 ? '2.4 GHz' : c.radio === 2 ? '5 GHz' : '—'; }
function vlan(c) { return c.vlan == null ? '—' : c.vlan ? String(c.vlan) : _('Untagged'); }
function duration(c) {
	if (c.online === false) return _('Offline');
	var start = c.since || c.first_seen;
	if (!start) return '—';
	var seconds = Math.max(0,Math.floor(Date.now()/1000 - start));
	return (seconds >= 86400 ? Math.floor(seconds/86400) + _('d') + ' ' : '') +
		[Math.floor(seconds/3600)%24, Math.floor(seconds/60)%60, seconds%60].map(function (n) {
			return String(n).padStart(2,'0');
		}).join(':');
}
function matches(c, state) {
	var id = c.identification || {};
	if (state.scope !== 'all' && (state.scope === 'offline') !== (c.online === false)) return false;
	if (state.q && ![title(c),c.name,c.mac,c.ip,id.profile,id.name,id.brand,id.model,types[id.type],c.ap_alias,c.ap,c.ssid]
			.join(' ').toLowerCase().includes(state.q)) return false;
	return Object.keys(state.filters).every(function (key) {
		return keyValue(c,key) === state.filters[key];
	});
}
function keyValue(c,key) {
	if (key === 'brand' || key === 'type') return (c.identification || {})[key] || '';
	if (key === 'band') return band(c);
	if (key === 'vlan') return vlan(c);
	return c[key] || '';
}
function avatar(c) {
	var id = c.identification;
	if (!id) return box('device-symbol',[cards.icon('clients')]);
	var icon = Object.prototype.hasOwnProperty.call(types,id.icon) ? id.icon : 'other';
	if (id.confidence && id.confidence.brand === 'high' &&
		/^brand-(apple|huawei|xiaomi|samsung|lenovo|tp-link|synology|qnap|aqara|tuya)$/.test(id.icon))
		icon = id.icon;
	return box('device-symbol',[E('img',{src:L.resource('tpac-identification/' + icon + '.svg'),alt:'',loading:'lazy',
		error:function () { this.replaceWith(cards.icon('clients')); }})]);
}
function macAddress(mac) {
	return E('span',{'class':'tp-mac-address'},[mac,
		cards.hint(_('Why can the MAC address change?'),
			_('Private Wi-Fi addresses can rotate and disrupt DHCP reservations or tracking. On a trusted network, choose a fixed private address or turn the feature off and reconnect.'),'alert')]);
}
function identity(c, detailView) {
	var id = c.identification || {}, medium = id.confidence || {};
	var subtitle = [id.profile,id.brand,types[id.type]].filter(Boolean).join(' · ');
	var inferred = ['brand','type','model','name','os'].some(function (k) { return medium[k] === 'medium' && id[k]; });
	return box('client-name',[avatar(c),box('stack',[
		detailView ? E('strong',{},[title(c)]) : E('button',{type:'button','class':'tp-client-open'},[title(c)]),
		box('muted',[subtitle || (detailView ? '' : macAddress(c.mac))]),
		subtitle && !detailView ? box('client-mac tp-mobile-mac',[macAddress(c.mac)]) : ''
	]), inferred ? cards.badge(_('Inferred'),'warn') : '']);
}
function evidence(id) {
	var items = Object.keys(fields).map(function (key) {
		var votes = (id.evidence || {})[key] || [];
		if (!votes.length) return '';
		return box('proof',[
			box('row',[E('strong',{},[fields[key]]), cards.badge(levels[id.confidence[key]] || levels.high),
				(id.conflicts || []).includes(key) ? cards.badge(_('Conflicting evidence'),'warn') : '']),
			...votes.map(function (v) {
				var reason = /^(manual|reported_name|reported_brand|reported_model)$/.test(v.reason) ? '' : ' · ' + v.reason;
				return box('muted',[(sources[v.source] || v.source) + reason + ' → ' + (key === 'type' ? types[v.value] : v.value)]);
			})
		]);
	});
	return E('details',{'class':'tp-evidence'},[E('summary',{},[_('Identification evidence')]),
		box('muted',[_('Rules version') + ' · ' + id.rules_version]),...items]);
}
function editor(c, owner, done) {
	var id = c.identification, original = id ? (id.overrides || {}) : {name:c.name || ''}, inputs = {};
	var writable = L.hasViewPermission() === true;
	var labels = (id ? ['name','brand','model','type'] : ['name']).map(function (key) {
		var attrs = {'aria-label':fields[key], maxlength:96, type:'text', placeholder:(id && id[key]) || _('Automatic')};
		var input = key === 'type' ? E('select',{'aria-label':fields[key]},
			[E('option',{value:''},[_('Automatic')])].concat(Object.keys(types).map(function (k) {
				return E('option',{value:k},[types[k]]);
			}))) : E('input',attrs);
		inputs[key] = input;
		input.value = original[key] || '';
		input.disabled = !writable;
		return E('label',{},[fields[key],input]);
	});
	function action(label, fn, css) {
		var button = E('button',{type:'button','class':'btn cbi-button ' + css,click:ui.createHandlerFn(owner,function () {
			return fn().then(checked).then(done).catch(error);
		})},[label]);
		button.disabled = !writable;
		return button;
	}
	var save = action(_('Save'),function () {
		if (!id) return rename(c.mac,inputs.name.value.trim());
		var changes = {};
		Object.keys(inputs).forEach(function (k) {
			var value = inputs[k].value.trim();
			if (value !== (original[k] || '')) changes[k] = value;
		});
		return Object.keys(changes).length ? saveIdentity(c.mac,changes) : Promise.resolve({ok:true});
	},'cbi-button-save');
	return box('column tp-edit-id',[
		box('identity-fields',labels),
		box('row',[save, id && id.manual ? action(_('Restore automatic identification'),function () {
			return resetIdentity(c.mac);
		},'cbi-button-action') : ''])
	]);
}
function addressFields(c) {
	return [E('span',{},[c.ip || '—']), c.ip && c.ip_source ? cards.badge(c.ip_source.toUpperCase(),'blue') : ''];
}
function networkFacts(c, live) {
	var id = c.identification, online = c.online !== false;
	var facts = [
		cards.fact(online ? _('IP') : _('Last known IP'),live.address),
		live.macFact || (live.macFact = cards.fact(_('MAC'),macAddress(c.mac))), cards.fact(_('AP'),c.ap_alias || c.ap || '—'), cards.fact(_('SSID'),c.ssid || '—'),
		cards.fact('VLAN',vlan(c)),cards.fact(_('Band'),band(c)),cards.fact(_('Signal'),!online || c.rssi == null ? '—' : c.rssi + ' dBm'),
		cards.fact(online ? _('Online duration') : _('Last seen'),online ? duration(c) : (c.last_seen ? new Date(c.last_seen*1000).toLocaleString() : '—'))
	];
	if (id) facts.push(cards.fact(fields.os,id.os || '—'),cards.fact(fields.nic_vendor,id.nic_vendor || '—'),
		cards.fact(_('MAC type'),id.private_mac ? _('Possibly a private address') : _('Globally administered')),
		cards.fact(fields.model,id.model || '—'));
	return facts;
}
function onlineBadge(c) {
	return c.online === false ? cards.badge(_('Offline'),'neutral') : cards.badge(_('Online'),'good');
}
function profilePanel(c, result, live) {
	var id = c.identification;
	if (!id || typeof id.profile !== 'string') return '';
	var input = E('input',{type:'text',maxlength:48,'aria-label':_('Device profile')});
	input.value = id.profile;
	var heading = E('summary',{}), members = box('muted',[]), events = box('column',[]);
	var last;
	live.syncProfile = function (data) {
		var profile = (data.client.identification || {}).profile || '';
		var key = JSON.stringify([profile,data.profile_macs,data.profile_history]);
		if (key === last) return;
		last = key;
		heading.textContent = _('Device profile') + (profile ? ' · '+profile : '');
		members.textContent = (data.profile_macs || []).join(' · ');
		dom.content(events,data.profile_history ? [cards.eventRows(data.profile_history.map(cards.eventInfo))] : []);
	};
	live.syncProfile(result);
	var save = E('button',{type:'button','class':'btn cbi-button',click:function () {
		input.disabled = save.disabled = true;
		return saveIdentity(c.mac,{profile:input.value.trim()}).then(checked).then(function () {
			return live.refresh();
		}).catch(error).finally(function () { input.disabled = save.disabled = false; });
	}},[_('Save profile')]);
	input.disabled = save.disabled = !L.hasViewPermission();
	return E('details',{'class':'tp-evidence'},[
		heading,
		E('div',{'class':'tp-reservation'},[input,save,cards.hint(_('Device profile'),
			_('Use the same unique profile name on each MAC to view combined history. Clear to unlink. DHCP reservations stay separate.'))]),
		members, events
	]);
}
function disconnectPanel(c, initial, live) {
	var current, sending = false, requested;
	var status = E('small',{role:'status','aria-live':'polite'});
	var button = E('button',{type:'button','class':'btn cbi-button cbi-button-negative',click:function () {
		if (button.disabled || sending || !current) return;
		// Bind the confirmation to the exact association that the person reviewed.
		var target = current;
		var ap = c.ap_alias ? c.ap_alias + ' (' + target.ap + ')' : target.ap;
		if (!window.confirm(_('Disconnect %s from %s on %s? The client may reconnect automatically.')
			.format(c.mac,target.ssid,ap))) return;
		button.disabled = sending = true;
		return disconnectClient(c.mac,target.ap,target.session).then(checked).then(function (r) {
			requested = target.session;
			status.textContent = tr.eventTitle({event:'client_disconnect',data:r.disconnect});
			status.hidden = false;
		}).catch(error).finally(function () {
			sending = false;
			button.disabled = !current || requested === current.session;
			if (button.isConnected) live.refresh();
		});
	}},[_('Force disconnect')]);
	var row = box('row tp-between',[button,status]);
	live.syncDisconnect = function (d) {
		current = d && d.online && d.mac === c.mac && d.ap && d.session && d.disconnect_available &&
			L.hasViewPermission() === true ? d : null;
		button.hidden = !current;
		button.disabled = !current || sending || requested === current.session;
		status.hidden = !d || !d.disconnect;
		if (!status.hidden) status.textContent = tr.eventTitle({event:'client_disconnect',data:d.disconnect});
		row.style.display = button.hidden && status.hidden ? 'none' : '';
	};
	live.syncDisconnect(initial);
	return row;
}

function detail(c, result, owner, done, close, live) {
	var id = c.identification;
	live.address = box('row',addressFields(c));
	live.facts = box('identity-facts',networkFacts(c,live));
	live.presence = E('span',{},[onlineBadge(c)]);
	live.warning = E('small',{role:'status'});
	live.warning.hidden = true;
	live.heading = box('column',[identity(c,true)]);
	live.session = box('column',result.diagnostics ? diagnostics.session(result.diagnostics,result.timeline) : []);
	live.activity = box('column',[cards.eventRows((result.history || []).map(cards.eventInfo))]);
	return [
		box('row tp-between',[live.presence,
			E('button',{type:'button','class':'btn cbi-button',click:close},[_('Close')])]),
		live.warning, live.heading, editor(c,owner,done), live.facts,
		result.diagnostics ? E('details',{'class':'tp-evidence'},[
			E('summary',{},[_('Session diagnostics')]),
			box('column',[disconnectPanel(c,result.diagnostics,live),live.session])
		]) : '',
		reservations.panel(c,live), profilePanel(c,result,live), id ? evidence(id) : '',
		id ? E('details',{'class':'tp-evidence'},[E('summary',{},[_('Connection history')]),
			live.activity]) : '',
		E('a',{'class':'tp-link',href:L.url('admin','services','tpac','logs') + '#client=' + encodeURIComponent(c.mac)},[_('View device logs'),cards.icon('arrow')])
	];
}

return view.extend({
	load:function () {
		return listClients().then(checked).catch(function () { return basicClients(); });
	},
	render:function (payload) {
		var owner = this, state = {scope:'online',q:'',filters:{}}, page = 0, count = 40, request = 0, live;
		var root = cards.root('clients'), grid = box('client-grid',[]), counter = cards.badge('0');
		var pending = box('muted',[]);
		pending.setAttribute('role','status');
		function fromLink() {
			var params = new URLSearchParams(location.hash.slice(1));
			['brand','type'].forEach(function (key) { if (params.has(key)) state.filters[key] = params.get(key); });
		}
		fromLink();
		var drawer = E('dialog',{'class':'tp-client-drawer','aria-label':_('Device details'),
			click:function (e) { if (e.target === drawer && e.clientX < drawer.getBoundingClientRect().left) drawer.close(); }});
		var search = E('input',{type:'search',maxlength:128,placeholder:_('Search name, IP, MAC, brand or model'),
			'aria-label':_('Search clients'),input:function () { state.q = this.value.trim().toLowerCase(); page = 0; paint(); }});
		var filters = box('client-filters',[]), scopes = box('client-scopes',[]);
		var pager = box('row tp-client-pager',[]), filterCount = cards.badge('0');
		var options = E('details',{'class':'tp-filter-options'},[E('summary',{},[_('Filters'),' ',filterCount]),filters]);
		var more = E('button',{type:'button','class':'btn cbi-button',click:function () {
			state.filters = {}; search.value = state.q = ''; page = 0; populate(); paint();
		}},[_('Clear filters')]);
		// Keep editable fields and expanded sections mounted across polls.
		function refreshAddress() {
			if (!root.isConnected) { poll.remove(refreshAddress); return; }
			var view = live;
			if (!drawer.open || !view || document.hidden || view.busy) return;
			function current() { return root.isConnected && drawer.open && live === view; }
			view.busy = true;
			return readClient(view.item.mac).then(checked).then(function (result) {
				if (!current()) return;
				var next = result.client, item = view.item;
				if (!next || next.mac !== item.mac) throw Error();
				var changed = item.ip !== next.ip || item.online !== next.online;
				var identityChanged = JSON.stringify(item.identification) !== JSON.stringify(next.identification) ||
					item.name !== next.name;
				['ip','ip_source','online','ap','ap_alias','ssid','radio','vlan','rssi','since','last_seen',
				 'first_seen','name','identification'].forEach(function (key) { item[key] = next[key]; });
				if (identityChanged) dom.content(view.heading,[identity(item,true)]);
				dom.content(view.presence,[onlineBadge(item)]);
				dom.content(view.address,addressFields(item));
				// Keep an open MAC hint and its keyboard focus during live IP updates.
				var facts = networkFacts(item,view);
				if (view.macFact.parentNode === view.facts && view.facts.children.length === facts.length) {
					facts.forEach(function (fact,i) {
						if (fact !== view.macFact) view.facts.children[i].replaceWith(fact);
					});
				} else dom.content(view.facts,facts);
				if (result.diagnostics) dom.content(view.session,diagnostics.session(result.diagnostics,result.timeline));
				if (view.syncDisconnect) view.syncDisconnect(result.diagnostics);
				if (view.syncProfile) view.syncProfile(result);
				var history = JSON.stringify(result.history || []);
				if (view.history !== history) {
					view.history = history;
					dom.content(view.activity,[cards.eventRows((result.history || []).map(cards.eventInfo))]);
				}
				if ((changed || !view.warning.hidden) && view.syncReservation) view.syncReservation();
				view.warning.hidden = true;
			}).catch(function () {
				if (!current()) return;
				view.warning.textContent = _('Refresh failed. Showing the last known status. Retrying automatically.');
				view.warning.hidden = false;
				if (view.syncDisconnect) view.syncDisconnect(null);
			}).finally(function () { view.busy = false; });
		}
		function open(c) {
			live = null;
			var ticket = ++request;
			if (!drawer.open) drawer.showModal();
			dom.content(drawer,[box('muted',[_('Loading…')])]);
			function show(result) {
				if (ticket !== request || !drawer.open) return;
				var item = Object.assign({},result.client || c);
				live = {item:item,refresh:refreshAddress};
				dom.content(drawer,detail(item,result,owner,function () {
					return owner.load().then(update).then(function () { open(item); });
				},function () { drawer.close(); },live));
			}
			return readClient(c.mac).then(checked).then(show).catch(function (e) {
				if (ticket !== request) return;
				if (!c.identification) show({client:c});
				else { drawer.close(); error(e); }
			});
		}
		function populate() {
			var keys = {ap:_('AP'),brand:_('Brand'),type:_('Device type'),band:_('Band'),ssid:_('SSID'),vlan:'VLAN'};
			if (!payload.identification_active) {
				delete keys.brand; delete keys.type; delete state.filters.brand; delete state.filters.type;
				state.scope = 'all';
			}
			scopes.hidden = !payload.identification_active;
			dom.content(scopes, ['online','offline','all'].map(function (key) {
				var n = (payload.clients || []).filter(function (c) { return key === 'all' || (key === 'online') === (c.online !== false); }).length;
				return E('button',{type:'button','aria-pressed':String(key === state.scope),click:function () {
					state.scope = key; page = 0; populate(); paint();
				}},[({online:_('Online'),offline:_('Offline'),all:_('All')})[key] + ' ' + n]);
			}));
			dom.content(filters,Object.keys(keys).map(function (key) {
				var values = new Map();
				(payload.clients || []).forEach(function (c) {
					var value = keyValue(c,key);
					values.set(value,(key === 'ap' && c.ap_alias) || (key === 'type' && types[value]) || value || _('Unknown'));
				});
				if (key in state.filters && !values.has(state.filters[key])) values.set(state.filters[key],state.filters[key] || _('Unknown'));
				var select = E('select',{'aria-label':keys[key],change:function () {
					if (!this.value) delete state.filters[key]; else state.filters[key] = this.value.slice(1);
					page = 0; paint();
				}},[E('option',{value:''},[_('All')])].concat(Array.from(values).sort(function (a,b) {
					return a[1].localeCompare(b[1]);
				}).map(function (entry) { return E('option',{value:'=' + entry[0]},[entry[1]]); })));
				select.value = key in state.filters ? '=' + state.filters[key] : '';
				return E('label',{},[keys[key],select]);
			}).concat(more));
		}
		function paint() {
			var filtered = (payload.clients || []).filter(function (c) { return matches(c,state); });
			var missing = state.scope === 'offline' || state.q || Object.keys(state.filters).length ? 0 : payload.unlisted_clients;
			pending.hidden = !missing;
			pending.textContent = missing ? _('AP reports include %s additional connections pending verification.').format(missing) : '';
			var pages = Math.max(1,Math.ceil(filtered.length/count));
			page = Math.max(0,Math.min(page,pages-1));
			counter.textContent = String(filtered.length);
			filterCount.textContent = String(Object.keys(state.filters).length);
			var rows = filtered.slice(page*count,(page+1)*count).map(function (c) {
				var desc = c.online === false ? _('Offline') : c.rssi == null ? '—' : c.rssi + ' dBm';
				return E('div',{'class':'tp-client-row',tabindex:-1,'data-mac':c.mac,click:function () { return open(c); }},[
					identity(c),box('client-ip',[c.ip || '—',c.identification && (c.identification.brand || c.identification.type) ? box('client-mac tp-wide-mac',[macAddress(c.mac)]) : '']),box('client-ap',[c.ap_alias || c.ap || '—']),
					box('client-ssid',[c.ssid || '—',box('muted',[band(c) + ' · ' + (c.vlan ? 'VLAN ' : '') + vlan(c)])]),
					box('client-rssi',[desc]),box('client-time',[duration(c)]),cards.icon('arrow')
				]);
			});
			if (rows.length) rows.unshift(box('client-row tp-client-heading',[
				E('span',{},[_('Device')]),box('client-ip',[_('IP')]),box('client-ap',[_('AP')]),box('client-ssid',[_('Wireless network')]),
				box('client-rssi',[_('Signal')]),box('client-time',[_('Online duration')])
			]));
			else if (!missing) rows.push(box('empty',[cards.icon('clients'),payload.ok === false ? tr.error(payload,_('Unreachable')) :
				(payload.clients || []).length ? _('No matching devices') : _('No connected clients')]));
			dom.content(grid,rows);
			pager.hidden = pages < 2;
			dom.content(pager,[-1,0,1].map(function (delta) {
				if (!delta) return box('number',[(page+1)+' / '+pages]);
				var b = E('button',{type:'button','class':'btn cbi-button',click:function () {
					page += delta; paint(); grid.scrollIntoView({block:'start'});
				}},[delta > 0 ? _('Next page') : _('Previous page')]);
				b.disabled = delta > 0 ? page === pages-1 : !page;
				return b;
			}));
		}
		function update(next) {
			if (next.identification_active && !payload.identification_active) state.scope = 'online';
			payload = next; populate(); paint();
		}
		root.append(box('row tp-between',[box('row',[box('title',[_('Wi-Fi clients')]),counter]),box('row',[scopes,
				E('button',{type:'button','class':'btn cbi-button',click:function () {
					diagnostics.inspect(payload.clients || []).catch(error);
				}},[_('Access diagnostics')]),
				E('button',{type:'button','class':'btn cbi-button',click:function () {
					diagnostics.exportDialog(payload.clients || [],state);
				}},[_('Export')])])]),
			box('card tp-client-card',[box('row tp-client-tools',[search,options]),pending,grid,pager]),drawer);
		update(payload || {});
		function paused() {
			return drawer.open || document.hidden || grid.querySelector('.tp-mac-help[aria-expanded=true]') ||
				(root.contains(document.activeElement) && !grid.contains(document.activeElement));
		}
		function tick() {
			if (!root.isConnected) {
				poll.remove(tick);
				window.removeEventListener('hashchange',navigate);
				return;
			}
			if (paused()) return;
			return owner.load().then(function (next) {
				if (paused()) return;
				// Closing a dialog returns focus to its row. Keep polling and
				// preserve keyboard focus if that client is still on this page.
				var focus = document.activeElement;
				var current = grid.contains(focus) && focus.closest('[data-mac]');
				var mac = current && current.getAttribute('data-mac');
				update(next);
				if (mac) {
					var row = Array.from(grid.children).find(function (el) { return el.getAttribute('data-mac') === mac; });
					if (row) {
						var target = focus.matches('.tp-mac-help') ?
							Array.from(row.querySelectorAll('.tp-mac-help')).find(function (el) { return el.offsetWidth; }) : null;
						(target || row.querySelector('.tp-client-open')).focus({preventScroll:true});
					}
				}
			}).catch(error);
		}
		function navigate() {
			if (!root.isConnected) return;
			state.filters = {}; state.scope = 'online'; state.q = search.value = ''; page = 0;
			fromLink(); populate(); paint();
		}
		requestAnimationFrame(function () {
			if (!root.isConnected) return;
			window.addEventListener('hashchange',navigate);
			poll.add(refreshAddress,3);
			poll.add(tick,10);
		});
		return root;
	},
	handleSaveApply:null, handleSave:null, handleReset:null
});
