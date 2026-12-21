'use strict';
'require baseclass';

// Only enhance our own provider. Do not replace the host view or its polling.
// LuCI may serve the dashboard at /admin or the login URL without a
// redirect. dispatchpath includes the resolved first child in either case.
var route = L.env.dispatchpath;
if (Array.isArray(route) ? route.join('/') === 'admin/dashboard'
                         : /\/admin\/dashboard\/?$/.test(location.pathname)) {
	var start = function () {
		var view = document.getElementById('view');
		if (!view) return;
		var attached = new WeakSet(), queued = false;
		function scan() {
			queued = false;
			view.querySelectorAll('.vt-ext-tile .vt-ext-src').forEach(function (label) {
				if (label.textContent.trim() !== 'tpac') return;
				var tile = label.closest('.vt-ext-tile');
				if (!tile || attached.has(tile) || !tile.querySelector('.vt-ext')) return;
				attached.add(tile);
				L.require('tpac_topology').then(function (mod) {
					if (tile.isConnected) mod.attach(tile);
				}).catch(function () { /* Native summary remains available. */ });
			});
		}
		var watcher = new MutationObserver(function () {
			if (!queued) { queued = true; requestAnimationFrame(scan); }
		});
		watcher.observe(view, {childList:true, subtree:true});
		scan();
	};
	if (L.loaded) start();
	else document.addEventListener('luci-loaded', start, {once:true});
}
return baseclass.extend({});
