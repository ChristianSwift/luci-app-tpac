'use strict';
'require baseclass';
'require rpc';
'require ui';
'require tpac_ui as cards';
'require tpac_i18n as tr';

var box = cards.box;
var read = rpc.declare({object:'tpac', method:'operations', expect:{}});
var write = rpc.declare({object:'tpac', method:'fleet', params:['action','payload'], expect:{}});
var diagnostic = rpc.declare({object:'tpac', method:'diagnostics', params:['action','payload'], expect:{}});
var states = {
	ready:_('Ready'), unchanged:_('Unchanged'), offline:_('Offline'), conflict:_('Conflict'), unsupported:_('Unsupported'),
	queued:_('Queued'), sending:_('Sending'), sent:_('Sent'), verifying:_('Checking AP reports'),
	verify:_('Check connectivity'), confirming:_('Confirm trial'), committing:_('Saving on AP'),
	rolling_back:_('Rolling back'), checking_restore:_('Checking restoration'), recovery_failed:_('Recovery failed'),
	pilot_check:_('Review pilot AP'), succeeded:_('Verified'), completed:_('Completed'), partial:_('Partially completed'),
	cancelled:_('Cancelled'), rolled_back:_('Rolled back'), failed:_('Failed'), paused:_('Paused'),
	interrupted:_('Interrupted'), skipped:_('Skipped'), clock:_('Waiting for clock synchronization'),
	confirmed:_('Confirmed'), led_trial:_('Testing LED'), busy:_('Busy'), local_policy:_('Individual timer or radio link'),
	overridden:_('Higher priority rule'), missing_report:_('No AP report'), applying:_('Applying'), restoring_tag:_('Restoring configuration tag'),
	cancelling:_('Cancelling'), recovering:_('Recovering'), rejoining:_('Reconnecting'),
	controller_only:_('Controller settings only')
};
var names = {enabled:_('Enabled'), width:_('Channel width'), mode:_('Wireless mode'), power:_('Transmit power'),
	channel:_('Channel'), beacon:'Beacon', reject:_('Weak signal rejection'), kick:_('Weak signal removal'),
	short_gi:'Short GI', wmm:'WMM', rts:'RTS', dtim:'DTIM', max_clients:_('Maximum clients'),
	unattended:_('Unattended changes'), frozen:_('Freeze suggestions'), allow_width:_('Allow narrower channels'), interval:_('Recalculate'),
	channels:_('Allowed channels'), powers:_('Allowed power levels'), maintenance:_('Maintenance window')};
var reasons = {
	manual:_('Manual settings'), frozen:_('Suggestions frozen'), one_block:_('All primary channels share one block'),
	missing_measurement:_('No recent survey'), expired:_('Survey expired'), missing_neighbors:_('Neighbor scan missing'),
	floorplan_estimate:_('Predicted from the floor plan'), external_unknown:_('External channel use unknown'),
	uplink_unknown:_('Client uplink not measured'), survey_disagrees:_('Prediction differs by at least 10 dB. Using the survey'),
	incomplete_window:_('Not all channels were measured in this window'), unknown_secondary:_('Unknown secondary channel'),
	keep_current:_('No significant improvement'), keep_power:_('Keep transmit power'), less_overlap:_('Less overlap'),
	less_busy:_('Lower channel utilization'), lower_capacity:_('Narrower channels reduce peak throughput'),
	excess_overlap:_('Reduce overlap'), coverage_gap:_('Improve edge coverage'), weak_uplink:_('Weak client uplink'),
	radio_unavailable:_('Radio unavailable for a trial'), unverified_state:_('Waiting for current AP radio reports'),
	neighbor_changed:_('Neighbor settings changed'), no_candidates:_('No permitted candidates'),
	missing_coverage:_('No matching coverage measurements'), not_authorized:_('Not authorized'),
	unverified_firmware:_('Not verified for this AP and firmware'), outside_window:_('Outside the maintenance window'),
	more_windows_needed:_('Three comparable windows required'), missing_probes:_('No independent client probes'),
	ap_local_channel:_('The AP manages this channel locally'),
	cooldown:_('Cooling down'), daily_limit:_('Daily limit reached'), network_mismatch:_('Network settings differ'),
	window_ending:_('Too little time remains in the window'), active_clients:_('Waiting for an idle band or a paired probe'),
	live_survey_required:_('Waiting for a fresh probe survey'), trial_active:_('Another trial is in progress'),
	width_locked:_('Turn off automatic width changes for unattended operation'),
	incomplete_policy:_('Select automatic channel or power, a recalculation interval and a maintenance window'),
	clock_not_ready:_('Waiting for clock synchronization'), paused:_('Optimization paused'),
	ssid_bytes_mismatch:_('SSID bytes differ on air'), mac_denied:_('Target network denies this MAC address'),
	ping_pong:_('Recent back-and-forth roaming'),
	no_margin:_('Insufficient coverage or capacity'), busy:_('Busy'),
	recalculate_after_trial:_('Recalculate after the first trial')
};

function checked(res) {
	if (!res || res.ok === false || res.error) throw Error(tr.error(res || {}, _('Request failed')));
	return res;
}
function action(kind, data) { return write(kind, data || {}).then(checked); }
function inspect(kind, data) { return diagnostic(kind, data || {}).then(checked); }
function load() { return read().then(checked); }
function notify(err) { ui.addNotification(null, E('p', {}, [err.message || String(err)]), 6000); }
function writable() { return L.hasViewPermission() === true; }
function id() {
	return Array.from(crypto.getRandomValues(new Uint8Array(12)), function (n) {
		return n.toString(16).padStart(2,'0');
	}).join('');
}
function button(label, handler, style, readonly) {
	var btn = E('button', {type:'button','class':'btn cbi-button ' + (style || ''),
		click:function (e) {
			e.preventDefault();
			if (btn.disabled) return;
			btn.disabled = true;
			Promise.resolve().then(handler).catch(notify).finally(function () { btn.disabled = false; });
		}},[label]);
	btn.disabled = !readonly && !writable();
	return btn;
}
function select(choices, value) {
	var node = E('select', {}, choices.map(function (c) {
		return E('option', {value:String(c[0])}, [String(c[1])]);
	}));
	if (value !== undefined && value !== null) node.value = String(value);
	return node;
}
function field(label, input) {
	return E('label', {'class':'tp-stack tp-op-field'}, [E('span',{},[label]),input]);
}
function check(label, value) {
	var input = E('input', {type:'checkbox'});
	input.checked = !!value;
	var el = E('label', {'class':'tp-row tp-op-check'}, [input, E('span',{},[label])]);
	el.input = input;
	return el;
}
function pool(key, options, value, inherited) {
	var plural = key+'s';
	var active = value == null ? '' : value.length ? 'limit' : 'all';
	var fallback = inherited?.length ? inherited.map(function (v) { return format(key,v); }).join(', ') : '';
	var mode = select([['',[_('Inherit'),fallback].filter(Boolean).join(' · ')],
		['all',_('All permitted values')],['limit',_('Choose values')]],active);
	var boxes = options.map(function (v) {
		return check(format(key,v),(value || inherited || []).includes(v));
	});
	var selected = box('row',boxes), unavailable = (value || []).filter(function (v) { return !options.includes(v); });
	// Do not drop an existing limit when an AP is offline or no longer supports it.
	var keep = unavailable.map(function (v) {
		var item = check(format(key,v)+' · '+_('Unsupported'),true);
		selected.append(item);
		return item;
	});
	mode.options[2].disabled = !boxes.length && !keep.length;
	function draw() { selected.hidden = mode.value !== 'limit'; }
	mode.addEventListener('change',draw);
	draw();
	return {node:box('stack',[field(names[plural],mode),selected]),input:mode,read:function (out) {
		if (mode.value === '') { delete out[plural]; return; }
		if (mode.value === 'all') { out[plural] = []; return; }
		var values = options.concat(unavailable).filter(function (_,i) { return (boxes[i] || keep[i-boxes.length]).input.checked; });
		if (!values.length) throw Error(names[plural]+' · '+_('Select at least one value'));
		out[plural] = values;
	}};
}
var week = [_('Mon'),_('Tue'),_('Wed'),_('Thu'),_('Fri'),_('Sat'),_('Sun')];
function maintenance(value) {
	var active = check(_('Set a maintenance window'),!!value);
	var start = E('input',{type:'time',value:value?.start || '01:00'});
	var stop = E('input',{type:'time',value:value?.stop || '04:00'});
	var days = week.map(function (label,i) { return check(label,!value || value.days.includes(i)); });
	var fields = box('column',[box('row',days),box('op-grid',[field(_('Start'),start),field(_('End'),stop)])]);
	function sync() { fields.hidden = !active.input.checked; }
	active.input.addEventListener('change',sync);
	sync();
	return {node:box('stack',[active,fields]),input:active.input,read:function (out) {
		if (!active.input.checked) { delete out.maintenance; return; }
		out.maintenance = {start:start.value,stop:stop.value,days:days.map(function (v,i) {
			return v.input.checked ? i : -1;
		}).filter(function (i) { return i >= 0; })};
	}};
}
function more(label, content, open) {
	var node = E('details', {'class':'tp-op-more'}, [E('summary',{},[label]),box('column',content)]);
	node.open = !!open;
	return node;
}
function badge(state) {
	return cards.badge(states[state] || _('Unknown'), /^(ready|completed|succeeded|confirmed)$/.test(state) ? 'good' :
		/^(conflict|failed|interrupted|recovery_failed)$/.test(state) ? 'bad' :
		/^(sent|verify|confirming|pilot_check|partial|paused)$/.test(state) ? 'warn' : 'neutral');
}
function band(n) { return Number(n) === 1 ? '2.4 GHz' : Number(n) === 2 ? '5 GHz' : _('Unknown'); }
function format(key,v) {
	if (v == null || v === '') return '—';
	if (key === 'channel' && v === 0) return _('Automatic (AP)');
	if (key === 'channels' || key === 'powers')
		return v.length ? v.map(function (n) { return format(key.slice(0,-1),n); }).join(', ') : _('All permitted values');
	if (key === 'maintenance') return v.days.map(function (n) { return week[n]; }).join(' ')+' · '+v.start+' – '+v.stop;
	if (key === 'interval' && !v) return _('Manually');
	if (v === 'default') return _('AP default');
	if (v === 'auto') return _('Automatic (AC)');
	if (v === 'manual') return _('Manual');
	if (typeof v === 'boolean') return v ? _('Enabled') : _('Disabled');
	if (['kick','reject'].includes(key) && !v) return _('Disabled');
	if (key === 'mode') return ({5:'802.11b/g',6:'802.11b/g/n',7:'802.11a/n',9:'802.11a/n/ac'})[v] || String(v);
	if (key === 'max_clients' && v === 256) return _('AP default');
	return String(v) + ({width:' MHz',power:' dBm',kick:' dBm',reject:' dBm',beacon:' TU',interval:' min'}[key] || '');
}
function when(epoch) {
	if (!epoch) return '—';
	var d = new Date(epoch*1000);
	function two(n) { return String(n).padStart(2,'0'); }
	return d.getFullYear()+'-'+two(d.getMonth()+1)+'-'+two(d.getDate())+' '+
		two(d.getHours())+':'+two(d.getMinutes())+':'+two(d.getSeconds());
}
function parts(values) {
	return values.filter(function (part) { return part !== ''; }).map(function (text) { return E('span',{},[text]); });
}
function route(page, hash) { return L.url('admin','services','tpac',page) + (hash ? '#' + hash : ''); }
function link(page, label, hash) {
	return E('a', {'class':'tp-link',href:route(page,hash)},[label,cards.icon('arrow')]);
}
function reason(code) { return reasons[code] || _('Unknown'); }
function source(k, cfg) {
	var p = (k || '').split('/');
	if (p[0] === 'group') return cfg.groups[p[1]]?.name || _('Group');
	if (p[0] === 'template') return cfg.templates[p[1]]?.name || _('Model template');
	return {ap:_('Individual override'), global:_('Global defaults'), original:_('Original setting'),
		manual:_('Manual'), ac:_('Automatic (AC)'), linked:_('Linked change'), rollback:_('Rollback')}[k] || _('Current');
}
function inheritance(row,cfg) {
	var values = Object.keys(row.effective || {}).map(function (path) {
		var parts = path.split('/'), key = parts.at(-1);
		var name = parts[0] === 'profile' ? path.slice(8) : path === 'led' ? _('LED') :
			band(parts[1]) + ' · ' + names[key] + (parts[0] === 'policy' ? ' · ' + _('Policy') : '');
		return box('op-line',[E('span',{},[name]), E('strong',{},[format(key,row.effective[path])]),
			box('muted',[source(row.sources[path],cfg)])]);
	});
	return values.length ? more(_('Effective settings'),values) : '';
}
function change(step) {
	if (step.kind !== 'radio') {
		var profiles = step.kind === 'profiles';
		return box('op-diff',[E('span',{},[profiles ? _('Profiles') : _('LED')]),
			E('span',{},[profiles ? step.before.join(' · ') : format('',step.before)]), cards.icon('arrow'),
			E('strong',{},[profiles ? step.after.join(' · ') : format('',step.after)])]);
	}
	return box('stack',Object.keys(step.diff).map(function (key) {
		return box('op-diff',[E('span',{},[band(step.number)+' · '+names[key]]),
			E('span',{},[format(key,step.diff[key][0])]),cards.icon('arrow'),E('strong',{},[format(key,step.diff[key][1])])]);
	}));
}
function impact(row) {
	var ssids = [], radios = new Set(row.steps.map(function (s) { return s.number; }));
	var all = row.steps.some(function (step) { return step.kind === 'profiles'; });
	(row.ssids || []).concat(row.next_ssids || []).forEach(function (s) {
		if (!all && !radios.has(s.number)) return;
		var label = band(s.number)+' · '+s.ssid+(s.vlan ? ' · VLAN '+s.vlan : '');
		if (!ssids.includes(label)) ssids.push(label);
	});
	return ssids.length ? box('column',[box('row',ssids.map(function (s) { return cards.badge(s,'blue'); })),
		box('muted',[_('Clients on this AP: %s').format(row.clients)]),
		row.unlisted_clients ? box('muted',[_('AP reports include %s additional connections pending verification.').format(row.unlisted_clients)]) : '']) : '';
}


function policyChanges(previous, row, config, proposed) {
	// A policy changes the next calculation, without necessarily queuing an AP write.
	if (!previous || row.reason) return [];
	var before = previous.effective || {}, after = row.effective || {};
	var paths = new Set(Object.keys(before).concat(Object.keys(after)));
	var changes = [];
	paths.forEach(function (path) {
		if (!path.startsWith('policy/')) return;
		var key = path.split('/')[2], initial = previous.sources?.[path], next = row.sources?.[path];
		var same = JSON.stringify(before[path]) === JSON.stringify(after[path]);
		if (same && initial === next) return;
		function display(value, origin, cfg) {
			var text = value == null ? (['channel','power'].includes(key) ? _('Manual') : _('Inherit')) : format(key,value);
			return origin && initial !== next ? text+' · '+source(origin,cfg) : text;
		}
		changes.push(box('op-diff',[E('span',{},[band(path.split('/')[1])+' · '+names[key]]),
			E('span',{},[display(before[path],initial,config)]),cards.icon('arrow'),
			E('strong',{},[display(after[path],next,proposed)])]));
	});
	return changes;
}
function review(plan, data, after, back) {
	var ready = plan.rows.filter(function (r) { return r.state === 'ready'; });
	var pilot = select(ready.map(function (r) { return [r.identity,r.name+' · '+r.identity]; }));
	var key = id(), error = box('problem'), inFlight = false;
	error.setAttribute('role','alert');
	function submit(start) {
		if (inFlight) return;
		inFlight = true;
		return action(start ? 'start' : 'save', {preview:plan.id,key:key,pilot:pilot.value}).then(function (res) {
			ui.hideModal();
			if (start) {
				var url = route('logs',res.id);
				if (location.pathname === route('logs')) { location.hash = res.id; location.reload(); }
				else location.href = url;
			} else if (after) return after(res);
			else location.reload();
		}).catch(function (err) { error.textContent = err.message; }).finally(function () { inFlight = false; });
	}
	var config = data.config, proposed = {groups:{},templates:{}};
	Object.keys(proposed).forEach(function (kind) {
		Object.entries(plan.labels?.[kind] || {}).forEach(function (pair) {
			proposed[kind][pair[0]] = {name:pair[1]};
		});
		if (!plan.labels) proposed[kind] = config[kind];
	});
	var counts = Object.assign({},plan.counts);
	var previous = new Map((data.devices || []).map(function (d) { return [d.identity,d]; }));
	var cardsList = plan.rows.map(function (row) {
		var move = row.group !== row.previous_group;
		var policies = plan.changed && plan.mode === 'apply' ?
			policyChanges(previous.get(row.identity),row,config,proposed) : [];
		var state = row.state;
		if (state === 'unchanged' && (move || policies.length)) {
			counts.unchanged--;
			state = 'controller_only';
			counts[state] = (counts[state] || 0) + 1;
		}
		return box('op-entry',[
			box('row tp-between',[E('strong',{},[row.name]),badge(state)]),
			move ? box('row', [config.groups[row.previous_group]?.name || _('Ungrouped'), cards.icon('arrow'),
				row.group ? (proposed.groups[row.group]?.name || _('New group')) : _('Ungrouped')]) : '',
			row.reason ? box('problem',[tr.message(row.reason)]) : '',
			policies.length ? box('stack',[E('strong',{},[_('Policy')])].concat(policies)) : '',
			box('stack',row.steps.map(change)),impact(row),inheritance(row,proposed)
		]);
	});
	var actions = [button(back ? _('Back') : _('Close'),back || ui.hideModal,'',true)];
	if (plan.changed) actions.push(button(_('Save without applying'),function () { return submit(false); }));
	if (ready.length) actions.push(button(_('Start pilot'),function () { return submit(true); },'cbi-button-action'));
	ui.showModal(_('Preview changes'),[box('op-modal tpac',[
		box('row',Object.keys(counts).filter(function (s) { return counts[s]; })
			.map(function (s) { return box('row',[badge(s),String(counts[s])]); })),
		box('column',cardsList),ready.length ? field(_('Pilot AP'),pilot) : '',
		ready.some(function (r) { return r.steps.some(function (s) { return s.kind !== 'led'; }); }) ?
			box('muted',[_('Wireless clients may disconnect. On older APs, LAN 1 may briefly revert to the default VLAN after reconnecting.')]) : '',
		ready.length && plan.mode === 'timer' ? box('muted',[_('The LED will return to its previous state after 30 seconds.')]) : '',
		ready.length ? box('muted',[_('Preview valid until %s').format(when(plan.expires))]) : '',
		error,box('row tp-modal-actions',actions)
	])]);
}
function preview(data, changes, targets, after, back) {
	var opts = {revision:data.revision,changes:changes};
	if (targets) opts.targets = targets;
	return action('preview',opts).then(function (plan) { review(plan,data,after,back); });
}
return baseclass.extend({
	load:load, action:action, inspect:inspect, checked:checked, notify:notify, writable:writable, id:id,
	button:button, select:select, field:field, check:check, pool:pool, maintenance:maintenance, more:more, badge:badge, band:band, format:format,
	when:when, parts:parts, route:route, link:link, names:names, reason:reason, source:source, inheritance:inheritance,
	change:change, impact:impact, preview:preview, review:review
});
