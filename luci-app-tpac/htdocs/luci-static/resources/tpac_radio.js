'use strict';
'require baseclass';
'require rpc';
'require tpac_ui as cards';
'require tpac_i18n as tr';

var command = rpc.declare({object:'tpac',method:'radio',params:['identity','options'],expect:{}});
var query = rpc.declare({object:'tpac',method:'aps',expect:{}});
var bandId = 0;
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
	if (key === 'channel' && value === 0) return _('Automatic (AP)');
	if (typeof value === 'boolean') return value ? _('Enabled') : _('Disabled');
	if (key === 'mode' && modes[value]) return '802.11' + modes[value];
	if (key === 'max_clients' && value === 256) return _('AP default');
	if (key === 'reject' || key === 'kick') return value ? value + ' dBm' : _('Disabled');
	return String(value) + ({power:' dBm',width:' MHz',beacon:' TU',rts:' B'}[key] || '');
}

function accepts(spec,value) {
	if (Array.isArray(spec)) return spec.includes(value);
	return !!spec && Number.isInteger(value) && (value === spec.default || value >= spec.min && value <= spec.max);
}

function panel(dev) {
	var box = cards.box, id = dev.identity || dev.base_mac, edit = L.hasViewPermission() === true;
	var pane = box('column tp-rf-pane'), note = E('div',{role:'status'}), banner = box('rf-banner'), grid = box('rf-grid');
	var busy = false, bands = new Map(), stamp = '', timer, firstPoll = true;
	var sub = box('muted');
	banner.setAttribute('role','status');
	var fallback = box('rf-fallback');
	pane.append(sub,banner,note,grid,fallback);
	function status(text,error) {
		note.className = error ? 'tp-problem' : 'tp-muted';
		note.textContent = text;
		note.hidden = !text;
	}
	status('');
	function button(label,handler,primary) {
		return E('button',{type:'button','class':'btn cbi-button'+(primary?' cbi-button-action':''),
			click:function () {
				if (!edit || busy || this.disabled) return;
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
			var rf = (dev.radio_status || []).find(function (r) { return r.radio_id === t.number; });
			var title = (rf && rf.band || _('Radio') + ' ' + t.number) + ' · ' + (phases[t.phase] || t.phase);
			if (t.reason !== 'operator' && reasons[t.reason]) title += ' · ' + reasons[t.reason];
			if (t.slot) {
				var wlan = ((rf && rf.ssids) || []).find(function (w) { return w.slot === t.slot; });
				title += ' · ' + (wlan ? wlan.ssid : t.slot);
			}
			var done = ['confirmed','rolled_back','repaired'].includes(t.phase);
			var bad = t.phase === 'recovery_failed' || ['rejected','timeout','mismatch','interrupted','storage'].includes(t.reason);
			banner.className = 'tp-rf-banner '+(bad ? 'tp-bad' : done ? 'tp-good' : 'tp-warn');
			var row = box('row',[cards.icon(bad ? 'alert' : done ? 'check' : 'pulse'),
				E('strong',{},[document.createTextNode(title)]),box('rf-timer')]);
			function act(name,label,primary) {
				row.append(button(label,function () {
					if (name === 'recover' && !confirm(_('Reconnect the AP and restore the last verified settings?'))) return;
					return rpcCall({action:name, token:t.token}).then(update);
				},primary));
			}
			if (edit && dev.connected && t.phase === 'confirming') act('confirm',_('Keep settings'),true);
			if (edit && ['applying','verifying','confirming'].includes(t.phase)) act('rollback',_('Restore previous settings'));
			if (edit && t.phase === 'recovery_failed' && dev.connected) act('recover',_('Retry recovery'));
			// The controller remembers the last result. Do not announce a
			// previous success as a new notification on every page load.
			banner.hidden = firstPoll && done && !bad;
			if (done) row.append(E('button',{type:'button','class':'tp-rf-dismiss','aria-label':_('Close'),
				click:function () { banner.hidden = true; }},[cards.icon('close')]));
			banner.replaceChildren(row);
			if (!done && t.diff && Object.keys(t.diff).length) banner.append(box('muted',[summary(t.diff)]));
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
		var fields = {}, dirty = {}, original = {}, automatic = {}, row, canChange, templateKey, choices;
		var current = '', review = null, lastFocus, names, ssidKey, clientText;
		var title = E('strong'), count = box('rf-clients'), state = box('rf-condition');
		var readonly = box('rf-readonly',[_('Read-only'),cards.hint(_('Radio controls'),
			edit ? _('Read-only. Radio controls require a supported AP, firmware and active dual-band configuration.') :
				_('You have read-only access.'))]);
		var power = E('button', {type:'button',role:'switch','class':'tp-power',click:function () {
			if (!power.disabled) { set('enabled',!selected('enabled')); refresh(); }
		}}, [E('span',{'class':'tp-track','aria-hidden':'true'})]);
		var restore = E('button',{type:'button','class':'tp-rf-tool tp-rf-reset',title:_('Restore defaults'),
			'aria-label':_('Restore defaults'),click:function () {
				if (busy || restore.disabled || restore.hidden) return;
				automatic = {};
				Object.keys(row.defaults).forEach(function (k) {
					if (k !== 'enabled' && row.desired[k] != null && accepts(row.allowed[k],row.defaults[k])) set(k,row.defaults[k]);
				});
				linkMode();
				refresh();
			}},[cards.icon('reset')]);
		var heading = box('rf-heading',[box('rf-band',[cards.icon('wifi'),title]),count,readonly,restore,power]);
		var ssids = box('rf-networks'), rescan = box('rf-rescan'), alert = E('div',{'class':'tp-rf-alert',role:'status'});
		var basic = box('rf-fields'), advanced = box('rf-fields'), report = box('rf-report');
		var extra = box('rf-extra',[advanced]);
		var controls = box('rf-actions'), templates = box('rf-templates'), promptArea = box('rf-review');
		promptArea.hidden = true;
		var form = box('rf-form'), statusDetails = box('rf-diagnostics'), toolbar = box('rf-toolbar');
		var uid = 'tp-rf-' + (++bandId) + '-';
		function tool(label,icon,fn) {
			return E('button',{type:'button','class':'tp-rf-tool',click:fn},[cards.icon(icon),label]);
		}
		function toggle(label,key,icon,part) {
			var btn = tool(label,icon,function () {
				current = current === key ? '' : key;
				refresh();
			});
			part.id = uid + key;
			btn.setAttribute('aria-controls',part.id);
			return btn;
		}
		var more = toggle(_('Advanced settings'),'advanced','down',extra);
		var detail = toggle(_('AP report'),'report','pulse',statusDetails);
		var repair = tool(_('Rebuild SSIDs'),'refresh',function () {
			if (busy || repair.disabled || repair.hidden) return;
			showReview('repair',repair,{ssids:names});
		});
		repair.setAttribute('aria-label',_('Rebuild SSIDs on this radio'));
		var tools = box('rf-tools',[detail,repair]);
		toolbar.append(more,tools);
		var meta = box('rf-report-meta'), inventory = box('rf-inventory');
		var lastReport = E('span'), reportHint = cards.hint(_('About AP reports'),'');
		var source = box('rf-source',[lastReport,reportHint]);
		var absentLabel = E('summary'), absentRows = box('rf-absent-rows');
		var absent = E('details',{'class':'tp-rf-absent'},[absentLabel,absentRows]);
		var reportKey;
		statusDetails.append(box('rf-readback',[source,meta]),report,inventory,absent);
		form.append(basic,toolbar,extra,statusDetails,templates,controls);
		var card = box('rf-card',[
			box('rf-main',[heading,state,ssids,rescan]),
			box('rf-content',[form,promptArea,alert])
		]);
		card.setAttribute('role','group');
		function selected(k) { return k in dirty ? dirty[k] : row.desired && row.desired[k]; }
		function set(k,v) {
			if (v === row.desired[k]) { delete dirty[k]; delete original[k]; }
			else { if (!(k in dirty)) original[k] = row.desired[k]; dirty[k] = v; }
		}
		function linkMode(explicit) {
			// Undo only previous automatic changes. Preserve manual choices across mode switches.
			Object.keys(automatic).forEach(function (k) { set(k,automatic[k]); });
			automatic = {};
			var rule = (row.mode_rules || {})[selected('mode')];
			if (!rule) return;
			function adjust(k,v) {
				if (selected(k) == null || selected(k) === v || (explicit && k in explicit)) return;
				automatic[k] = selected(k);
				set(k,v);
			}
			if (rule.width.length && !rule.width.includes(selected('width')))
				adjust('width',Math.max.apply(null,rule.width));
			Object.keys(rule.force).forEach(function (k) { adjust(k,rule.force[k]); });
		}
		function patch() {
			var result = {};
			Object.keys(dirty).forEach(function (k) {
				if (!row.desired || row.desired[k] !== original[k]) throw new Error(_('Radio settings changed, preview again'));
				result[k] = dirty[k];
			});
			return result;
		}
		function discard() { automatic = {}; dirty = {}; original = {}; }
		function reset() { discard(); refresh(); }
		function closeReview(focus) {
			review = null;
			promptArea.replaceChildren();
			promptArea.hidden = true;
			form.hidden = false;
			if (focus && lastFocus && lastFocus.focus) lastFocus.focus();
		}
		function showReview(action,origin,data) {
			lastFocus = origin;
			var send, body = box('rf-diff'), label, field, affected;
			var cancel = tool(_('Cancel'),'left',function () {
				if (busy) return;
				closeReview(true); refresh();
			});
			if (action === 'save') {
				field = E('input',{type:'text',autocomplete:'off',placeholder:_('Name for this radio template'),
					'aria-label':_('Name for this radio template'),keydown:function (e) {
						if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); send.click(); }
					}});
				label = _('Save as template');
				body.append(field);
			} else if (action === 'apply') {
				label = _('Try settings');
				Object.keys(data.diff).forEach(function (k) {
					body.append(box('rf-change',[E('span',{},[labels[k]]),
						box('rf-values',[format(k,data.diff[k][0]),cards.icon('arrow'),E('strong',{},[format(k,data.diff[k][1])])])]));
				});
			} else label = _('Rebuild SSIDs on this radio');
			if (action !== 'save') {
				if (action === 'apply' && data.diff.wmm && !data.diff.wmm[1])
					body.append(box('rf-caution',[cards.icon('alert'),help.wmm]));
				affected = box('rf-affected');
				body.append(box('rf-change',[_('Affected SSIDs'),affected]));
				body.append(box('rf-caution',[cards.icon('alert'),E('span',{},[action === 'apply' ?
					_('Wi-Fi may disconnect. Once prompted, confirm within 120 seconds or settings revert.') :
					_('Clients on this band will disconnect briefly.')])]));
			}
			send = button(label,function () {
				if (!review || review.send !== send) return;
				var opts = {action:action,number:n};
				if (action === 'save') {
					opts.name = field.value.trim();
					if (!opts.name) { field.focus(); return; }
					opts.patch = patch();
				} else {
					if (!dev.connected || JSON.stringify(names) !== JSON.stringify(data.ssids))
						throw new Error(_('Radio settings changed, preview again'));
					opts.ssids = data.ssids;
					if (action === 'apply') {
						opts.diff = data.diff;
						opts.patch = patch();
					}
				}
				return rpcCall(opts).then(function () {
					if (action === 'apply') discard();
					closeReview(false);
					return update();
				});
			},true);
			review = {action:action,send:send,data:data,affected:affected};
			promptArea.replaceChildren(body,box('rf-actions',[cancel,send]));
			form.hidden = true;
			promptArea.hidden = false;
			ssidKey = null;
			refresh();
			if (!review) return;
			if (field) field.focus();
			else if (cancel.focus) cancel.focus();
		}
		promptArea.onkeydown = function (e) {
			if (e.key === 'Escape' && !busy) { e.preventDefault(); closeReview(true); refresh(); }
		};
		function preview() {
			var values = patch();
			if (!Object.keys(values).length) return;
			return rpcCall({action:'preview',number:n,patch:values}).then(function (v) {
				if (v.phase === 'unchanged') { reset(); return; }
				if (JSON.stringify(values) !== JSON.stringify(patch()) || JSON.stringify(names) !== JSON.stringify(v.ssids))
					throw new Error(_('Radio settings changed, preview again'));
				showReview('apply',apply,v);
			});
		}
		var apply = button(_('Preview changes'),preview,true);
		var clear = tool(_('Discard changes'),'close',function () { if (!busy) reset(); });
		var save = tool(_('Save as template'),'bookmark',function () {
			if (!busy && !save.disabled) showReview('save',save,{});
		});
		controls.append(clear,save,apply);
		var help = {
			reject:_('Block new connections below this signal level.'),
			kick:_('Clients below this level may disconnect. On some APs this also affects local roaming. Test at the edge of coverage.'),
			beacon:_('Time between beacons. One TU is 1.024 ms.'),
			max_clients:_('Per radio. Leave blank for AP default.'),
			wmm:_('Modes with 802.11n or 802.11ac require WMM.'),
			short_gi:_('A shorter guard interval can improve throughput. Disabled in 802.11b/g mode.'),
			dtim:_('Beacon intervals between multicast delivery notifications.'),
			rts:_('Frame size threshold for RTS/CTS, in bytes.')
		};
		var columns = box('rf-line tp-rf-columns',[_('Parameter'),_('Desired'),_('AP readback')].map(function (c) {
			return E('span',{},[c]);
		}));
		['enabled','channel','width','mode','power','reject','kick','beacon','max_clients','dtim','rts','wmm','short_gi'].forEach(function (k) {
			var cell = box('rf-control'), actual = E('span'), desired = E('span'), delta = E('span',{'class':'tp-rf-delta'});
			var label = E('label',{'for':uid+k},[labels[k]]);
			var line = box('rf-field',[box('rf-caption',[label,help[k] ? cards.hint(labels[k],help[k]+(['max_clients','wmm','short_gi','dtim','rts'].includes(k) ?
				'\n'+_('These settings have no independent AP readback. Test before keeping them.') : '')) : '',delta]),cell]);
			var readback = box('rf-line',[E('span',{},[labels[k]]),desired,actual]);
			fields[k] = {cell:cell,actual:actual,desired:desired,line:line,delta:delta,label:label,readback:readback};
			if (k === 'enabled') return;
			if (['channel','width','mode','power'].includes(k)) basic.append(line);
			else if (help[k]) advanced.append(line);
		});
		function arrangeReport(r) {
			var live = [], unavailable = [];
			Object.keys(fields).forEach(function (k) {
				if (fields[k].readback.hidden) return;
				(r.observed && r.observed[k] != null ? live : unavailable).push(k);
			});
			var key = JSON.stringify([live,unavailable]);
			if (key === reportKey) return;
			reportKey = key;
			report.replaceChildren(columns);
			absentRows.replaceChildren();
			live.forEach(function (k) { report.append(fields[k].readback); });
			unavailable.forEach(function (k) { absentRows.append(fields[k].readback); });
			absentLabel.textContent = _('Not reported')+' ('+unavailable.length+')';
			absent.hidden = !unavailable.length;
			report.hidden = !live.length;
		}
		function loadTemplates() {
			var items = dev.radio_templates || {};
			var keys = Object.keys(items).filter(function (k) { return items[k].number === n; });
			var signature = JSON.stringify(items);
			if (templateKey !== signature) {
				templateKey = signature;
				var previous = choices && choices.value;
				choices = E('select',{'aria-label':_('Radio template')},keys.map(function (k) {
					return E('option',{value:k},[document.createTextNode(k)]);
				}));
				if (keys.includes(previous)) choices.value = previous;
				templates.replaceChildren(choices,button(_('Load template'),function () {
					var obj = items[choices.value];
					if (!obj || !canChange) return;
					if (Object.keys(dirty).length && !confirm(_('Replace unsaved changes with this template?'))) return;
					discard();
					Object.keys(obj.patch).forEach(function (k) { set(k,obj.patch[k]); });
					if ('mode' in obj.patch) linkMode(obj.patch);
					if (Object.keys(obj.patch).some(function (k) { return help[k]; })) current = 'advanced';
				}),button(_('Delete template'),function () {
					if (!confirm(_('Delete template %s?').format(choices.value))) return;
					return rpcCall({action:'delete',name:choices.value}).then(update);
				}));
			}
			templates.hidden = !keys.length || !canChange;
		}
		function syncNetworks(r) {
			var slots = dev.apply_slots || {}, counts = new Map();
			(dev.stations || []).forEach(function (client) {
				counts.set(client.slot,(counts.get(client.slot) || 0)+1);
			});
			var sig = JSON.stringify([r.ssids,r.condition,dev.connected,slots,Array.from(counts),dev.assigned_vlans]);
			if (ssidKey === sig) return;
			ssidKey = sig;
			ssids.replaceChildren();
			inventory.replaceChildren();
			if (!(r.ssids || []).length && edit && dev.connected && r.desired)
				ssids.append(E('a',{'class':'tp-link',href:L.url('admin','services','tpac','profiles')+'#new',
					target:'_blank',rel:'noopener'},[cards.icon('wifi'),_('Add wireless network')]));
			var affected = review && review.affected;
			if (affected) affected.replaceChildren();
			(r.ssids || []).forEach(function (w) {
				var display = [w.ssid,w.hidden ? _('Hidden') : '',w.vlan ? 'VLAN '+w.vlan : ''].filter(Boolean).join(' · ');
				var missing = w.reported === false;
				function item() {
					var name = E('span',{'class':'tp-rf-ssid'+(missing?' tp-problem':'')},[document.createTextNode(display)]);
					if (missing) name.append(cards.icon('alert'));
					if (w.reported_clients != null) name.title = _('Clients')+' '+w.reported_clients;
					return name;
				}
				var slot = slots[w.slot] || {}, labels = [];
				var vlan = w.vlan != null ? w.vlan : (dev.assigned_vlans || {})[w.slot];
				if (w.hidden) labels.push(cards.badge(_('Hidden')));
				if (vlan) labels.push(cards.vlanBadge(vlan));
				if (slot.state && !/^(confirmed|succeeded|unchanged)$/.test(slot.state))
					labels.push(cards.badge(tr.state(slot.state,'apply'),cards.tone(slot.state)));
				if (missing) labels.push(cards.badge(conditions.missing_ssid,'bad'));
				var count = counts.get(w.slot) || 0;
				var label = w.reported_clients != null && w.reported_clients !== count ?
					_('AP client count %s · Listed clients %s').format(w.reported_clients,count) : _('Clients')+' '+count;
				if (dev.connected && r.condition !== 'disabled')
					labels.push(E('span',{'class':'tp-joined',title:label,'aria-label':label},
						[cards.icon('clients'),String(count)]));
				var attrs = {'class':'tp-rf-network'}, editable = edit && w.slot && id;
				if (editable) {
					attrs.href = L.url('admin','services','tpac','profiles')+'#'+new URLSearchParams({ap:id,slot:w.slot,ssid:w.ssid});
					attrs.target = '_blank';
					attrs.rel = 'noopener';
					labels.push(cards.icon('edit'));
				}
				var mark = w.reported == null || !dev.connected || r.condition === 'disabled' ? 'unknown' :
					missing ? 'missing' : 'up';
				var dot = mark === 'unknown' ? _('Not reported') : missing ? conditions.missing_ssid : _('WLAN reported by AP');
				var line = E(editable?'a':'div',attrs,[
					E('span',{'class':'tp-rf-mark',title:dot,'aria-label':dot,
						'data-status':mark}),
					E('bdi',{'class':'tp-rf-name'},[document.createTextNode(w.ssid || '—')]),
					box('row tp-rf-tags',labels)
				]);
				ssids.append(line);
				if (slot.message) ssids.append(box('muted',[tr.message(slot.message)]));
				if (affected) affected.append(item());
				var parts = [w.reported == null ? _('Not reported') : missing ? conditions.missing_ssid : _('WLAN reported by AP')];
				if (w.reported_clients != null) parts.push(_('Clients')+' '+w.reported_clients);
				if (w.last_replay) parts.push(w.last_replay.code === 0 ? _('SSID replay acknowledged') :
					w.last_replay.code == null ? _('Timed out') : _('AP result code %s').format(w.last_replay.code));
				else if (w.listed_at_join === false && w.reported == null && !['disabled','waiting'].includes(r.condition))
					parts.push(_('Absent from the pre-configuration inventory'));
				inventory.append(box('rf-change',[document.createTextNode(display),
					E('span',{'class':missing?'tp-problem':'tp-muted'},[parts.join(' · ')])]));
			});
		}
		function syncField(k,r,opts,name) {
			var field = fields[k], desired = (r.desired || {})[k], value = selected(k), actual = (r.observed || {})[k];
			var local = k === 'channel' && value === 0;
			var changed = k in dirty, differs = actual != null && actual !== value && !local;
			field.actual.textContent = format(k,actual);
			field.desired.textContent = desired == null ? '—' : format(k,desired);
			field.actual.className = actual == null ? 'tp-muted' : '';
			field.readback.hidden = desired == null && actual == null && !['mode','channel','power'].includes(k);
			field.readback.classList.toggle('tp-rf-changed',actual != null && desired != null && desired !== actual &&
				!(k === 'channel' && desired === 0));
			if (k === 'enabled') return;
			var modeSwitch = k === 'wmm' || k === 'short_gi';
			var signal = k === 'reject' || k === 'kick';
			var numeric = !Array.isArray(opts) && opts.min != null;
			var sig = JSON.stringify([edit,opts,desired,name]);
			if (field.signature !== sig) {
				field.signature = sig;
				field.cell.replaceChildren();
				field.select = field.input = field.slider = field.tx = null;
				if (edit && numeric && signal && desired != null) {
					var title = name+' '+labels[k];
					var toggle = E('button',{type:'button',id:uid+k,role:'switch','class':'tp-rf-toggle',
						'aria-label':title,click:function () {
							if (!toggle.disabled) adjust(selected(k) ? 0 : Number(slider.value));
						}});
					var slider = E('input',{id:uid+k+'-range',type:'range',min:opts.min,max:opts.max,step:1,
						'aria-label':title+' (dBm)',input:function () {
							if (!slider.disabled) adjust(Number(slider.value));
						}});
					function adjust(next) {
						if (busy || review || !canChange) return;
						var other = k === 'kick' ? 'reject' : 'kick';
						var peer = selected(other), linked = peer;
						if (k === 'kick' && next && (!peer || next > peer)) linked = peer ? next : Math.max(-85,next);
						if (k === 'reject' && peer && (!next || next < peer)) linked = next;
						if (linked !== peer) {
							if (!accepts(r.allowed[other],linked)) { refresh(); return; }
							set(other,linked);
						}
						set(k,next);
						refresh();
					}
					var output = E('output',{'for':slider.id});
					slider.value = String(value || (k === 'kick' ? -90 : -85));
					field.slider = slider;
					field.toggle = toggle;
					field.output = output;
					field.cell.replaceChildren(box('rf-signal',[toggle,slider,output]));
				} else if (edit && numeric && desired != null) {
					var range = opts.min+'–'+opts.max;
					var number = E('input',{id:uid+k,type:'text',inputmode:'numeric',
						'aria-label':name+' '+labels[k]+' '+range,placeholder:opts.default != null ? _('AP default') : range,
						title:range,input:function () {
							if (number.disabled || busy) return;
							var raw = number.value.trim();
							var next = /^\d+$/.test(raw) && Number(raw) !== opts.default ? Number(raw) : NaN;
							if (!raw && opts.default != null) next = opts.default;
							set(k,next);
							refresh();
						}});
					field.input = number;
					field.cell.replaceChildren(number);
				}
				if (k === 'power' && edit && Array.isArray(opts) && opts.includes(desired)) {
					var levels = Array.from(new Set(opts)).sort(function (a,b) { return a-b; });
					var tx = E('input',{id:uid+k,type:'range',min:0,max:levels.length-1,step:1,
						'aria-label':name+' '+labels[k],input:function () {
							if (tx.disabled || busy || review || !canChange) return;
							delete automatic[k];
							set(k,levels[Number(tx.value)]);
							refresh();
						}});
					field.tx = tx;
					field.values = levels;
					field.output = E('output',{'for':tx.id});
					field.cell.replaceChildren(box('rf-signal',[tx,field.output]));
				} else if (desired != null && opts.length && (modeSwitch || (edit && (opts.length > 1 || !opts.includes(desired))))) {
					var values = opts.slice();
					if (!values.includes(desired)) values.unshift(desired);
					var input = E('select',{id:uid+k,'aria-label':name+' '+labels[k],change:function () {
						if (input.disabled || busy || !opts.includes(values[input.selectedIndex])) return;
						delete automatic[k];
						set(k,values[input.selectedIndex]);
						if (k === 'mode') linkMode();
						refresh();
					}},values.map(function (v,i) { return E('option',opts.includes(v) ? {value:i} : {value:i,disabled:true},[format(k,v)]); }));
					field.select = input; field.values = values;
					field.cell.replaceChildren(input);
				}
			}
			if (field.tx) {
				field.tx.disabled = field.values.length < 2 || !canChange || !r.desired.enabled || dirty.enabled === false || busy || !!review;
				field.tx.value = String(field.values.indexOf(value));
				field.tx.setAttribute('aria-valuetext',format(k,value));
				field.output.textContent = format(k,value);
			} else if (field.slider) {
				field.toggle.disabled = !canChange || !r.desired.enabled || dirty.enabled === false || busy || !!review;
				field.toggle.setAttribute('aria-checked',String(!!value));
				field.slider.disabled = field.toggle.disabled || !value;
				if (value) field.slider.value = String(value);
				field.slider.setAttribute('aria-valuetext',format(k,value));
				field.output.textContent = format(k,value);
			} else if (field.input) {
				var inputValue = value === opts.default ? '' : String(value);
				field.input.disabled = !canChange || !r.desired.enabled || dirty.enabled === false || busy || !!review;
				field.input.setAttribute('aria-invalid',String(!accepts(opts,value)));
				if (Number.isInteger(value) && field.input.value !== inputValue) field.input.value = inputValue;
			} else if (field.select) {
				var modeLocked = modeSwitch && opts.length === 1 && opts.includes(value);
				field.select.disabled = modeLocked || !canChange || !r.desired.enabled || dirty.enabled === false || busy || !!review;
				var idx = field.values.indexOf(value);
				if (field.select.selectedIndex !== idx) field.select.selectedIndex = idx;
			} else field.cell.textContent = format(k,desired == null ? actual : value);
			field.delta.hidden = !(changed || differs || local) || desired == null;
			field.delta.textContent = field.delta.hidden ? '' : local && changed ?
				_('The AP selects a channel locally. Applying this setting briefly interrupts this band.') :
				(differs || local ? _('Current %s').format(format(k,actual)) :
				_('Was %s').format(format(k,desired)));
			field.line.classList.toggle('tp-rf-changed',changed);
			field.line.classList.toggle('tp-rf-mismatch',!changed && differs);
			// Keep unknown fields in the report instead of repeating the
			// same "Not reported" label across a read-only card.
			field.line.hidden = desired == null && actual == null;
		}
		card.sync = function (r,locked) {
			row = r;
			var allowed = r.allowed || {}, desired = r.desired || {};
			var hasOptions = Object.keys(allowed).length > 0;
			names = (r.ssids || []).map(function (w) { return w.ssid; });
			canChange = edit && hasOptions && dev.apply_status === 'confirmed' && !locked && dev.connected;
			var pending = Object.assign({},desired,dirty), conflict = '', changed = !!Object.keys(dirty).length;
			var available = Object.assign({},allowed), rule = (r.mode_rules || {})[pending.mode];
			if (rule) {
				available.width = rule.width;
				Object.keys(rule.force).forEach(function (k) { available[k] = [rule.force[k]]; });
			}
			var invalid = Object.keys(dirty).find(function (k) {
				return allowed[k] && allowed[k].min != null && !accepts(allowed[k],dirty[k]);
			});
			var stale = Object.keys(dirty).some(function (k) {
				return desired[k] !== original[k] || !accepts(allowed[k],dirty[k]);
			});
			if (invalid) conflict = labels[invalid]+' · '+allowed[invalid].min+'–'+allowed[invalid].max;
			else if (stale) conflict = _('Radio settings changed, preview again');
			else if (changed && pending.enabled && allowed.channel && !allowed.channel.includes(pending.channel))
				conflict = _('Channel unavailable on this AP');
			else if (pending.mode === 7 && pending.width === 80)
				conflict = _('For 802.11a/n choose a width below 80 MHz.');
			else if (pending.mode === 5 && pending.width !== 20)
				conflict = _('For 802.11b/g choose 20 MHz.');
			else if (changed && pending.enabled && r.mode_rules && Object.keys(available).some(function (k) {
				// The controller includes corrections to inherited legacy flags in its preview.
				if (rule && k in rule.force && !(k in dirty)) return false;
				return pending[k] != null && !accepts(available[k],pending[k]);
			})) conflict = _('Incompatible radio settings');
			else if (dirty.enabled === false && (dev.radio_status || []).some(function (other) {
				return other.radio_id !== n && other.desired && other.desired.enabled === false;
			})) conflict = _('Keep at least one radio enabled.');
			var clients = (dev.stations || []).filter(function (s) { return s.radio === n; }).length;
			var name = r.band || _('Radio')+' '+n;
			title.textContent = name;
			card.setAttribute('aria-label',name);
			card.classList.toggle('tp-green',r.band === '2.4 GHz');
			card.classList.toggle('tp-blue',r.band === '5 GHz');
			var disabled = r.condition === 'disabled';
			var difference = r.reported_clients != null && r.reported_clients !== clients;
			var message = difference ? _('AP client count %s · Listed clients %s').format(r.reported_clients,clients) : _('Clients')+' '+clients;
			if (clientText !== message) {
				clientText = message;
				count.replaceChildren(cards.icon('clients'),String(clients));
				count.setAttribute('aria-label',message);
				count.title = message;
			}
			count.hidden = !dev.connected || disabled;
			readonly.hidden = edit && hasOptions || !dev.connected || locked;
			var resetKeys = Object.keys(r.defaults || {}).filter(function (k) {
				return k !== 'enabled' && desired[k] != null && accepts(allowed[k],r.defaults[k]);
			});
			restore.hidden = !edit || !resetKeys.length;
			restore.disabled = !canChange || !desired.enabled || 'enabled' in dirty || busy || !!review ||
				!resetKeys.some(function (k) { return selected(k) !== r.defaults[k]; });
			power.hidden = !edit || !allowed.enabled || allowed.enabled.length < 2 || desired.enabled == null;
			power.disabled = !canChange || busy || !!review || Object.keys(dirty).some(function (k) { return k !== 'enabled'; });
			power.setAttribute('aria-label',name+' '+labels.enabled);
			power.setAttribute('aria-checked',String(!!pending.enabled));
			power.classList.toggle('tp-rf-changed','enabled' in dirty);
			var missing = (r.ssids || []).filter(function (w) { return w.reported === false; });
			var issue = missing.length || r.condition === 'missing_ssid';
			var condition = issue ? conditions.missing_ssid : conditions[r.condition];
			var stateText = [condition,dev.connected && !disabled && difference ? message : ''].filter(Boolean);
			if ('enabled' in dirty) stateText = [labels.enabled+'  '+format('enabled',desired.enabled)+' → '+format('enabled',dirty.enabled)];
			state.textContent = stateText.join(' · ');
			state.className = 'tp-rf-condition '+(issue || r.condition === 'mismatch' ? 'tp-problem' : 'tp-muted');
			state.hidden = !stateText.length;
			rescan.hidden = !(r.rescan_in > 0) || !dev.connected || disabled;
			rescan.textContent = rescan.hidden ? '' : _('If missing, scan again in %s s.').format(r.rescan_in);
			var ack = r.ack && (r.ack.code === 0 ? _('Acknowledged') : r.ack.code == null ? _('Timed out') : _('AP result code %s').format(r.ack.code));
			lastReport.textContent = r.observed_at ? _('Last report')+' '+
				new Date(r.observed_at*1000).toLocaleTimeString([],{hourCycle:'h23'}) : _('Not reported');
			meta.textContent = ack || '';
			meta.hidden = !ack;
			meta.classList.toggle('tp-problem',!!r.ack && r.ack.code !== 0);
			reportHint.setMessage([_('Radio')+' '+n,r.reported_wlans == null ? '' : 'WLAN '+r.reported_wlans,
				ack ? '' : _('No radio acknowledgement')].filter(Boolean).join(' · ')+'\n'+
				_('AP reports show mode, channel and power. An acknowledgement does not prove an SSID is visible.'));
			syncNetworks(r);
			var mayRepair = edit && dev.connected && !locked && r.can_repair && !changed;
			if (review && (locked || !dev.connected || conflict || review.action === 'repair' && !mayRepair ||
				review.action !== 'repair' && !canChange ||
				review.data.ssids && JSON.stringify(review.data.ssids) !== JSON.stringify(names))) {
				closeReview(false);
				if (!locked && !conflict) status(_('Radio settings changed, preview again'),true);
			}
			if (review) review.send.disabled = busy || review.action === 'apply' && r.can_apply === false;
			ssids.hidden = !!(review && review.affected);
			Object.keys(fields).forEach(function (k) { syncField(k,r,available[k] || [],name); });
			basic.hidden = ['channel','width','mode','power'].every(function (k) { return fields[k].line.hidden; });
			arrangeReport(r);
			more.hidden = Object.keys(help).every(function (k) { return fields[k].line.hidden; });
			extra.hidden = current !== 'advanced' || more.hidden;
			statusDetails.hidden = current !== 'report';
			more.setAttribute('aria-expanded',String(!extra.hidden));
			detail.setAttribute('aria-expanded',String(!statusDetails.hidden));
			repair.hidden = !mayRepair;
			repair.disabled = busy || !mayRepair;
			repair.classList.toggle('tp-rf-needed',!!issue);
			controls.hidden = !edit || !changed;
			save.disabled = !canChange || !changed || busy || !!conflict;
			apply.disabled = save.disabled || r.can_apply === false;
			clear.disabled = !changed || busy;
			loadTemplates();
			var warning = conflict;
			if (!warning && changed && canChange && r.can_apply === false) {
				var other = (dev.radio_status || []).find(function (v) { return v.condition === 'missing_ssid'; });
				warning = other ? [other.band,conditions.missing_ssid,issue ? _('Discard changes') : ''].filter(Boolean).join(' · ') :
					_('Waiting for current AP radio reports');
			}
			alert.className = 'tp-rf-alert '+(conflict ? 'tp-problem' : 'tp-muted');
			alert.textContent = warning;
			alert.hidden = !warning;
		};
		return card;
	}
	function refresh() {
		var t = dev.radio_transaction, locked = !!t && !['confirmed','rolled_back','repaired'].includes(t.phase);
		transaction(t);
		firstPoll = false;
		var data = dev.radio_status || [];
		sub.hidden = !!data.length;
		sub.textContent = data.length ? '' :
			_('No radio data. Check the AP connection and controller version.');
		// Keep pending operations and unsupported APs visible without repeating SSIDs.
		var covered = new Set(), other = {};
		data.forEach(function (r) { (r.ssids || []).forEach(function (w) { covered.add(w.slot); }); });
		Object.entries(dev.apply_slots || {}).forEach(function (entry) {
			var slot = entry[1];
			if (!covered.has(entry[0]) && !(slot.op === 'delete' && slot.state === 'succeeded'))
				other[entry[0]] = slot;
		});
		fallback.hidden = !Object.keys(other).length;
		if (!fallback.hidden) fallback.replaceChildren(cards.networks(Object.assign({},dev,{apply_slots:other,radio_status:[]})));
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
