'use strict';
'require baseclass';
'require rpc';
'require ui';

// Use the current LuCI session's permissions and staging area. Never commit
// DHCP changes or request extra network privileges on behalf of a TPAC user.
function call(object, method, params) {
	return rpc.declare({object:object,method:method,params:params,reject:true});
}
var access = call('session','access',['scope','object','function']);
var sections = call('uci','get',['config','type']);
var interfaces = call('network.interface','dump',[]);
var leases = call('luci-rpc','getDHCPLeases',[]);
var add = call('uci','add',['config','type','values']);
var set = call('uci','set',['config','section','values']);
var remove = call('uci','delete',['config','section','option']);

function address(text) {
	var parts = String(text).split('.');
	if (parts.length !== 4 || parts.some(function (s) { return !/^(0|[1-9][0-9]{0,2})$/.test(s) || +s > 255; })
		|| +parts[0] === 0 || +parts[0] === 127 || +parts[0] >= 224) return null;
	return parts.reduce(function (n,s) { return n * 256 + Number(s); },0);
}
function macs(host) {
	return (Array.isArray(host.mac) ? host.mac : [host.mac || '']).join(' ').toLowerCase().trim().split(/\s+/);
}
function inspect(c, hosts, pools, devices, active) {
	var mac = c.mac.toLowerCase(), matches = hosts.filter(function (h) { return macs(h).includes(mac); });
	var host = matches[0], current = c.online === false ? null : address(c.ip);
	var ambiguous = matches.length > 1 || host && (macs(host).length !== 1 || host.ip && address(host.ip) == null ||
		host.duid || host.instance || host.match_tag || host.enabled === '0');
	var networks = [], routers = [];
	devices.forEach(function (dev) {
		(dev['ipv4-address'] || []).forEach(function (a) {
			var ip = address(a.address);
			routers.push(ip);
			if (!dev.up || ip == null || !(a.mask > 0 && a.mask <= 30)) return;
			if (!pools.some(function (p) { return p.interface === dev.interface && !['1','true','yes','on'].includes(p.ignore)
				&& (!p.dhcpv4 || p.dhcpv4 === 'server'); })) return;
			var size = Math.pow(2,32-a.mask), first = Math.floor(ip/size)*size;
			networks.push({first:first,last:first+size-1});
		});
	});
	function validate(ip) {
		var n = address(ip);
		if (n == null) return _('Enter a valid IPv4 address.');
		if (routers.includes(n) || !networks.some(function (net) {
			return n > net.first && n < net.last && (current == null || current > net.first && current < net.last);
		})) return _('Choose a usable address on the local DHCP subnet of this client.');
		if (hosts.some(function (h) { return h !== host && h.ip === ip; }) ||
			active.some(function (l) { return l.ipaddr === ip && (l.macaddr || '').toLowerCase() !== mac; }))
			return _('Another device already uses this IPv4 address.');
		return '';
	}
	return {host:host,ambiguous:!!ambiguous,validate:validate};
}
function load(c) {
	return Promise.all([access('uci','dhcp','write'),sections('dhcp','host'),sections('dhcp','dhcp'),
		interfaces(),leases()]).then(function (r) {
		var info = inspect(c,Object.values(r[1].values),Object.values(r[2].values),r[3].interface,r[4].dhcp_leases);
		info.write = r[0].access === true && L.hasViewPermission() === true;
		return info;
	});
}
function stage(c, old, ip) {
	return load(c).then(function (state) {
		var host = state.host;
		if (!state.write || state.ambiguous || JSON.stringify(old) !== JSON.stringify(host))
			throw Error(_('DHCP settings changed. Reopen this panel.'));
		if (ip === null) {
			if (!host || !host.ip) throw Error(_('No reservation'));
			// Preserve hostname, tags, IPv6 settings and named sections.
			var simple = host['.anonymous'] && Object.keys(host).every(function (k) {
				return k[0] === '.' || k === 'ip' || k === 'mac';
			});
			return remove('dhcp',host['.name'],simple ? undefined : 'ip');
		}
		var issue = state.validate(ip);
		if (issue) throw Error(issue);
		if (host) return set('dhcp',host['.name'],{ip:ip});
		return add('dhcp','host',{mac:[c.mac.toUpperCase()],ip:ip});
	});
}

function panel(c) {
	var heading = _('Fixed IPv4 (DHCP)'), body = E('div',{'class':'tp-column'});
	var link = E('a',{href:L.url('admin','network','dhcp')},[_('Open DHCP settings')]);
	var start = E('button',{type:'button','class':'btn cbi-button',click:open},[heading]);
	var panelNode = E('div',{'class':'tp-column'},[start,body]);
	function open() {
		start.disabled = true;
		return load(c).then(function (state) {
			var host = state.host, ip = host && host.ip || '';
			body.replaceChildren(E('strong',{},[heading + ' · ' + (ip || _('No reservation'))]));
			start.hidden = true;
			if (state.ambiguous || !/^([0-9a-f][02468ace]:)([0-9a-f]{2}:){4}[0-9a-f]{2}$/i.test(c.mac) || /^00(:00){5}$/.test(c.mac)) {
				body.append(_('Manage this device in DHCP settings.'),link);
				return;
			}
			if (!state.write) { body.append(_('DHCP write permission required.')); return; }
			var input = E('input',{type:'text',inputmode:'decimal',maxlength:15,'aria-label':heading,placeholder:_('IPv4 address')});
			input.value = ip || (c.online !== false && address(c.ip) != null ? c.ip : '');
			var status = E('div',{role:'status'}), actions = E('div',{'class':'tp-row'});
			function button(label, value) {
				var btn = E('button',{type:'button','class':'btn cbi-button',click:function () {
					var next = value();
					if (next === ip) { status.textContent = _('This address is already reserved.'); return; }
					Array.from(actions.children).forEach(function (b) { b.disabled = true; });
					return stage(c,host,next).then(function () {
						body.replaceChildren(E('strong',{},[heading + ' · ' + (next || _('No reservation'))]),
							E('p',{role:'status'},[_('Pending changes. Close this panel and apply in LuCI. The client must renew its DHCP lease.')]),link);
						return ui.changes.init();
					}).catch(function (e) {
						status.textContent = e.message || _('Request failed');
						Array.from(actions.children).forEach(function (b) { b.disabled = false; });
					});
				}},[label]);
				actions.append(btn);
			}
			if (c.online !== false && address(c.ip) != null && ip !== c.ip)
				button(_('Reserve current IP'),function () { return c.ip; });
			button(_('Set fixed IP'),function () { return input.value.trim(); });
			if (ip) button(_('Remove reservation'),function () { return null; });
			body.append(input,actions,status,E('small',{},[_('Uses the local DHCP server and this MAC address. Apply in LuCI, then renew the lease.')]),link);
		}).catch(function () {
			start.disabled = false;
			body.replaceChildren(_('Could not read OpenWrt DHCP settings.'),link);
		});
	}
	return panelNode;
}

return baseclass.extend({panel:panel});
