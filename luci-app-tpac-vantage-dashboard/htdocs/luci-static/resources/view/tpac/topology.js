'use strict';
'require view';
'require tpac_charts as charts';

return view.extend({
	render: function () { return charts.attach(null); },
	handleSave: null, handleSaveApply: null, handleReset: null
});
