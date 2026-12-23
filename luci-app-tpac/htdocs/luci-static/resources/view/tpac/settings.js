'use strict';
'require view';
'require tpac_tasks as taskPanels';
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

function identifyRpc(name, params) {
	return rpc.declare({object:'tpac',method:'identification_' + name,params:params || [],expect:{}});
}
var getId = identifyRpc('status'), setId = identifyRpc('settings',['settings']);
var refreshId = identifyRpc('refresh'), clearId = identifyRpc('clear'), updateId = identifyRpc('update',['source']);
var rollbackId = identifyRpc('rollback');

function idSection(owner, current) {
	var box = cards.box, root = cards.root('identification'), writable = L.hasViewPermission() === true;
	var labels = {enabled:_('Local identification'),oui:_('Network adapter vendor (OUI)'),hostname:_('DHCP hostname'),
		option60:_('Vendor class (option 60)'),option55:_('DHCP fingerprint (option 55)'),
		mdns:'mDNS / Bonjour',ssdp:'SSDP / UPnP',auto_update:_('Weekly database updates')};
	var messages = {pending:_('Updating database…'),updated:_('Database updated'),current:_('Already up to date'),
		failed:_('Update failed. Previous database retained.'),rolled_back:_('Previous database restored'),
		invalid_database:_('Database validation failed'),starting:_('Starting…'),timeout:_('Identification timed out'),
		unavailable:_('Identification unavailable')};
	var notice = E('span',{role:'status'}), dirty = false;
	root.addEventListener('input',function () { dirty = true; });
	function load() {
		return getId().then(function (res) { if (!dirty) render(ensureOk(res,_('Request failed'))); });
	}
	function render(info) {
		root.hidden = !info.installed;
		if (!info.installed) { root.replaceChildren(); return; }
		if (!info.settings) {
			root.replaceChildren(cards.section(_('Device identification'),[
				box('muted',[messages[info.error] || _('Identification unavailable')])
			]));
			if (info.error === 'starting') setTimeout(function () { if (root.isConnected) load().catch(notifyError); },2000);
			return;
		}
		var values = info.settings, inputs = {}, supported = info.sources || {};
		var switches = Object.keys(labels).map(function (key) {
			var input = inputs[key] = E('input',{type:'checkbox'});
			input.disabled = !writable;
			input.checked = values[key];
			var state = info.source_errors[key] ? cards.badge(_('Cannot listen on interface'),'bad') :
				(info.active && values[key] && supported[key] === false) ? cards.badge(_('No data')) : '';
			return E('label',{'class':'tp-id-switch'},[input,labels[key],state]);
		});
		var iface = E('input',{type:'text',maxlength:15,value:values.interface});
		var retention = E('input',{type:'number',min:1,max:365,value:String(values.retention_days)});
		iface.disabled = retention.disabled = !writable;
		function button(label, fn, disabled, css) {
			var b = E('button',{type:'button','class':'btn cbi-button ' + (css || ''),click:ui.createHandlerFn(owner,function () {
				if (dirty && label !== _('Save identification settings')) { notice.textContent = _('Save identification settings'); return; }
				notice.textContent = '';
				return Promise.resolve().then(fn).then(function (res) {
					if (!res) return;
					if (res.ok === false) throw Error(res.error === 'bad_request' ? _('Invalid settings or request limit reached') : _('Request failed'));
					notice.textContent = res.queued === false ? _('Already requested') : _('Done');
					return load();
				}).catch(notifyError);
			})},[label]);
			b.disabled = !writable || !!disabled;
			return b;
		}
		var channel = E('select',{},[E('option',{value:'stable'},[_('Stable (main)')]),
			E('option',{value:'preview'},[_('Development (codex/0.3.0)')])]);
		channel.value = values.channel || 'stable';
		channel.disabled = !writable;
		var save = button(_('Save identification settings'),function () {
			var patch = {channel:channel.value, interface:iface.value.trim(), retention_days:Number(retention.value)};
			Object.keys(inputs).forEach(function (k) { patch[k] = inputs[k].checked; });
			if (!/^[a-zA-Z0-9_][a-zA-Z0-9._-]{0,14}$/.test(patch.interface) ||
				!Number.isInteger(patch.retention_days) || patch.retention_days < 1 || patch.retention_days > 365)
				throw Error(_('Check interface name and retention days (1–365)'));
			return setId(patch).then(function (res) { if (res.ok !== false) dirty = false; return res; });
		},false,'cbi-button-save');
		var db = info.version ? info.version + ' · ' + info.prefixes + ' OUI' + (info.ap_models ? ' · ' + info.ap_models + ' ' + _('AP models') : '') : '—';
		root.replaceChildren(cards.section(_('Device identification'),[
			box('cap-facts tp-id-sources',switches),
			box('cap-facts',[E('label',{},[_('Collection interface'),iface]), E('label',{},[_('Offline retention (days)'),retention]),
				E('label',{},[_('Database channel'),channel])]),
			box('row',[save,button(_('Identify again'),refreshId,!info.active),
				button(_('Clear identification cache'),function () {
					if (confirm(_('Clear cached evidence? Manual corrections and connection history are retained.'))) return clearId();
				},!info.active),notice]),
			box('cap-facts',[cards.fact(_('Rules version'),db),cards.fact(_('Last database update'),
				info.updated_at ? new Date(info.updated_at*1000).toLocaleString() : _('Bundled database'))]),
			box('row',[
				box('inline',[button(_('Update database'),function () { return updateId('remote'); },!values.enabled || info.updating),
					cards.hint(_('Update database'),_('Online updates download the TPAC database from GitHub. No client data is sent.'))]),
				button(_('Restore previous database'),function () {
					if (confirm(_('Restore the previous database?'))) return rollbackId();
				},!info.can_rollback || info.updating),
				box('muted',[messages[info.error] || messages[info.update_status] || ''])
			]),
			E('details',{},[E('summary',{},[_('Offline database update')]),
				box('muted',[_('Copy a trusted database to /etc/tpac/identification/incoming.db, then apply it here.')]),
				button(_('Apply local database'),function () { return updateId('local'); },!values.enabled || info.updating)])
		], box('inline',[cards.badge(info.active ? _('Enabled') : _('Disabled'),info.active ? 'good' : 'neutral'),
			cards.hint(_('Device identification'),'tpac-device-identification · '+_('Identification works offline. Multicast listeners are passive.'))])));
		root.querySelector('.tp-card').classList.add('tp-id-settings');
		if (info.updating) setTimeout(function () { if (root.isConnected) load().catch(notifyError); },2500);
	}
	render(current || {});
	return root;
}

return view.extend({
	load: function () {
		return Promise.all([uci.load('tpac'), callDhcpStatus(), getId().catch(function () { return {}; })]);
	},

	render: function (data) {
		var dhcp = data[1] || {}, identification = idSection(this,data[2]);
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
			if (sections.length < 3) return E([], [node, dhcpInfo, taskPanels.mount(), identification]);
			sections[1].appendChild(dhcpInfo);
			var api = sections[2], title = api.querySelector('h3');
			var panel = E('details', { 'class': 'tp-api' }, [E('summary', {}, [_('ISAPI')])]);
			api.before(taskPanels.mount(),identification,panel);
			if (title) title.remove();
			panel.appendChild(api);
			return node;
		});
	}
});
