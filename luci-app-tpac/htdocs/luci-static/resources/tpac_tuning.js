'use strict';
'require baseclass';
'require tpac_i18n as tr';
'require rpc';
'require ui';
'require tpac_ui as cards';
'require tpac_fleet as f';

var measures = rpc.declare({object:'tpac',method:'measurements',expect:{}});
var past = rpc.declare({object:'tpac',method:'tuning_history',expect:{}});
var box = cards.box, btn = f.button;
var metricNames = {channel:_('Channel'),power:_('Transmit power'),mode:_('Wireless mode'),width:_('Channel width'),
	busy:_('Channel utilization'),neighbors:_('Neighbor APs'),noise:_('Noise floor'),retry:_('Retries'),load:_('Load'),
	coverage:_('Coverage samples'),scan_ms:_('Scan duration'),signal:_('Latest client signal at AP'),associations:_('Associated clients')};

function policyFor(d,n) {
	var prefix = 'policy/'+n+'/', policy = {};
	Object.keys(d.effective || {}).forEach(function (k) {
		if (k.startsWith(prefix)) policy[k.slice(prefix.length)] = d.effective[k];
	});
	return policy;
}
function policyEditor(data,d,n) {
	var layer = JSON.parse(JSON.stringify(data.config.overrides[d.identity] || {}));
	var band = String(n), current = layer.policies?.[band] || {}, values = policyFor(d,n);
	var choices = {}, inputs = [], backup = data.manual[d.identity]?.[band] || {};
	function add(key, options) {
		var inherited = ['',_('Inherit')];
		var pick = f.select([inherited].concat(options),current[key] ?? '');
		choices[key] = pick;
		inputs.push(f.field(f.names[key],pick));
	}
	['channel','power'].forEach(function (field) {
		add(field,[['manual',_('Manual')],['auto',_('Automatic (AC)')]]);
	});
	['frozen','allow_width'].forEach(function (field) {
		add(field,[[true,_('Enabled')],[false,_('Disabled')]]);
	});
	add('interval',[[0,_('Manually')]].concat([15,30,60,180,360,720,1440].map(function (v) { return [v,_('Every %s min').format(v)]; })));
	var available = d.radios.find(function (r) { return r.radio_id === n; })?.candidates || {};
	var pools = ['channel','power'].map(function (k) {
		return f.pool(k,available[k] || [],current[k+'s'],current[k+'s'] == null ? values[k+'s'] : null);
	});
	var windowEditor = f.maintenance(current.maintenance);
	var restore = f.check(_('Restore original manual values'),false);
	var enabled = Object.keys(backup).filter(function (key) { return values[key] === 'auto'; });
	var summaries = ['channel','power'].map(function (key) {
		return cards.fact(f.names[key],f.format(key,values[key] || 'manual')+' · '+
			f.source(d.sources?.['policy/'+n+'/'+key],data.config));
	});
	function show() { ui.showModal(_('AC coordination'),[body]); }
	function save() {
		var opts = Object.assign({},current);
		Object.keys(choices).forEach(function (key) {
			var v = choices[key].value;
			if (v === '') delete opts[key];
			else opts[key] = v === 'manual' || v === 'auto' ? v : JSON.parse(v);
		});
		layer.policies ||= {};
		pools.forEach(function (item) { item.read(opts); });
		layer.policies[band] = opts;
		windowEditor.read(opts);
		if (restore.input.checked) enabled.forEach(function (key) {
			opts[key] = 'manual';
			layer.radios ||= {};
			layer.radios[band] ||= {};
			layer.radios[band][key] = backup[key];
		});
		return f.preview(data,[{kind:'overrides',id:d.identity,value:layer}],[d.identity],null,show);
	}
	var body = box('op-modal tpac',[cards.heading(d.name,cards.badge(f.band(n),'blue')),box('op-grid',summaries),
		box('op-grid',inputs),box('op-grid',pools.map(function (p) { return p.node; })),
		windowEditor.node,enabled.length ? box('row',[restore,box('meta',[enabled.map(function (k) {
			return f.names[k]+' '+f.format(k,backup[k]);
		}).join(' · ')])]) : '',box('muted',[_('Scheduled calculations only make recommendations. Changes require an AP trial and confirmation.')]),
		box('row tp-modal-actions',[btn(_('Cancel'),ui.hideModal,'',true),btn(_('Preview changes'),save,'cbi-button-action')])]);
	show();
}
function readMetric(item) {
	var value = item.value;
	if (item.state !== 'fresh') return item.state === 'expired' ? _('Expired') : _('Not reported');
	if (item.field === 'neighbors') return String(value.length);
	if (item.field === 'signal') return value+' dBm';
	if (item.field === 'coverage') return value.points+' · '+value.edge+' dBm';
	if (item.field === 'busy' || item.field === 'noise') return Object.keys(value).map(function (ch) {
		return ch+' · '+value[ch]+(item.field === 'busy' ? '%' : ' dBm');
	}).join('  /  ') || '—';
	if (item.field === 'load' || item.field === 'retry') return value+'%';
	if (item.field === 'scan_ms') return value+' ms';
	return f.format(item.field,value);
}
function measurements(r) {
	if (!r) return '';
	return f.more(_('Measurements'),r.metrics.map(function (item) {
		var source = {survey:_('Local survey'),client_probe:_('Client probe'),ap_resource:_('AP report')}[item.source];
		return box('op-line',[metricNames[item.field],E('strong',{},[readMetric(item)]),box('muted',[
			[source,item.at ? f.when(item.at) : '',item.window ? item.count+' × '+item.window+' s' : ''].filter(Boolean).join(' · ') || '—'])]);
	}));
}
function spectrum(r, survey) {
	var channels = r.allowed?.channel || [];
	if (!channels.length) return '';
	var busy = survey?.metrics.find(function (m) { return m.field === 'busy' && m.state === 'fresh'; })?.value || {};
	var width = r.desired?.width, ch = r.observed?.channel, chosen = Number(r.radio_id) === 2;
	var block = function (x) { return chosen ? Math.floor((x-36)/(width/5)) : x; };
	var lane = box('op-spectrum',channels.map(function (channel) {
		var active = ch === channel, same = ch && block(channel) === block(ch), value = busy[channel];
		var bar = E('span',{'class':'tp-op-level'});
		if (value != null) bar.style.height = Math.min(100,Math.max(0,value))+'%';
		return box('op-ch'+(same ? ' occupied' : '')+(active ? ' primary' : ''),[
			box('op-wave',[bar,E('span',{},[value == null ? '—' : value+'%'])]),E('span',{},[String(channel)])]);
	}));
	var detail = chosen && width === 80 && new Set(channels.map(block)).size === 1 ? f.reason('one_block') : _('Channel utilization');
	return box('stack',[lane,box('muted',[detail])]);
}
function matrix(info) {
	function flag(value) {
		return E('span',{'class':value ? 'tp-op-yes' : 'tp-muted'},[value ? _('Yes') : _('Unknown')]);
	}
	return f.more(_('Measurement capabilities'),[box('op-matrix',[
		E('strong',{},[_('Metric')]),_('Local'),_('Upload'),_('Parser'),_('Verified')
	].map(function (v) { return box('muted',[v]); }).concat(Object.entries(info.capabilities).flatMap(function (pair) {
		var cap = pair[1];
		return [E('strong',{},[metricNames[pair[0]]]),flag(cap.local),flag(cap.upload),flag(cap.parsed),flag(cap.verified)];
	})))]);
}
function radioCard(data,d,r,info) {
	var n = r.radio_id, policy = policyFor(d,n), live = r.observed || {}, measure = info?.radios.find(function (x) { return x.number === n; });
	var modes = ['channel','power'].map(function (k) { return f.names[k]+' · '+f.format(k,policy[k] || 'manual'); });
	return box('op-band '+(n === 1 ? 'tp-green' : 'tp-blue'),[
		box('row tp-between',[box('row tp-band-label',[cards.icon('wifi'),f.band(n)]),
			r.desired ? btn(_('AC coordination'),function () { policyEditor(data,d,n); },'tp-rf-tool') : f.badge('unsupported')]),
		box('op-facts',[cards.fact(_('Current channel'),String(live.channel || '—')),
			cards.fact(_('Configured width'),f.format('width',r.desired?.width)),cards.fact(_('Reported power'),f.format('power',live.power))]),
		spectrum(r,measure),box('row',[box('muted',[modes.join('   /   ')]),policy.frozen ? cards.badge(_('Frozen'),'warn') : '']),
		measurements(measure)
	]);
}


function recommendations(rows,devices) {
	return rows.flatMap(function (row) {
		var d = devices.find(function (item) { return item.identity === row.identity; });
		return (row.suggestions || []).map(function (s) {
			var content = [box('row tp-between',[box('row',[E('strong',{},[d?.name || row.identity]),
				cards.badge(f.band(s.number),s.number === 1 ? 'good' : 'blue')]),
				s.deferred ? cards.badge(_('Recalculate after the first trial'),'warn') :
				f.badge(row.state === 'ready' && !Object.keys(s.patch || {}).length ? 'unchanged' : row.state)]),
				box('muted',[s.reasons.map(f.reason).join(' · ')]),row.reason ? box('problem',[tr.message(row.reason)]) : ''];
			if (s.current && s.proposal) content.push(box('op-facts',['channel','width','power'].map(function (k) {
				return cards.fact(f.names[k],f.format(k,s.current[k]) + (s.current[k] !== s.proposal[k] ? ' → '+f.format(k,s.proposal[k]) : ''));
			})));
			if (s.candidates?.length) {
				var maximum = Math.max.apply(null,s.candidates.map(function (v) { return v.score; }).concat([1]));
				content.push(f.more(_('Candidate costs'),s.candidates.map(function (v) {
					var bar = E('span');
					bar.style.width = Math.max(1,100*v.score/maximum)+'%';
					return box('stack',[box('row tp-between',[v.channel+' · '+v.width+' MHz',box('number',[String(v.score)])]),
						box('op-bar',[bar]),box('muted',[_('Utilization %s · overlap %s · change %s · capacity %s')
							.format(v.busy == null ? _('Unknown') : v.busy+'%',v.coupling,v.switch,v.width_cost)])]);
				})));
			}
			return box('op-entry',content);
		});
	});
}
function importSurvey() {
	var input = E('input',{type:'file',accept:'application/json,.json'});
	var note = box('problem');
	function submit() {
		var file = input.files[0];
		if (!file || file.size > 65536) throw Error(_('Choose a JSON survey under 64 KiB'));
		return file.text().then(JSON.parse).then(function (sample) { return f.action('ingest',sample); })
			.then(function () { location.reload(); }).catch(function (err) { note.textContent = err.message; });
	}
	ui.showModal(_('Import survey'),[box('op-modal tpac',[f.field(_('Survey file'),input),
		box('muted',[_('One AP and band per file. Include the measurement time, window and sample count. Surveys expire after five minutes.')]),
		note,box('row tp-modal-actions',[btn(_('Cancel'),ui.hideModal,'',true),btn(_('Import'),submit,'cbi-button-action')])])]);
}
return baseclass.extend({
	load:function () { return Promise.all([f.load(),measures().then(f.checked),past().then(f.checked)]); },
	render:function (payload) {
		var data = payload[0], sensors = payload[1].devices, history = payload[2].history;
		var root = box('column tp-tuning'), result = box('column'), devices = box('column'), group = data.config.groups;
		var scope = f.select([['',_('All APs')]].concat(Object.keys(group).map(function (gid) {
			return ['g/'+gid,group[gid].name];
		}),data.devices.map(function (d) { return ['a/'+d.identity,d.name+' · '+(d.source_ip || d.identity)]; })));
		scope.setAttribute('aria-label',_('Target'));
		scope.classList.add('tp-op-scope');
		var maps = data.floorplans || [], requested = (location.hash.match(/^#floorplan=([a-zA-Z0-9_-]+\.\d+)$/) || [])[1];
		var mapSelect = f.select([['',_('Surveys only')]].concat(maps.map(function (m) {
			return [m.id+'.'+m.revision,m.name+' · r'+m.revision];
		})),requested || '');
		mapSelect.setAttribute('aria-label',_('Wireless planning'));
		var stale = requested && mapSelect.value !== requested;
		var warning = box('problem',[_('Wireless plan changed. Reload it before continuing')]);
		if (stale) {
			mapSelect.append(E('option',{value:'stale',disabled:true},[_('Expired')]));
			mapSelect.value = 'stale';
		}
		function targets() {
			var map = maps.find(function (m) { return m.id+'.'+m.revision === mapSelect.value; });
			return data.devices.filter(function (d) {
				return (!map || map.members.includes(d.identity)) &&
					(!scope.value || scope.value === 'a/'+d.identity || scope.value === 'g/'+d.group);
			});
		}
		function calculate() {
			if (stale || !targets().length) return;
			var current = scope.value, selected = mapSelect.value;
			var args = {revision:data.revision,targets:targets().map(function (d) { return d.identity; })};
			if (selected) args.floorplan = {id:selected.split('.')[0],revision:Number(selected.split('.')[1])};
			return f.action('optimize',args)
				.then(function (plan) {
					if (!root.isConnected || current !== scope.value || selected !== mapSelect.value) return;
					var rows = recommendations(plan.rows,data.devices);
					result.hidden = false;
					result.replaceChildren(cards.section(_('Recommendations'),rows.length ? rows : [box('muted',[_('No supported radios')])],
						plan.counts.ready ? btn(_('Preview changes'),function () { f.review(plan,data); },'cbi-button-action') : f.badge('unchanged')));
					result.scrollIntoView({block:'nearest'});
				});
		}
		function draw() {
			result.hidden = true;
			warning.hidden = !stale;
			run.disabled = !f.writable() || !!stale || !targets().length;
			var cardsList = targets().map(function (d) {
				var info = sensors.find(function (row) { return row.identity === d.identity; });
				return box('card',[box('row tp-between',[box('row',[cards.productImage(d),box('stack',[box('name',[d.name]),
					box('meta',[[d.source_ip,d.model].filter(Boolean).join(' · ')])])]),
					box('row',[box('muted',[_('Last contact')+' · '+f.when(info?.last_contact)]),
					cards.badge(d.connected ? _('Online') : _('Offline'),d.connected ? 'good' : 'neutral')])]),
					box('op-bands',d.radios.map(function (r) { return radioCard(data,d,r,info); })),
					info ? matrix(info) : '',info?.radios[0] ? f.more(_('Unattended changes'),[
						box('row',[cards.badge(_('Disabled'),'neutral'),_('No verified autonomous actions on this firmware')]),
						box('op-bands',info.radios.map(function (radio) {
							var g = radio.guard;
							return box('stack',[box('row',[E('strong',{},[f.band(radio.number)]),
								g.maintenance ? f.format('maintenance',g.maintenance) : '']),
								box('muted',[g.reasons.map(f.reason).join(' · ')]),
								box('row',f.parts([_('Matching windows')+' · '+g.windows+' / '+g.required,
									_('Attempts in 24 h')+' · '+g.attempts_24h+' / '+g.limit,
									g.cooldown ? _('Cooldown')+' · '+Math.ceil(g.cooldown/60)+' min' : '']))]);
						}))]) : '']);
			});
			devices.replaceChildren.apply(devices,cardsList.length ? cardsList : [box('muted',[_('No matching access points')])]);
		}
		scope.addEventListener('change',draw);
		var run = btn(_('Calculate'),calculate,'cbi-button-action');
		mapSelect.addEventListener('change',function () { stale = false; draw(); });
		var status = E('div',{'class':'tp-muted',role:'status'},[
			data.paused ? _('Optimization paused') : _('Automatically select channel and power for idle radios')]);
		async function automatic() {
			var changed = 0, missing = false;
			status.textContent = _('Analyzing wireless conditions…');
			try {
				var snapshot = await f.load();
				if (!snapshot.devices.some(function (d) {
					return d.connected && d.radios.some(function (r) { return r.can_apply; });
				})) {
					status.textContent = _('Waiting for current AP radio reports');
					return;
				}
				for (var d of snapshot.devices.filter(function (dev) { return dev.connected; })) {
					for (var radio of d.radios) {
						if (!root.isConnected) return;
						if (!radio.can_apply || ![1,2].includes(radio.radio_id)) continue;
						var args = {automatic:true,revision:snapshot.revision,targets:[d.identity],number:radio.radio_id};
						var project = (snapshot.floorplans || []).find(function (m) {
							return m.scheduled && m.members.includes(d.identity);
						});
						if (project) args.floorplan = {id:project.id,revision:project.revision};
						var plan = await f.action('optimize',args);
						if (!plan.counts.ready) {
							missing = missing || plan.rows.some(function (row) {
								return (row.suggestions || []).some(function (item) {
									return item.reasons.some(function (r) { return ['missing_measurement','expired','incomplete_window'].includes(r); });
								});
							});
							continue;
						}
						if (!root.isConnected) return;
						status.textContent = _('Applying and verifying changes…');
						var job = await f.action('start',{preview:plan.id,key:f.id()});
						while (!['completed','partial','paused','cancelled','interrupted','recovery_failed'].includes(job.state)) {
							await new Promise(function (done) { setTimeout(done,2000); });
							if (!root.isConnected) return;
							job = (await f.load()).jobs.find(function (j) { return j.id === job.id; });
							if (!job) throw Error(_('Request failed'));
						}
						if (job.state !== 'completed') {
							status.textContent = _('Optimization stopped. Check tasks for details.');
							return;
						}
						changed++;
						data = await f.load();
						sensors = (await measures().then(f.checked)).devices;
						draw();
					}
				}
				status.textContent = changed ? _('Optimized radios: %d').format(changed) :
					missing ? _('Insufficient measurements. Settings unchanged.') : _('No eligible changes. Settings unchanged.');
			} catch (err) {
				status.textContent = _('Optimization stopped. Check tasks for details.');
				throw err;
			}
		}
		var go = btn(_('Start optimization'),automatic,'cbi-button-action');
		go.disabled = !f.writable() || data.paused;
		root.append(box('row tp-between',[box('title',[_('Radio optimization')]),f.link('logs',_('Task history'),'tasks')]),
			box('card tp-quick',[box('row',[box('quick-icon tp-lime',[cards.icon('ap')]),
				box('stack',[box('name',[_('Automatic optimization')]),status])]),
				data.paused ? btn(_('Resume calculations'),function () {
					return f.action('pause',{paused:false}).then(function () { location.reload(); });
				}) : go]));
		if (data.planning_available) root.append(box('card tp-quick',[
			box('row',[cards.icon('edit'),box('name',[_('Wireless planning')])]),f.link('floorplan',_('Open floor plan'))]));
		root.append(f.more(_('Advanced settings'),[
			warning,box('row tp-between',[box('row',[scope,maps.length || stale ? mapSelect : '',run]),box('row',[
				btn(_('Import survey'),importSurvey),btn(data.paused ? _('Resume calculations') : _('Pause calculations'),function () {
					return f.action('pause',{paused:!data.paused}).then(function () { location.reload(); });
				})])]),result,devices,
			cards.section(_('Scheduled recommendations'),history.length ? history.slice().reverse().map(function (entry) {
				return f.more(f.when(entry.at)+(entry.floorplan ? ' · '+_('Wireless planning')+' r'+entry.floorplan.revision : ''),recommendations(entry.rows,data.devices));
			}) : [box('muted',[_('No scheduled calculations yet')])])],!!requested));
		draw();
		root.id = 'tuning';
		if (requested || location.hash === '#tuning')
			requestAnimationFrame(function () { root.scrollIntoView({block:'start'}); });
		return root;
	}
});
