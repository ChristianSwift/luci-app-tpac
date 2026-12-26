'use strict';
'require view';
'require ui';
'require tpac_ui as cards';
'require tpac_fleet as f';

var box = cards.box, btn = f.button, field = f.field;
function label(d) { return d.name + (d.source_ip ? ' · ' + d.source_ip : ' · ' + d.identity); }
function set(list) { return Array.from(new Set(list.filter(Boolean))); }
function settingsEditor(data, layer, targets) {
	var getters = [], body = [], radios = [], profileFields = [], picks = [];
	var inherit = ['',_('Inherit')], defaults = ['default',_('AP default')];
	function control(container, title, input, setter) {
		var field = f.field(title,input);
		container.push(field);
		getters.push(function (target) {
			if (input.value !== '') setter(target,input.value);
		});
		picks.push(input);
		return input;
	}
	var led = f.select([inherit,['on',_('Enabled')],['off',_('Disabled')]],
		layer.led == null ? '' : layer.led ? 'on' : 'off');
	control(body,_('LED'),led,function (out,v) { out.led = v === 'on'; });
	data.profiles.filter(function (name) { return name !== 'default'; }).forEach(function (name) {
		var cur = layer.profiles?.[name];
		var bind = f.select([inherit,['add',_('Bind')],['remove',_('Exclude')]],cur == null ? '' : cur ? 'add' : 'remove');
		control(profileFields,name,bind,function (out,v) {
			out.profiles ||= Object.create(null);
			out.profiles[name] = v === 'add';
		});
		if (data.auto_bind.includes(name)) bind.options[2].disabled = true;
	});
	if (profileFields.length) body.push(f.more(_('Wireless bindings'),[box('op-grid',profileFields)],!!layer.profiles));
	['1','2'].forEach(function (band) {
		var fields = [], advanced = [], policyNodes = [], candidates = [];
		var supported = (targets.length ? targets : data.devices).map(function (d) { return d.options[band]; }).filter(Boolean);
		if (!supported.length) supported = data.devices.map(function (d) { return d.options[band]; }).filter(Boolean);
		var current = layer.radios?.[band] || {}, policy = layer.policies?.[band] || {};
		var keys = set(['enabled','mode','width','channel','power','reject','kick','beacon','max_clients','wmm','short_gi','dtim','rts']
			.concat(Object.keys(current)));
		keys.forEach(function (key,i) {
			var specs = supported.map(function (row) { return row[key]; }).filter(Boolean);
			var choices = Array.from(new Set(specs.filter(Array.isArray).flat()));
			var spec = specs.find(function (s) { return !Array.isArray(s); });
			if (!spec && choices.length === 0 && !(key in current)) return;
			var input;
			if (spec) {
				input = E('input',{type:'number',step:1,min:spec.min,max:spec.max,placeholder:_('Inherit')});
				if (current[key] != null && current[key] !== 'default') input.value = String(current[key]);
				var flag = f.check(_('AP default'),current[key] === 'default');
				flag.input.addEventListener('change',function () { input.disabled = flag.input.checked; });
				input.disabled = flag.input.checked;
				picks.push(flag.input);
				advanced.push(box('stack',[field(f.names[key],input),flag]));
				picks.push(input);
				getters.push(function (out) {
					if (!flag.input.checked && input.value === '') return;
					if (!flag.input.checked && !input.checkValidity() && Number(input.value) !== spec.default)
						throw Error(f.names[key]+' · '+spec.min+' – '+spec.max);
					out.radios ||= {};
					out.radios[band] ||= {};
					out.radios[band][key] = flag.input.checked ? 'default' : Number(input.value);
				});
				return;
			}
			if (key in current && current[key] !== 'default' && !choices.includes(current[key])) choices.push(current[key]);
			input = f.select([inherit,defaults].concat(choices.map(function (v) { return [v,f.format(key,v)]; })),current[key] ?? '');
			control(i < 5 ? fields : advanced,f.names[key],input,function (out,v) {
				out.radios ||= {};
				out.radios[band] ||= {};
				out.radios[band][key] = v === 'default' ? v : JSON.parse(v);
			});
		});
		function write(key, value, out) {
			out.policies ||= {};
			out.policies[band] ||= {};
			out.policies[band][key] = value;
		}
		['channel','power'].forEach(function (key) {
			var input = f.select([inherit,['manual',_('Manual')],['auto',_('Automatic (AC)')]], policy[key] || '');
			control(policyNodes,f.names[key],input,function (out,v) { write(key,v,out); });
			var k = key+'s', lists = (targets.length ? targets : data.devices).map(function (d) {
				return d.radios.find(function (r) { return String(r.radio_id) === band; })?.candidates?.[key] || [];
			}).filter(function (v) { return v.length; });
			var common = (lists[0] || []).filter(function (v) { return lists.every(function (a) { return a.includes(v); }); });
			var pool = f.pool(key,common,policy[k]);
			candidates.push(pool.node);
			picks.push(pool.input);
			getters.push(function (out) {
				var copy = {};
				pool.read(copy);
				if (k in copy) write(k,copy[k],out);
			});
		});
		['frozen','allow_width','unattended'].forEach(function (key) {
			control(policyNodes,f.names[key],f.select([inherit,['true',_('Enabled')],['false',_('Disabled')]],policy[key] ?? ''),
				function (out,v) { write(key,v === 'true',out); });
		});
		control(policyNodes,_('Recalculate'),f.select([inherit,[0,_('Manually')]].concat([15,30,60,180,360,720,1440]
			.map(function (v) { return [v,_('Every %s min').format(v)]; })),policy.interval ?? ''),
			function (out,v) { write('interval',Number(v),out); });
		var time = f.maintenance(policy.maintenance);
		picks.push(time.input);
		getters.push(function (out) {
			var opt = {};
			time.read(opt);
			if (opt.maintenance) write('maintenance',opt.maintenance,out);
		});
		radios.push(f.more(f.band(band),[box('op-grid',fields),
			advanced.length ? f.more(_('Advanced settings'),[box('op-grid',advanced)]) : '',
			f.more(_('AC coordination'),[box('op-grid',policyNodes.concat(candidates)),time.node],!!layer.policies?.[band])],
			!!layer.radios?.[band] || !!layer.policies?.[band]));
	});
	body.push.apply(body,radios);
	body.push(box('row',[btn(_('Restore inheritance'),function () {
		picks.forEach(function (input) {
			if (input.type === 'checkbox') input.checked = false;
			else input.value = '';
			input.dispatchEvent(new Event('change'));
		});
	},'tp-rf-tool')]));
	return {node:box('column',body),read:function () {
		var out = {};
		getters.forEach(function (getter) { getter(out); });
		return out;
	}};
}


function edit(data, kind, target, selected, seed) {
	var group = kind === 'groups', model = kind === 'templates', single = kind === 'overrides';
	var key = target || f.id(), existing = data.config[kind][key], row = existing || seed || {};
	var members = row.members || selected || [], cfg = data.config;
	var header = group ? _('AP group') : model ? _('Model template') : single ? _('Individual override') : _('Global defaults');
	var title = E('input',{type:'text',maxlength:48,placeholder:_('Name')});
	title.value = row.name || '';
	var models = set(data.devices.map(function (d) { return d.model; }).concat([row.auto_model,row.model]));
	var modelChoice = f.select([['',group ? _('Do not group automatically') : _('Choose model')]].concat(
		models.map(function (m) { return [m,m]; })),group ? row.auto_model : row.model);
	var firmware = E('input',{type:'text',maxlength:128,placeholder:_('Any firmware')});
	var initial = f.check(_('Bind wireless profiles on first adoption'),row.bind_on_adopt);
	var led = f.check(_('Apply group LED after the first WLAN confirmation'),row.led_on_adopt);
	firmware.value = row.firmware || '';
	var checks = [], content = [], assigned = new Map();
	var targets = data.devices.filter(function (d) {
		return single ? d.identity === key : group ? members.includes(d.identity) : !model || d.model === row.model;
	});
	if (group || model) content.push(field(_('Name'),title));
	if (single) content.push(cards.heading(label(targets[0])));
	if (group) {
		var find = E('input',{type:'search',placeholder:_('Search access points'),'aria-label':_('Search access points')});
		var items = data.devices.map(function (d) {
			var name = label(d), groupName = cfg.groups[d.group]?.name;
			var choice = f.check(name,members.includes(d.identity));
			checks.push([d.identity,choice.input]);
			if (groupName && d.group !== key) choice.append(cards.badge(groupName,'blue'));
			assigned.set(d.identity,choice);
			return choice;
		});
		find.addEventListener('input',function () {
			assigned.forEach(function (el) { el.hidden = !el.textContent.toLowerCase().includes(find.value.toLowerCase()); });
		});
		content.push(f.more(_('Group members'),[find,box('op-choices',items)],true),
			f.more(_('First adoption'),[field(_('Newly adopted APs'),modelChoice),initial,led,
				box('muted',[_('Radio changes require a separate trial.')])],!!(row.auto_model || row.bind_on_adopt || row.led_on_adopt)));
	}
	if (model) content.push(box('op-grid',[field(_('Model'),modelChoice),field(_('Firmware'),firmware)]));
	var editor = settingsEditor(data,group || model ? row.settings || {} : row,targets);
	content.push(editor.node);
	var error = box('problem');
	error.setAttribute('role','alert');
	function show() { ui.showModal(header,[body]); }
	function submit(remove) {
		try {
			var item = remove ? {} : editor.read(), changes = [];
			if (group && !remove) {
				item = {name:title.value.trim(),members:checks.filter(function (c) { return c[1].checked; })
					.map(function (c) { return c[0]; }), settings:item};
				if (modelChoice.value) item.auto_model = modelChoice.value;
				if (initial.input.checked) item.bind_on_adopt = true;
				if (led.input.checked) item.led_on_adopt = true;
			}
			if (model && !remove) {
				item = {name:title.value.trim(),model:modelChoice.value,settings:item};
				if (firmware.value.trim()) item.firmware = firmware.value.trim();
			}
			if (remove && group) {
				var timers = Object.keys(cfg.schedules).filter(function (sid) { return cfg.schedules[sid].group === key; });
				var warning = [_('Detach %s members and delete this group?').format(row.members.length),
					targets.map(label).join(', '),Object.keys(row.settings.profiles || {}).join(', ')];
				if (timers.length) warning.push(_('Remove linked schedules')+' · '+timers.map(function (s) { return cfg.schedules[s].name; }).join(', '));
				if (!window.confirm(warning.filter(Boolean).join('\n'))) return;
				timers.forEach(function (sid) { changes.push({kind:'schedules',id:sid,remove:true}); });
			}
			changes.push({kind:kind,id:key,value:item,move:group,detach:remove,remove:remove});
			return f.preview(data,changes,single ? [key] : null,null,show).catch(function (err) { error.textContent = err.message; });
		} catch (err) { error.textContent = err.message; }
	}
	var body = box('op-modal tpac',content.concat([error,box('row tp-modal-actions',[
		existing ? btn(_('Delete'),function () { return submit(true); },'cbi-button-negative') : '',
		btn(_('Cancel'),ui.hideModal,'',true),btn(_('Preview changes'),function () { return submit(false); },'cbi-button-action')])]));
	show();
}

function copyFrom(data,d) {
	var inputs = [], name = E('input',{type:'text',maxlength:48});
	var pin = f.check(_('Match this firmware only'),false);
	var fields = d.radios.filter(function (r) { return r.desired; }).map(function (r) {
		return f.more(f.band(r.radio_id),[box('op-grid',Object.keys(r.desired).map(function (key) {
			var check = f.check(f.names[key]+' · '+f.format(key,r.desired[key]),['mode','width'].includes(key));
			inputs.push({band:r.radio_id,key:key,input:check.input});
			return check;
		}))],true);
	});
	ui.showModal(_('Copy to model template'),[box('op-modal tpac',[field(_('Name'),name),pin].concat(fields,[
		box('row tp-modal-actions',[btn(_('Cancel'),ui.hideModal,'',true),btn(_('Continue'),function () {
			var selected = {'1':[],'2':[]};
			inputs.forEach(function (p) { if (p.input.checked) selected[p.band].push(p.key); });
			return f.action('copy',{identity:d.identity,name:name.value.trim(),fields:selected,firmware:pin.input.checked})
				.then(function (r) { edit(data,'templates',null,null,r.template); });
		},'cbi-button-action')])]))]);
}


return view.extend({
	load:function () { return f.load(); },
	render:function (data) {
		var cfg = data.config, hash = new URLSearchParams(location.hash.slice(1));
		var root = cards.root('groups'), result = box('column'), selection = box('row');
		var search = E('input',{type:'search',placeholder:_('Search groups, models or APs'),'aria-label':_('Search groups, models or APs')});
		var ids = Object.keys(cfg.groups);
		var groupFilter = f.select([['',_('All APs')],['-',_('Ungrouped')]].concat(ids.map(function (key) {
			return [key,cfg.groups[key].name];
		})),hash.get('group') || '');
		groupFilter.setAttribute('aria-label',_('AP group'));
		var picked = new Set(hash.getAll('ap').filter(function (id) { return data.devices.some(function (d) { return d.identity === id; }); }));
		function update() {
			var keys = Array.from(picked);
			selection.replaceChildren();
			if (!keys.length) return;
			var move = f.select([['',_('Move to group')],['-',_('Ungrouped')]].concat(ids.map(function (key) { return [key,cfg.groups[key].name]; })));
			move.setAttribute('aria-label',_('Move to group'));
			selection.append(cards.badge(_('%s selected').format(keys.length),'blue'),move,
				btn(_('Preview move'),function () {
					if (!move.value) throw Error(_('Choose a group'));
					var changes = [];
					ids.forEach(function (gid) {
						var group = cfg.groups[gid], members = group.members.filter(function (k) { return !picked.has(k); });
						if (gid === move.value) members = members.concat(keys);
						if (members.join() !== group.members.join()) changes.push({kind:'groups',id:gid,value:Object.assign({},group,{members:members})});
					});
					return f.preview(data,changes,keys);
				}),btn(_('New group'),function () { edit(data,'groups',null,keys); }),
				btn(_('Preview selected'),function () { return f.preview(data,[],keys); },'cbi-button-action'));
		}
		function draw() {
			var q = search.value.trim().toLowerCase();
			var items = ids.concat(['-']).map(function (gid) {
				var g = cfg.groups[gid], name = g?.name || _('Ungrouped');
				if (groupFilter.value && groupFilter.value !== gid) return null;
				var members = data.devices.filter(function (d) {
					return (d.group || '-') === gid && [name,d.identity,d.name,d.model,d.source_ip].join(' ').toLowerCase().includes(q);
				});
				if (!members.length && (!g && ids.length || q && !name.toLowerCase().includes(q))) return null;
				var rows = members.map(function (d) {
					var pick = f.check('',picked.has(d.identity));
					pick.input.setAttribute('aria-label',_('Select %s').format(d.name));
					pick.input.addEventListener('change',function () {
						if (pick.input.checked) picked.add(d.identity); else picked.delete(d.identity);
						update();
					});
					return box('op-member',[
						box('row',[pick,cards.productImage(d),box('stack',[box('name',[d.name]),box('meta',[d.source_ip || d.identity])])]),
						box('column',[box('row',[cards.badge(d.connected ? _('Online') : _('Offline'),d.connected ? 'good' : 'neutral'),
							d.enrollment === 'review' ? cards.badge(_('Review membership'),'warn') : '',
							d.enrollment === 'led_pending' ? cards.badge(_('Waiting for LED report'),'neutral') : '',
							d.enrollment === 'preview' ? btn(_('Review settings'),function () {
								return f.preview(data,[],[d.identity]);
							},'cbi-button-action') : '',
							d.blocked ? f.link('logs',_('Check recovery'),d.blocked) : '']),
							box('muted',[d.profiles.map(function (p) { return p === 'default' ? _('Default profile') : p; }).join(' · ')]),
							f.inheritance(d,cfg)]),
						box('row',[d.radios.some(function (r) { return r.desired; }) ?
							btn(_('Copy to model template'),function () { copyFrom(data,d); },'tp-rf-tool') : '',
							btn(_('Individual override'),function () { edit(data,'overrides',d.identity); })])
					]);
				});
				return cards.section(name+' · '+members.length,rows.length ? rows : [box('muted',[_('No group members')])],
					g ? box('row',[btn(_('Edit group'),function () { edit(data,'groups',gid); }),
						btn(_('Preview changes'),function () { return f.preview(data,[],g.members); },'cbi-button-action')]) : null);
			}).filter(Boolean);
			result.replaceChildren.apply(result,items.length ? items : [box('empty',[_('No matching access points')])]);
		}
		search.addEventListener('input',draw);
		groupFilter.addEventListener('change',draw);
		var templates = Object.keys(cfg.templates).map(function (key) {
			var t = cfg.templates[key];
			return box('row tp-between',[box('stack',[box('name',[t.name]),box('meta',[[t.model,t.firmware].filter(Boolean).join(' · ')])]),
				btn(_('Edit'),function () { edit(data,'templates',key); })]);
		});
		root.append(box('row tp-between',[box('title',[_('AP groups')]),box('row',[
			f.link('aps',_('Access points')),btn(_('New group'),function () {
				edit(data,'groups',null,Array.from(picked));
			},'cbi-button-action')])]),
			box('row tp-between',[box('row',[search,groupFilter]),selection]),result,
			f.more(_('Advanced settings'),[cards.section(_('Model templates'),templates,box('row',[
				btn(_('Global defaults'),function () { edit(data,'defaults','global'); }),
				btn(_('New template'),function () { edit(data,'templates'); })]))]));
		draw(); update();
		if (hash.get('edit') && cfg.groups[hash.get('edit')]) edit(data,'groups',hash.get('edit'));
		if (hash.get('new') === '1') edit(data,'groups',null,Array.from(picked));
		return root;
	},
	handleSave:null,handleSaveApply:null,handleReset:null
});
