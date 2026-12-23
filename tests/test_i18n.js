'use strict';
const fs = require('node:fs');
const assert = require('node:assert/strict');
const source = fs.readFileSync(__dirname + '/../luci-app-tpac/htdocs/luci-static/resources/tpac_i18n.js', 'utf8');
const translations = new Map([
	['Adopted', '已收养'], ['Pending adoption', '待收养'],
	['no discovered access point %s', '未发现接入点 %s'],
	['AP identity is required', '缺少标识'],
	['tpacd ISAPI not reachable (HTTP %s)', '管理接口不可用（HTTP %s）'],
	['Configuration update timed out', '配置超时']
]);
const tr = new Function('baseclass', '_', source)({ extend: obj => obj }, key => translations.get(key) || key);
assert.equal(tr.state('pending'), '待收养');
assert.equal(tr.state('adopted'), '已收养');
assert.equal(tr.error({message: 'no discovered access point aa:bb'}), '未发现接入点 aa:bb');
assert.equal(tr.error({message: 'no discovered access point '}), '缺少标识');
assert.equal(tr.message('tpacd ISAPI not reachable (HTTP 503)'), '管理接口不可用（HTTP 503）');
assert.equal(tr.message('Configuration update timed out'), '配置超时');
assert.equal(tr.message('Unknown event'), 'Unknown event');
translations.set('Waiting for confirmation', '等待确认');
translations.set('Configuration timed out', '配置下发超时');
translations.set('Confirmed by AP', 'AP 已确认');
assert.equal(tr.state(' Pending ', 'adoption'), '待收养');
assert.equal(tr.state('pending', 'apply'), '等待确认');
assert.equal(tr.state('timed_out', 'apply'), '配置下发超时');
assert.equal(tr.state('succeeded', 'apply'), 'AP 已确认');
assert.equal(tr.profile({builtin:false, name:'pending'}), 'pending');

// Exercise the packaged catalog with real event codes, including legacy raw titles.
const po = fs.readFileSync(require('./components') + '/luci-i18n-tpac-zh-cn/po/zh_Hans/tpac.po', 'utf8');
for (const [, en, zh] of po.matchAll(/^msgid "([^"]+)"\nmsgstr "([^"]+)"/gm))
	translations.set(en, zh);
const ui = fs.readFileSync(__dirname + '/../luci-app-tpac/htdocs/luci-static/resources/tpac_ui.js', 'utf8');
const cards = new Function('rpc','baseclass','tr','_',ui)(
	{ declare: () => null }, { extend: obj => obj }, tr, key => translations.get(key) || key);
for (const [event, title] of Object.entries({
	client_connect:'客户端已连接', sta_disassoc:'客户端已断开连接', client_ip:'已获取客户端 IP 地址',
	client_roam:'客户端已漫游至另一台 AP', config_failed:'配置下发失败', port_failed:'接入点拒绝了网口 VLAN 配置'
})) assert.equal(tr.eventTitle({event, title:'Disassociated'}), title);
const roam = cards.eventInfo({event:'client_roam', identity:'aa', previous_ap_alias:'前台',
	client_ap_alias:'会议室', data:{previous_ap:'old', ap:'new', ssid:'Demo'}});
assert.equal(roam.category, 'client');
assert.equal(roam.details, 'aa · Demo · 前台 → 会议室');
assert.ok(roam.search.includes('old'));
assert.ok(cards.eventInfo({event:'port_timeout'}).issue);
assert.equal(cards.eventInfo({event:'port_confirmed'}).category, 'config');
assert.equal(cards.eventInfo({event:'dtls_established'}).category, 'ap');
const stamp = new Date(2026, 11, 1, 17, 2, 3).getTime() / 1000;
const local = cards.eventInfo({event:'client_connect', timestamp:stamp, time:'2026-12-01 09:02:03'});
assert.equal(local.time, '2026-12-01 17:02:03');
assert.equal(local.original, '2026-12-01 09:02:03');
