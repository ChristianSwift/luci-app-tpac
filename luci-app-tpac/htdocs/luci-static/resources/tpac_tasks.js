'use strict';
'require baseclass';
'require ui';
'require poll';
'require tpac_i18n as tr';
'require tpac_ui as cards';
'require tpac_fleet as f';

var box = cards.box, btn = f.button;
var week = [_('Mon'),_('Tue'),_('Wed'),_('Thu'),_('Fri'),_('Sat'),_('Sun')];
var ended = ['paused','completed','partial','cancelled','interrupted','recovery_failed'];

function schedule(data, sid, refresh) {
	var cfg = data.config, old = cfg.schedules[sid], s = old || {days:[0,1,2,3,4],start:'22:00',stop:'07:00'};
	var name = E('input',{type:'text',maxlength:48,placeholder:_('Schedule name')});
	name.value = s.name || '';
	var start = E('input',{type:'time',value:s.start}), stop = E('input',{type:'time',value:s.stop});
	var days = week.map(function (name,i) { return f.check(name,s.days.includes(i)); });
	var target = f.select(Object.keys(cfg.groups).map(function (gid) { return ['g/'+gid,_('Group')+' · '+cfg.groups[gid].name]; })
		.concat(data.devices.map(function (d) { return ['a/'+d.identity,_('AP')+' · '+d.name+' · '+(d.source_ip || d.identity)]; })),
		old ? (s.group ? 'g/'+s.group : 'a/'+s.ap) : undefined);
	var on = f.select([['0',_('Off')],['1',_('On')]],s.on ? 1 : 0), enabled = f.check(_('Enable schedule'),s.enabled);
	var error = box('problem');
	function show() { ui.showModal(_('LED schedule'),[body]); }
	function submit(remove) {
		var item = {name:name.value.trim(),start:start.value,stop:stop.value,on:on.value === '1',enabled:enabled.input.checked,
			days:days.map(function (day,i) { return day.input.checked ? i : -1; }).filter(function (i) { return i >= 0; })};
		item[target.value.startsWith('g/') ? 'group' : 'ap'] = target.value.slice(2);
		if (remove && !window.confirm(_('Remove this schedule?'))) return;
		if (!remove && item.enabled && !window.confirm(_('Save this schedule? It can change the LED during the current time window.'))) return;
		return f.action('preview',{revision:data.revision,targets:[],changes:[
			{kind:'schedules',id:sid || f.id(),value:item,remove:remove}
		]}).then(function (plan) {
			return f.action('save',{preview:plan.id});
		}).then(function () { ui.hideModal(); return refresh(); }).catch(function (err) { error.textContent = err.message; });
	}
	var body = box('op-modal tpac',[box('op-grid',[f.field(_('Name'),name),f.field(_('Target'),target)]),
		box('row',days),box('op-grid',[f.field(_('Start time'),start),f.field(_('End time'),stop),f.field(_('LED'),on)]),
		box('row tp-between',[enabled,box('muted',[_('Controller time')+' · '+data.local_time])]),
		box('muted',[_('An earlier end time means the next day. The previous LED setting returns when the window ends.')]),
		error,box('row tp-modal-actions',[old ? btn(_('Delete'),function () { return submit(true); },'cbi-button-negative') : '',
			btn(_('Cancel'),ui.hideModal,'',true),btn(_('Save'),function () { return submit(false); },'cbi-button-action')])]);
	show();
}
function timers(data, refresh) {
	var cfg = data.config;
	var list = Object.keys(cfg.schedules).map(function (sid) {
		var s = cfg.schedules[sid], state = data.timers[sid], group = cfg.groups[s.group];
		var targets = data.devices.filter(function (d) { return s.ap === d.identity || group?.members.includes(d.identity); });
		var scope = group?.name || targets[0]?.name || s.ap;
		return box('op-entry',[box('row tp-between',[
			box('row',[box('name',[s.name]),cards.badge(!s.enabled ? _('Disabled') : state.active ? _('Active now') : _('Scheduled'),
				!s.enabled ? 'neutral' : state.active ? 'good' : 'blue')]),
			box('row',[btn(_('Try now'),function () {
				return f.action('timer',{revision:data.revision,schedule:sid,targets:targets.map(function (d) { return d.identity; })})
					.then(function (plan) { f.review(plan,data); });
			}),btn(_('Edit'),function () { schedule(data,sid,refresh); })])]),
			box('row',f.parts([scope,_('LED')+' · '+(s.on ? _('On') : _('Off')),s.start+' – '+s.stop,
				s.days.map(function (d) { return week[d]; }).join(' ')])),
			state.next ? box('muted',[_('Next change')+' · '+f.when(state.next)]) : '',
			box('column',targets.map(function (d) {
				var r = state.results?.[d.identity];
				var label = group ? box('name',[d.name]) : '';
				if (!r) return box('row',[label,box('muted',[_('Not run yet')])]);
				return box('row',[label,r.restoring ? box('muted',[_('Restore LED')]) : '',f.badge(r.state),
					r.at ? box('muted',[f.when(r.at)]) : '',
					r.last_success && (r.state !== 'confirmed' || r.restoring) ?
						box('muted',[_('Last applied')+' · '+f.when(r.last_success)]) : '']);
			}))]);
	});
	if (!data.clock_ready) list.unshift(box('problem',[_('Schedules paused until the controller clock is synchronized.')]));
	if (!list.length) list.push(box('muted',[_('No schedules')]));
	return box('column',[box('row',[btn(_('New schedule'),function () {
		schedule(data,null,refresh);
	},'cbi-button-action')]),box('column',list)]);
}


function operator(entry) {
	var source = {scheduler:_('Scheduler'),controller:_('Controller'),probe:_('Client probe'),
		luci:'LuCI',isapi:'ISAPI'}[entry.source] || _('Unknown');
	return entry.operator && entry.operator !== entry.source ? source+' · '+entry.operator : source;
}
function taskTitle(job) {
	if (job.source === 'scheduler') return _('Unattended changes');
	return {apply:_('Group settings'),optimize:_('Radio optimization'),timer:_('LED trial'),
		rollback:_('Rollback')}[job.mode] || _('Tasks');
}

// Timer rows only succeed after the AP has confirmed the original value.
// A sent command, elapsed countdown or cancelled trial is not confirmation.
function restoredLED(job,row) {
	if (job.mode !== 'timer' || row.state !== 'succeeded' || row.steps?.length !== 1) return null;
	var step = row.steps[0];
	return step.kind === 'led' && typeof step.before === 'boolean' && typeof step.after === 'boolean' ? step : null;
}

function jobCard(job,data,refresh) {
	var current = !ended.includes(job.state);
	function act(verb, checked, key) {
		if (checked && !window.confirm(_('Have you verified both bands, client association, DHCP, gateway access and the relevant VLANs?'))) return;
		if (verb === 'cancel' && !window.confirm(_('Stop this task and roll back the active trial?'))) return;
		return f.action(verb,{job:job.id,identity:key || job.current,index:job.index,checked:!!checked}).then(refresh);
	}
	var rows = job.rows.map(function (row) {
		var actions = [];
		var d = data.devices.find(function (dev) { return dev.identity === row.identity; });
		if (current && job.current === row.identity) {
			if (job.state === 'confirming' || job.state === 'verify') actions.push(
				btn(_('Confirm connectivity'),function () { return act('confirm',true); },'cbi-button-action'));
			if (job.state === 'pilot_check') actions.push(
				btn(_('Continue with remaining APs'),function () { return act('continue',true); },'cbi-button-action'));
			if (job.state !== 'rolling_back') actions.push(btn(_('Cancel task'),function () { return act('cancel'); },'cbi-button-negative'));
		}
		if (!current && ['offline','failed','conflict','unsupported','skipped','rolled_back'].includes(row.state) &&
				['apply','optimize'].includes(job.mode)) actions.push(btn(_('Retry'),function () {
			return f.action('retry',{job:job.id,revision:data.revision,targets:[row.identity]}).then(function (plan) { f.review(plan,data); });
		}));
		if (!current && row.state === 'succeeded' && job.mode !== 'timer') actions.push(btn(_('Preview rollback'),function () {
			return f.action('rollback',{job:job.id,revision:data.revision,targets:[row.identity]}).then(function (plan) { f.review(plan,data); });
		}));
		if (d?.blocked === job.id) actions.push(btn(_('Acknowledge recovery'),function () { return act('acknowledge',true,row.identity); }));
		var events = f.link('logs',_('Event log'),'ap='+encodeURIComponent(row.identity));
		events.addEventListener('click',function (e) {
			if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
			e.preventDefault();
			location.hash = events.hash;
			location.reload();
		});
		actions.push(events);
		var led = restoredLED(job,row);
		return box('op-entry',[box('row tp-between',[box('row',[E('strong',{},[d?.name || row.name]),
			row.identity === job.pilot ? cards.badge(_('Pilot AP'),'blue') : '',
			led ? cards.badge(_('Restored'),'good') : f.badge(row.state)]),box('row',actions)]),
			row.reason ? box('problem',[tr.message(row.reason)]) : '',
			led ? box('op-facts',[
				cards.fact(_('Before trial'),led.before ? _('On') : _('Off')),
				cards.fact(_('During trial'),led.after ? _('On') : _('Off')),
				cards.fact(_('After restore'),led.before ? _('On') : _('Off'))
			]) : box('stack',row.steps.map(f.change)),f.impact(row)]);
	});
	var status = box('row',[f.badge(job.state),job.remaining != null ? box('number',[_('%s s remaining').format(job.remaining)]) : '']);
	var header = box('row',[taskTitle(job),
		box('number',[f.when(job.created)]),...f.parts([operator(job),'#'+job.id.slice(0,8)]),status,job.checking_probes && job.state === 'sent' ?
		cards.badge(_('Verifying both bands'),'blue') : '']);
	var el = cards.section(header,rows);
	if (job.reason) el.append(box('muted',[tr.message(job.reason)]));
	el.id = job.id;
	return el;
}

function records(data, refresh) {
	var names = new Map(data.devices.map(function (d) { return [d.identity,d.name]; }));
	var rows = data.jobs.map(function (job) {
		var at = job.updated || job.created, title = taskTitle(job);
		var issue = ['partial','paused','interrupted','recovery_failed'].includes(job.state);
		var details = job.rows.map(function (row) { return names.get(row.identity) || row.name || row.identity; }).join(' · ');
		details = [details,operator(job),'#'+job.id.slice(0,8)].filter(Boolean).join(' · ');
		var restored = job.mode === 'timer' && job.state === 'completed' && job.rows.length &&
			job.rows.every(function (row) { return restoredLED(job,row); });
		var status = restored ? _('Restored') : f.badge(job.state).textContent;
		var item = {category:'tasks', timestamp:at, time:f.when(at), issue:issue,
			title:title+' · '+status, details:details, icon:'pulse', tone:issue ? 'bad' : 'blue',
			task:job.id, active:!ended.includes(job.state),
			search:[title,status,details,job.id,job.parent_job,job.state,f.when(at),job.source,job.operator,
				job.rows.map(function (row) { return row.identity; }).join(' ')].join(' ').toLowerCase()};
		item.card = function () { return jobCard(job,data,refresh); };
		item.open = function () {
			ui.showModal(_('Task history'),[box('column tpac',[item.card(),
				box('row tp-modal-actions',[btn(_('Close'),ui.hideModal,'',true)])])]);
		};
		return item;
	});
	return rows.concat(data.audit.map(function (entry) {
		var title = {pair_probe:_('Probe paired'),unpair_probes:_('Probes unpaired'),pause:_('Radio optimization'),
			save:_('Save settings'),acknowledge:_('Acknowledge recovery'),first_led:_('First LED setting'),
			adopt:_('Adopt'),forget:_('Remove access point'),ap_maintenance:_('AP connection settings'),
			start:_('Start task'),confirm:_('Confirm trial'),continue:_('Continue task'),cancel:_('Cancel task'),
			retry:_('Retry task'),rollback:_('Rollback'),floorplan_sync:_('Sync floor plan'),
			floorplan_delete:_('Delete floor plan')}[entry.action] || _('Change log');
		var task = data.jobs.find(function (job) { return job.id === entry.job; });
		var state = task && ['start','rollback','retry'].includes(entry.action) ? task.state : entry.outcome;
		var result = {saved:_('Saved'),accepted:_('Accepted'),resumed:_('Resumed')}[state] || (state ? f.badge(state).textContent : '');
		var scopes = {groups:_('AP group'),overrides:_('Individual override'),schedules:_('LED schedule'),
			templates:_('Model template'),defaults:_('Global defaults'),floorplans:_('Floor plan')};
		var objects = (entry.resources || []).map(function (path) {
			var pair = path.split('/'), id = pair[1];
			return [scopes[pair[0]],data.config?.[pair[0]]?.[id]?.name || names.get(id) || id].filter(Boolean).join(' ');
		});
		var targets = (entry.targets || []).map(function (id) { return names.get(id) || id; });
		var labels = Array.from(new Set(objects.concat(targets)));
		var details = [operator(entry),'r'+entry.revision,entry.job ? '#'+entry.job.slice(0,8) : '',
			labels.slice(0,3).join(' · ')+(labels.length > 3 ? ' +'+(labels.length-3) : ''),result].filter(Boolean).join(' · ');
		var issue = ['partial','interrupted','recovery_failed','failed'].includes(state);
		return {category:'config',timestamp:entry.at,time:f.when(entry.at),icon:'edit',tone:issue ? 'bad' : 'green',issue:issue,title:title,
			details:details,search:[title,details,entry.job,entry.parent_job,entry.operator,(entry.targets || []).join(' '),
				(entry.resources || []).join(' '),labels.join(' '),f.when(entry.at)].join(' ').toLowerCase()};
	}));
}

function compatibility(info) {
	if (!info) return box('muted',[_('Unavailable')]);
	var messages = {encoding:_('GBK network names require 0.4.'),
		admission:_('MAC access rules and saved lists require 0.4.'),
		slot8:_('WLAN slot 8 is unavailable on 0.3.1.'),
		local_channel:_('AP automatic channel selection requires 0.4.')};
	var issues = (info.review || []).map(function (id) { return messages[id] || _('Unknown'); });
	if (info.rewrite_required) issues.push(_('Save with this version before reading these WLAN settings on 0.3.'));
	if (info.pending) issues.unshift(_('Finish active trials, recovery and LED schedules before switching versions.'));
	return box('column',[box('row',f.parts([_('Wireless profiles')+' · '+info.profiles,_('AP assignments')+' · '+info.bindings,
		_('AP groups')+' · '+info.groups,_('LED schedules')+' · '+info.schedules])),
		issues.length ? box('stack',issues.map(function (text) { return box('problem',[text]); })) :
			cards.badge(_('No incompatible WLAN or radio fields detected'),'good'),
		box('muted',[_('Back up /etc/config/tpac and /etc/tpac/ together. Restore the matching snapshot when rolling back to 0.3.')])]);
}

function mount() {
	var root = cards.root('schedules'), body = box('column'), busy, previous, polling;
	var panel = f.more(_('LED schedules'),[body]);
	panel.id = 'led-schedules';
	var report = box('column'), migration = f.more(_('Upgrade and rollback check'),[report]);
	root.append(panel,migration);
	function afterSave() {
		// A pending poll may still contain the pre-save revision.
		return (busy || Promise.resolve()).then(refresh);
	}
	function refresh() {
		if (busy) return busy;
		busy = f.load().then(function (data) {
			var stamp = JSON.stringify([data.revision,data.clock_ready,data.local_time,data.timers,data.migration,
				data.devices.map(function (d) { return [d.identity,d.name,d.source_ip]; })]);
			if (stamp === previous) return;
			body.replaceChildren(timers(data,afterSave));
			report.replaceChildren(compatibility(data.migration));
			previous = stamp;
		}).catch(function (err) {
			previous = null;
			body.replaceChildren(box('problem',[err.message]));
			report.replaceChildren(box('problem',[err.message]));
		}).finally(function () { busy = null; });
		return busy;
	}
	function stop() {
		if (polling) poll.remove(tick);
		polling = false;
	}
	function tick() {
		if (!root.isConnected || (!panel.open && !migration.open)) return stop();
		if (!document.hidden) return refresh();
	}
	function toggle() {
		if (!panel.open && !migration.open) return stop();
		if (!polling) {
			poll.add(tick,10);
			polling = true;
		}
		return refresh();
	}
	panel.addEventListener('toggle',toggle);
	migration.addEventListener('toggle',toggle);
	return root;
}
return baseclass.extend({mount:mount,load:f.load,records:records});
