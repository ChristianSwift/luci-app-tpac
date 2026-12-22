'use strict';
'require baseclass';
'require rpc';
'require tpac_ui as cards';
'require tpac_i18n as tr';

var command = rpc.declare({object:'tpac',method:'radio',params:['identity','options'],expect:{}});
var query = rpc.declare({object:'tpac',method:'aps',expect:{}});
var labels = {
	enabled:_('Radio state'),channel:_('Channel'),width:_('Channel width'),mode:_('Wireless mode'),
	power:_('Transmit power'),max_clients:_('Radio client limit'),reject:_('Reject below'),kick:_('Disconnect below'),
	wmm:'WMM',short_gi:'Short GI',beacon:'Beacon',dtim:'DTIM',rts:'RTS'
};
var modes = ['a','b','g','n','n','b/g','b/g/n','a/n','ac','a/n/ac','b/g/n/ax','a/n/ac/ax','b/g/n/ax/be','a/n/ac/ax/be'];
var phases = {
	repairing:_('Rebuilding SSIDs on this radio'), repaired:_('SSIDs rebuilt. Check them with a wireless client.'),
	applying:_('Sending radio settings'), verifying:_('Checking fresh radio reports'),
	confirming:_('Test Wi-Fi now. Confirm only if all expected networks work.'),
	committing:_('Saving verified settings'), confirmed:_('Radio settings saved'),
	cancelling:_('Waiting to restore'), rolling_back:_('Restoring previous settings'),
	checking_restore:_('Checking restored radios'), restoring_tag:_('Saving restored settings'),
	rolled_back:_('Previous settings restored'), recovering:_('Waiting for the AP to reconnect'),
	rejoining:_('Restoring settings on rejoin'), recovery_failed:_('Recovery failed. Check the wired management connection.')
};
var reasons = {timeout:_('Timed out'), mismatch:_('Unexpected radio report'), rejected:_('AP rejected the request'),
	operator:_('Cancelled'), interrupted:_('Connection interrupted'), busy:_('AP busy'),
	storage:_('Could not store radio settings'), unsupported:_('Unsupported')};
var conditions = {missing_ssid:_('SSID missing from AP report'), waiting:_('Awaiting new report'),offline:_('Offline'), disabled:_('Disabled'), stale:_('Report expired'),
	unreported:_('Not reported'), mismatch:_('Unexpected radio report')};

function format(key,value) {
	if (value == null) return _('Not reported');
	if (typeof value === 'boolean') return value ? _('Enabled') : _('Disabled');
	if (key === 'mode' && modes[value]) return '802.11' + modes[value];
	if (key === 'max_clients' && value === 256) return _('AP default');
	if (key === 'reject' || key === 'kick') return value ? value + ' dBm' : _('Disabled');
	return String(value) + ({power:' dBm',width:' MHz',beacon:' TU',rts:' B'}[key] || '');
}

function panel(dev) {
	var box = cards.box, id = dev.identity || dev.base_mac, edit = L.hasViewPermission() === true;
	var pane = box('column tp-radio'), note = E('div',{role:'status'}), banner = box('column'), grid = box('rf-grid');
	var busy = false, bands = new Map(), stamp = '', timer;
	var sub = box('muted');
	pane.append(sub,banner,note,grid);
	function status(text,error) {
		note.className = error ? 'tp-problem' : 'tp-muted';
		note.textContent = text;
		note.hidden = !text;
	}
	status('');
	function button(label,handler,primary) {
		return E('button',{type:'button','class':'btn cbi-button'+(primary?' cbi-button-action':''),
			click:function () {
				if (!edit || busy) return;
				busy = true; this.disabled = true;
				var btn = this;
				status('');
				return Promise.resolve().then(handler).catch(function (e) { status(e.message || String(e),true); })
					.finally(function () { busy = false; btn.disabled = false; refresh(); });
			}},[label]);
	}
	function rpcCall(opts) {
		return command(id,opts).then(function (res) {
			if (!res || res.ok !== true) throw new Error(tr.error(res || {},_('Request failed')));
			return res;
		});
	}
	function update() {
		return query().then(function (v) {
			var found = (v.devices || []).find(function (a) { return (a.identity || a.base_mac) === id; });
			if (found) Object.assign(dev,{radio_transaction:null,radio_templates:{},radio_status:[]},found);
			else throw new Error(_('Could not refresh radio status'));
		});
	}
	function transaction(t) {
		clearTimeout(timer);
		if (!t) { banner.replaceChildren(); stamp = ''; return; }
		var key = [t.phase,t.token,t.number,t.reason,t.slot,dev.connected].join('/');
		if (key !== stamp) {
			stamp = key;
			var title = _('Radio') + ' ' + t.number + ' · ' + (phases[t.phase] || t.phase);
			if (reasons[t.reason]) title += ' · ' + reasons[t.reason];
			if (t.slot) {
				var rf = (dev.radio_status || []).find(function (r) { return r.radio_id === t.number; });
				var wlan = ((rf && rf.ssids) || []).find(function (w) { return w.slot === t.slot; });
				title += ' · ' + (wlan ? wlan.ssid : t.slot);
			}
			var row = box('row',[E('strong',{},[document.createTextNode(title)]),box('muted tp-rf-timer')]);
			function act(name,label,primary) {
				row.append(button(label,function () {
					if (name === 'recover' && !confirm(_('Reconnect the AP and restore the last verified settings?'))) return;
					return rpcCall({action:name, token:t.token}).then(update);
				},primary));
			}
			if (edit && dev.connected && t.phase === 'confirming') act('confirm',_('Keep settings'),true);
			if (edit && ['applying','verifying','confirming'].includes(t.phase)) act('rollback',_('Restore previous settings'));
			if (edit && t.phase === 'recovery_failed' && dev.connected) act('recover',_('Retry recovery'));
			banner.replaceChildren(row);
			if (t.diff && Object.keys(t.diff).length) banner.append(box('muted',[summary(t.diff)]));
		}
		if (!t.updateAt) t.updateAt = Date.now();
		var deadline = t.updateAt + (t.remaining || 0) * 1000;
		function countdown() {
			var left = Math.max(0,Math.ceil((deadline-Date.now())/1000));
			banner.querySelector('.tp-rf-timer').textContent = t.remaining == null ? '' :
				(t.phase === 'confirming' ? _('Automatic rollback in %s s') : _('Time remaining: %s s')).format(left);
			if (left && pane.isConnected) timer = setTimeout(countdown,1000);
			if (!left && t.phase === 'confirming' && t.remaining != null)
				banner.querySelectorAll('button').forEach(function (btn) { btn.disabled = true; });
		}
		countdown();
	}
	function summary(diff) {
		return Object.keys(diff).map(function (k) {
			return labels[k]+'  '+format(k,diff[k][0])+' → '+format(k,diff[k][1]);
		}).join(' · ');
	}
	function band(n) {
		var title = box('row tp-between'), report = box('muted'), ssids = box('stack'), rescan = box('muted');
		var basic = box('stack'), extra = box('stack');
		var advanced = E('details',{},[E('summary',{},[_('Advanced radio settings')]),extra]);
		var signalHelp = box('muted',[_('Reject applies to new connections. Disconnect applies to connected clients. Test at the edge of coverage before keeping these settings.')]);
		var controls = box('row'), templates = box('row'), hint = box('muted');
		var rebuild = button(_('Rebuild SSIDs on this radio'),function () {
			var names = row.ssids.map(function (w) { return w.ssid; });
			if (!dev.connected || !row.can_repair || !confirm([row.band, names.join(', '),
				_('Rebuild all listed SSIDs using the applied settings? Clients on this band will disconnect briefly.')
			].join('\n\n'))) return;
			return rpcCall({action:'repair',number:n,ssids:names}).then(update);
		});
		var repair = E('details',{},[E('summary',{},[_('Missing a wireless network?')]),
			box('muted',[_('Check that the SSID is visible and the client supports this channel. Rebuild only if it is still missing.')]),
			box('row',[rebuild])]);
		var card = box('column tp-rf-card',[
			box('column',[title,report,ssids,rescan]),
			box('column',[basic,advanced,templates,hint,controls,repair])
		]);
		var fields = {}, dirty = {}, original = {}, row, templateKey, choices, canChange, previousCondition;
		function patch() {
			var result = {};
			Object.keys(dirty).forEach(function (k) {
				if (row.desired[k] !== original[k]) throw new Error(_('Radio settings changed, preview again'));
				result[k] = dirty[k];
			});
			return result;
		}
		function reset() { dirty = {}; original = {}; refresh(); }
		function preview() {
			var values = patch();
			if (!Object.keys(values).length) return;
			return rpcCall({action:'preview',number:n,patch:values}).then(function (v) {
				if (v.phase === 'unchanged') { reset(); return; }
				var description = [row.band,summary(v.diff),_('Affected SSIDs')+' · '+v.ssids.join(', '),
					_('Wi-Fi may disconnect. Test the new settings and confirm within 120 seconds or the previous settings will be restored.')];
				if (!confirm(description.join('\n\n'))) return;
				return rpcCall({action:'apply',number:n,patch:values,diff:v.diff,ssids:v.ssids}).then(function () {
					dirty = {}; original = {}; return update();
				});
			});
		}
		var apply = button(_('Preview changes'),preview,true);
		var clear = button(_('Discard changes'),reset);
		var save = button(_('Save as template'),function () {
			var name = prompt(_('Name for this radio template'));
			if (!name || !name.trim()) return;
			return rpcCall({action:'save',number:n,name:name.trim(),patch:patch()}).then(update);
		});
		controls.append(apply,clear,save);
		var head = box('rf-line tp-muted',[_('Parameter'),_('Desired'),_('AP readback')].map(function (label) { return E('span',{},[label]); }));
		basic.append(head);
		Object.keys(labels).forEach(function (k,i) {
			var cell = box('stack'), actual = box('rf-actual');
			var line = box('rf-line',[E('span',{},[labels[k]]),cell,actual]);
			fields[k] = {cell:cell,actual:actual,line:line};
			(i < 5 ? basic : extra).append(line);
			if (k === 'kick') extra.append(signalHelp);
		});
		function set(k,v) {
			if (v === row.desired[k]) { delete dirty[k]; delete original[k]; }
			else { if (!(k in dirty)) original[k] = row.desired[k]; dirty[k] = v; }
		}
		function loadTemplates() {
			var items = dev.radio_templates || {};
			var names = Object.keys(items).filter(function (k) { return items[k].number === n; });
			var signature = JSON.stringify(items);
			if (templateKey !== signature) {
				templateKey = signature;
				choices = E('select',{'aria-label':_('Radio template')},names.map(function (k) {
					return E('option',{value:k},[document.createTextNode(k)]);
				}));
				templates.replaceChildren(choices,button(_('Load template'),function () {
					var obj = items[choices.value];
					if (!obj || !canChange) return;
					dirty = {}; original = {};
					Object.keys(obj.patch).forEach(function (k) { set(k,obj.patch[k]); });
				}),button(_('Delete template'),function () {
					if (!confirm(_('Delete template %s?').format(choices.value))) return;
					return rpcCall({action:'delete',name:choices.value}).then(update);
				}));
			}
			templates.hidden = !names.length || !canChange;
		}
		card.sync = function (r,locked) {
			row = r;
			var allowed = r.allowed || {}, desired = r.desired || {}, observed = r.observed || {};
			var hasOptions = Object.keys(allowed).length > 0;
			canChange = edit && hasOptions && dev.apply_status === 'confirmed' && !locked && dev.connected;
			var pending = Object.assign({},desired,dirty), conflict = '';
			signalHelp.hidden = !(pending.reject || pending.kick || allowed.reject || allowed.kick);
			if (pending.mode === 7 && pending.width === 80)
				conflict = _('For 802.11a/n choose a width below 80 MHz.');
			else if (pending.mode === 5 && pending.width !== 20)
				conflict = _('For 802.11b/g choose 20 MHz.');
			else if (dirty.enabled === false && (dev.radio_status || []).some(function (other) {
				return other.radio_id !== n && other.desired && other.desired.enabled === false;
			})) conflict = _('Keep at least one radio enabled.');
			var clients = (dev.stations || []).filter(function (s) { return s.radio === n; }).length;
			var clientSummary = r.reported_clients != null && r.reported_clients !== clients ?
				_('AP client count %s · Listed clients %s').format(r.reported_clients,clients) : _('Clients')+' '+clients;
			var name = r.band || _('Radio')+' '+n;
			rescan.hidden = !(r.rescan_in > 0);
			rescan.textContent = rescan.hidden ? '' :
				_('Just configured. If the SSID is missing, scan again in %s s before rebuilding.').format(r.rescan_in);
			title.replaceChildren(E('strong',{},[name]),cards.badge(conditions[r.condition] || _('AP report received'),
				['missing_ssid','mismatch'].includes(r.condition) ? 'bad' : r.condition ? 'neutral' : 'good'));
			var ack = r.ack && (r.ack.code === 0 ? _('Acknowledged') : r.ack.code == null ? _('Timed out') : _('AP result code %s').format(r.ack.code));
			report.textContent = [_('Radio')+' '+n,ack || _('No radio acknowledgement'),
				r.observed_at ? _('Last report')+' '+new Date(r.observed_at*1000).toLocaleTimeString() : '',
				r.reported_wlans == null ? '' : 'WLAN '+r.reported_wlans,
				dev.connected && r.condition !== 'disabled' ? clientSummary : ''].filter(Boolean).join(' · ');
			ssids.replaceChildren.apply(ssids,(r.ssids || []).map(function (w) {
				var desc = [w.ssid,w.hidden ? _('Hidden') : '',w.vlan ? 'VLAN '+w.vlan : ''].filter(Boolean);
				if (w.reported != null) desc.push(w.reported ? _('WLAN reported by AP') : _('SSID missing from AP report'));
				if (w.reported_clients != null) desc.push(_('Clients')+' '+w.reported_clients);
				if (w.last_replay) desc.push(w.last_replay.code === 0 ? _('SSID replay acknowledged') :
					w.last_replay.code == null ? _('Timed out') : _('AP result code %s').format(w.last_replay.code));
				else if (w.listed_at_join === false && w.reported == null && !['disabled','waiting'].includes(r.condition)) desc.push(_('Absent from the pre-configuration inventory'));
				return box(w.reported === false ? 'problem' : 'muted',[document.createTextNode(desc.join(' · '))]);
			}));
			Object.keys(fields).forEach(function (k) {
				var field = fields[k], opts = allowed[k] || [], value = k in dirty ? dirty[k] : desired[k];
				field.actual.textContent = format(k,observed[k]);
				var sig = JSON.stringify([edit,opts,desired[k],name]);
				if (field.signature !== sig) {
					field.signature = sig;
					field.select = null;
					if (edit && opts.length > 1 && desired[k] != null) {
						var values = opts.slice();
						if (!values.includes(desired[k])) values.unshift(desired[k]);
						var input = E('select',{'aria-label':name+' '+labels[k],change:function () {
							set(k,values[input.selectedIndex]); refresh();
						}},values.map(function (v,i) { return E('option',{value:i},[format(k,v)]); }));
						field.select = input; field.values = values;
						field.cell.replaceChildren(input);
					} else field.cell.textContent = desired[k] == null ? '—' : format(k,desired[k]);
				}
				if (field.select) {
					field.select.disabled = !canChange || (k !== 'enabled' && (!desired.enabled || dirty.enabled === false)) ||
						(k === 'enabled' && Object.keys(dirty).some(function (key) { return key !== 'enabled'; }));
					field.select.selectedIndex = field.values.indexOf(value);
				}
				field.line.classList.toggle('tp-rf-changed', k in dirty);
				field.line.hidden = !r.desired && observed[k] == null && !['mode','channel','power'].includes(k);
			});
			advanced.hidden = !r.desired;
			var changed = !!Object.keys(dirty).length;
			repair.hidden = !edit || !dev.connected || locked || !r.can_repair || changed;
			if (!repair.hidden && r.condition === 'missing_ssid' && previousCondition !== r.condition) repair.open = true;
			previousCondition = repair.hidden ? null : r.condition;
			rebuild.disabled = busy || repair.hidden;
			controls.hidden = !edit || (!hasOptions && !changed);
			save.disabled = !canChange || !changed || busy || !!conflict;
			apply.disabled = save.disabled || r.can_apply === false;
			clear.disabled = !changed || busy;
			loadTemplates();
			var missing = (dev.radio_status || []).find(function (other) { return other.condition === 'missing_ssid'; });
			hint.hidden = !conflict && !repair.hidden && r.condition === 'missing_ssid';
			hint.className = conflict ? 'tp-problem' : 'tp-muted';
			hint.textContent = conflict || (hasOptions && edit ? _('Only verified settings can be changed. Templates contain the changed fields only.') :
				_('Read-only. Radio controls require a supported AP, firmware and active dual-band configuration.'));
			if (!conflict && canChange && r.can_apply === false)
				hint.textContent = missing ? [missing.band, conditions.missing_ssid,
					changed && r.can_repair && r.condition === 'missing_ssid' ? _('Discard changes') : ''].filter(Boolean).join(' · ') :
					_('Waiting for current AP radio reports');
		};
		return card;
	}
	function refresh() {
		var t = dev.radio_transaction, locked = t && !['confirmed','rolled_back','repaired'].includes(t.phase);
		transaction(t);
		var data = dev.radio_status || [];
		sub.textContent = data.length ? _('AP reports show mode, channel and power. An acknowledgement does not prove an SSID is visible.') :
			_('No radio data. Check the AP connection and controller version.');
		var ids = data.map(function (r) { return r.radio_id; });
		bands.forEach(function (node,n) { if (!ids.includes(n)) { node.remove(); bands.delete(n); } });
		data.forEach(function (row) {
			var n = row.radio_id;
			if (!bands.has(n)) { var node = band(n); bands.set(n,node); grid.append(node); }
			bands.get(n).sync(row,locked);
		});
	}
	pane.refresh = refresh;
	refresh();
	return pane;
}

return baseclass.extend({panel:panel,format:format});
