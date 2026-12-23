'use strict';
'require view';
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
		box('row',days),box('op-grid',[f.field(_('Start'),start),f.field(_('End'),stop),f.field(_('LED'),on)]),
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
			box('row',[box('name',[s.name]),cards.badge(!s.enabled ? _('Disabled') : state.active ? _('Active') : _('Scheduled'),
				!s.enabled ? 'neutral' : state.active ? 'good' : 'blue')]),
			box('row',[btn(_('Try now'),function () {
				return f.action('timer',{revision:data.revision,schedule:sid,targets:targets.map(function (d) { return d.identity; })})
					.then(function (plan) { f.review(plan,data); });
			}),btn(_('Edit'),function () { schedule(data,sid,refresh); })])]),
			box('row',f.parts([scope,_('LED')+' · '+(s.on ? _('On') : _('Off')),s.start+' – '+s.stop,
				s.days.map(function (d) { return week[d]; }).join(' ')])),
			state.next ? box('muted',[_('Next change')+' · '+f.when(state.next)]) : '',
			box('row',targets.filter(function (d) { return d.timer; }).map(function (d) {
				return box('row',[d.name,f.badge(d.timer.state),box('muted',[f.when(d.timer.at)])]);
			}))]);
	});
	if (!data.clock_ready) list.unshift(box('problem',[_('Schedules paused until the controller clock is synchronized.')]));
	if (!list.length) list.push(box('muted',[_('No schedules')]));
	return cards.section(_('LED schedules'),list,btn(_('New schedule'),function () { schedule(data,null,refresh); },'cbi-button-action'));
}


function jobCard(job,data,refresh) {
	var current = !ended.includes(job.state);
	var mode = {apply:_('Group settings'),optimize:_('Radio optimization'),timer:_('LED schedule'),rollback:_('Rollback')};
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
		actions.push(f.link('logs',_('Logs'),'ap='+encodeURIComponent(row.identity)));
		return box('op-entry',[box('row tp-between',[box('row',[E('strong',{},[d?.name || row.name]),
			row.identity === job.pilot ? cards.badge(_('Pilot AP'),'blue') : '', f.badge(row.state)]),box('row',actions)]),
			row.reason ? box('problem',[tr.message(row.reason)]) : '',
			box('stack',row.steps.map(f.change)),f.impact(row)]);
	});
	var status = box('row',[f.badge(job.state),job.remaining != null ? box('number',[_('%s s remaining').format(job.remaining)]) : '']);
	var header = box('row',[mode[job.mode],box('number',[f.when(job.created)]),status]);
	var el = current ? cards.section(header,rows) : f.more(header,rows,location.hash.slice(1) === job.id);
	if (job.reason) el.append(box('muted',[tr.message(job.reason)]));
	el.id = job.id;
	return el;
}

return view.extend({
	load:function () { return f.load(); },
	render:function (data) {
		var root = cards.root('jobs'), tasks = box('column'), plans = box('column'), history = box('column');
		var busy = false, previous = '', last = 0;
		function draw(next) {
			data = next;
			var current = data.jobs.filter(function (j) { return !ended.includes(j.state); });
			var old = data.jobs.filter(function (j) { return ended.includes(j.state); });
			var stamp = JSON.stringify([data.jobs,data.revision,data.clock_ready,data.devices.map(function (d) { return [d.timer,d.blocked]; })]);
			if (previous === stamp) return;
			previous = stamp;
			var opened = new Set(Array.from(history.querySelectorAll('details[open]')).map(function (el) { return el.id; }));
			tasks.replaceChildren.apply(tasks,current.map(function (j) { return jobCard(j,data,refresh); }));
			tasks.hidden = !current.length;
			plans.replaceChildren(timers(data,refresh));
			var records = old.map(function (j) {
				var el = jobCard(j,data,refresh);
				if (opened.has(j.id)) el.open = true;
				return el;
			});
			if (data.audit.length) records.push(f.more(_('Change log'),data.audit.slice().reverse().map(function (r) {
				return box('row tp-between',f.parts([f.when(r.at),r.source === 'luci' ? 'LuCI' : 'ISAPI',
					{pause:_('Radio optimization'),save:_('Save settings'),acknowledge:_('Acknowledge recovery')}[r.action] || '—',
					'#'+r.revision]));
			})));
			history.replaceChildren(cards.section(_('Task history'),records.length ? records : [box('muted',[_('No tasks yet')])]));
		}
		function refresh() {
			if (busy) return;
			busy = true;
			return f.load().then(draw).finally(function () { busy = false; });
		}
		root.append(box('row tp-between',[box('title',[_('Tasks')]),box('row',[f.link('groups',_('AP groups')),
			f.link('tuning',_('Radio optimization')),btn(_('Refresh'),refresh,'',true)])]),tasks,plans,history);
		draw(data);
		function tick() {
			if (!root.isConnected) { poll.remove(tick); return; }
			if (document.hidden || performance.now() < last) return;
			last = performance.now() + (tasks.hidden ? 9500 : 1400);
			return refresh().catch(f.notify);
		}
		requestAnimationFrame(function () { if (root.isConnected) poll.add(tick,2); });
		return root;
	},
	handleSave:null,handleSaveApply:null,handleReset:null
});
