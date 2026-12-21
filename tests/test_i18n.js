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
