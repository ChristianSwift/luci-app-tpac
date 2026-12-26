'use strict';
'require baseclass';

// ISAPI keeps its original messages for non-LuCI clients. Translate only
// the fixed portions; device identifiers and user-defined names stay intact.
var templates = [
	'error code %s', 'the AP rejected the firmware offer: result %s, vendor value %s',
	'the AP rejected block %s: result %s, vendor value %s',
	'firmware offer timed out after %ss', 'firmware transfer was not requested by the AP after %ss',
	'block %s not acknowledged after %s tries',
	'no discovered access point %s', 'no access point %s', 'could not adopt %s',
	'%s is not adopted or not connected', '%s is not adopted', 'profile %s not found',
	'no package %s', 'unsupported country: %s', 'unsupported security type: %s',
	'unsupported auth/cipher: %s', 'unsupported cipher: %s', 'unsupported auth: %s',
	'unsupported wlan fields: %s', '%s must be a boolean',
	'refusing to overwrite foreign dhcp option 138 in section %s',
	'tpacd ISAPI not reachable (HTTP %s)', 'signature check failed: %s',
	'unable to read package: %s', 'expected one .bin in the package, found %s',
	'Firmware upload failed: %s', 'Reset response: %s', 'unknown key index %s',
	'package is for %s, not %s', 'profile %s network %s: %s',
	'profile %s network %s is on no band',
	'profile %s network %s must be an object with an SSID',
	'no free %s slot left for profile %s', 'profile %s has no free %s slot for %s',
	'profile %s: the two networks named %s differ',
	'Image sent with %s retransmissions; reset requested so the AP installs it'
].map(function(key) {
	return [key, new RegExp('^' + key.replace(/[()]/g, '\\$&').replace(/%s/g, '(.+?)') + '$')];
});

function message(value) {
	var text = String(value || '').trim();
	if (!text) return '';
	var apError = /^AP ([^ ]+): (.+)$/.exec(text);
	if (apError) return apError[1] + ' · ' + message(apError[2]);
	if (text === 'no result code') return _('No result code');
	if (text.indexOf('Firmware upload failed: ') === 0 || text.indexOf('Reset response: ') === 0) {
		var i = text.indexOf(': ') + 2;
		return _(text.slice(0, i) + '%s').format(message(text.slice(i)));
	}
	if (text === 'no discovered access point') return _('AP identity is required');
	for (var i = 0; i < templates.length; i++) {
		var match = templates[i][1].exec(text);
		if (!match) continue;
		var key = templates[i][0], n = 1;
		if (key === 'profile %s network %s: %s' || key === 'signature check failed: %s')
			match[match.length - 1] = _(match[match.length - 1]);
		return _(key).replace(/%s/g, function() { return match[n++]; });
	}
	return _(text);
}

function error(res, fallback) {
	var detail = String(res.message || '').trim();
	var localized = message(detail);
	if (localized && localized !== detail) return localized;
	var reasons = {
		bad_request: _('Invalid request parameters'), bad_json: _('Invalid JSON'),
		bad_image: _('Invalid firmware image'), refused: _('Request refused'),
		not_found: _('Resource not found'), internal: _('Controller error'),
		unauthorized: _('invalid or missing token'), unreachable: _('Unreachable'),
		dhcp_sync_failed: _('DHCP sync failed'), not_ready: _('AP is not adopted or not connected')
	};
	var reason = Object.prototype.hasOwnProperty.call(reasons, res.error) ? reasons[res.error] : null;
	return (reason || fallback || _('Request failed')) + (detail ? ': ' + detail : '');
}

return baseclass.extend({
	message: message,
	error: error,

	// Discovery and configuration both use "pending", with different meanings.
	state: function(value, context) {
		var key = String(value == null ? '' : value).trim().toLowerCase().replace(/[- ]/g, '_');
		switch (key) {
		case 'pending': return context === 'apply' ? _('Waiting for confirmation') : _('Pending adoption');
		case 'discovered': case 'unadopted': case 'pending_adoption': return _('Pending adoption');
		case 'adopted': return _('Adopted');
		case 'on': case 'true': case 'enabled': return _('Enabled');
		case 'off': case 'false': case 'disabled': return _('Disabled');
		case 'connected': case 'online': return _('Online');
		case 'offline': case 'disconnected': return _('Offline');
		case 'waiting': return _('Waiting for confirmation');
		case 'configuring': case 'applying': return _('Applying configuration');
		case 'confirmed': case 'succeeded': return _('Confirmed by AP');
		case 'failed': return _('Configuration delivery failed');
		case 'timeout': case 'timed_out': return _('Configuration timed out');
		case 'unchanged': return _('Unchanged');
		case 'skipped': return _('Skipped after timeout');
		case 'queued': return _('Queued');
		case 'reconnecting': return _('Reconnecting');
		case 'uploading': return _('Firmware transfer in progress');
		case 'installing': return _('Installing firmware');
		case 'done': return _('Completed');
		case '': return context === 'apply' ? _('No status reported') : '-';
		default: return _('Unknown status') + ' (' + value + ')';
		}
	},

	profile: function(p) {
		if (!p.builtin && !['guest', 'iot'].includes(p.name)) return p.name;
		switch (p.name) {
		case 'default': return _('Default profile');
		case 'guest': return _('Guest profile') + ' (guest)';
		case 'iot': return _('IoT profile') + ' (iot)';
		default: return p.name;
		}
	},

	delivery: function(dev) {
		var lines = [this.state(dev.apply_status, 'apply')];
		var slots = dev.apply_slots || {};
		Object.keys(slots).forEach(function(slot) {
			var entry = slots[slot], radio = /^radio(\d+)_wlan(\d+)$/.exec(slot);
			var label = radio ? _('Radio %s / WLAN %s').format(radio[1], radio[2]) : slot;
			lines.push(label + ' · ' + entry.ssid + ' · ' + this.state(entry.state, 'apply')
				+ (entry.message ? ' · ' + message(entry.message) : ''));
		}, this);
		return lines.join('\n');
	},

	eventTitle: function(ev) {
		var d = ev.data || {};
		if (ev.event === 'config_timeout') {
			if (d.transaction == null || d.tries == null) return _('Configuration update timed out');
			return _('Configuration request %s timed out after %s attempts').format(
				'0x' + ('0' + Number(d.transaction).toString(16).toUpperCase()).slice(-2), d.tries);
		}
		if (ev.event === 'led_changed')
			return d.to === 'on' ? _('AP indicator turned on') : d.to === 'off' ? _('AP indicator turned off') : _('AP indicator changed');
		if (ev.event === 'config_failed' && (d.radio_check || ev.title === 'Dual-band radio verification failed'))
			return _('Dual-band radio verification failed');
		switch (ev.event) {
		case 'client_connect': return _('Client connected');
		case 'client_admission_denied': return _('MAC admission denied');
		case 'client_disconnect': return ({
			queued:_('Disconnect queued'),sent:_('Administrator requested a disconnect'),
			accepted:_('AP accepted the request. Waiting for the client to leave.'),
			left:_('Client left after the disconnect request'),
			reconnected:_('Client reconnected after the disconnect request'),
			roamed:_('Client roamed after the disconnect request'),
			rejected:_('AP rejected the disconnect request'),
			cancelled:_('Disconnect cancelled. AP or client status changed.'),
			unconfirmed:_('Disconnect unconfirmed. No retry was sent.')
		})[d.state] || _('Force disconnect');
		case 'sta_disassoc': return _('Client disconnected');
		case 'client_transition':
			if (d.reconnected === 1) return _('Client reconnected');
			if (d.previous_ssid !== d.ssid) return _('Client changed wireless network');
			if (d.previous_radio !== d.radio) return _('Client changed band');
			if (d.previous_bssid && d.bssid && d.previous_bssid !== d.bssid) return _('Client switched BSSID');
			return _('Client connection changed');
		case 'fleet_timer': return d.to === 'off' ? _('Scheduled LED off') : _('Scheduled LED on');
		case 'fleet_job': return ({sent:_('Task sent to AP'),sending:_('Sending task'),confirming:_('Confirm trial'),
			committing:_('Saving on AP'),completed:_('Task completed'),verify:_('Check connectivity'),
			rolling_back:_('Rolling back'),recovery_failed:_('Recovery failed'),cancelled:_('Cancelled'),
			paused:_('Task paused'),pilot_check:_('Review pilot AP'),partial:_('Partially completed')})[d.state] || _('Fleet task');
		case 'client_roam': return _('Client roamed to another AP');
		case 'client_ip': return _('Client IP address reported');
		case 'adopted': return _('AP adopted');
		case 'forgotten': return _('AP removed from controller');
		case 'dtls_alert': return _('Control channel closed by the AP');
		case 'channel_timeout': return _('AP control channel timed out');
		case 'dtls_established': return _('AP control channel established');
		case 'joined': return _('AP joined, sending configuration');
		case 'ap_model': return _('AP model reported');
		case 'reboot_requested': return _('AP reboot requested');
		case 'reset_requested': return _('AP factory reset requested');
		case 'profiles_selected': return _('Wi-Fi profiles assigned to AP');
		case 'config_complete': return _('AP confirmed configuration');
		case 'config_reused': return _('AP configuration matched, verifying both radios');
		case 'config_failed': return _('Configuration delivery failed');
		case 'wlan_sent': return _('WLAN configuration sent to AP');
		case 'wlan_succeeded': return _('AP confirmed WLAN configuration');
		case 'wlan_failed': return _('WLAN configuration failed');
		case 'country_applied': return _('AP country or region applied');
		case 'maintenance_confirmed': return _('AP accepted connection settings');
		case 'maintenance_failed': return _('AP rejected connection settings');
		case 'maintenance_timeout': return _('Connection settings confirmation timed out');
		case 'maintenance_unsaved': return _('AP accepted connection settings but storage failed');
		case 'port_confirmed': return _('AP accepted port VLANs');
		case 'port_failed': return _('AP rejected port VLANs');
		case 'port_timeout': return _('Port VLAN confirmation timed out');
		case 'radio_wlan': return _('Restoring SSID on radio') + ' · ' + (d.slot || '');
		case 'radio_repairing': return _('Rebuilding SSIDs on this radio');
		case 'radio_repaired': return _('SSIDs rebuilt. Check them with a wireless client.');
		case 'radio_applying': return _('Sending radio settings');
		case 'radio_committing': return _('Saving verified settings');
		case 'radio_confirmed': return _('Radio settings saved');
		case 'radio_local_channel': return _('AP selected a new channel');
		case 'radio_rolling_back': return _('Restoring previous settings');
		case 'radio_restoring_tag': return _('Saving restored settings');
		case 'radio_rolled_back': return _('Previous settings restored');
		case 'radio_recovery_failed': return _('Radio recovery failed');
		case 'radio_recovery': return _('Dual-band radio recovery initiated');
		case 'upgrade_requested': return _('AP firmware upload requested');
		case 'upgrade_started': return _('AP firmware upload started');
		case 'upgrade_failed': return _('AP firmware upload failed');
		case 'upgrade_resetting': return _('Firmware sent, AP restart requested');
		case 'upgrade_reset_answered': return _('AP responded to the firmware reset request');
		default: return message(ev.title) || this.event(ev.event);
		}
	},

	event: function(code) {
		switch ((code || '').split('_')[0]) {
		case 'dtls': case 'channel': return _('Control channel');
		case 'client': case 'sta': return _('Client');
		case 'profiles': case 'config': case 'country': case 'wlan': return _('Wireless configuration');
		case 'upgrade': return _('Firmware');
		case 'port': return _('LAN port VLANs');
		case 'led': return _('Indicator light');
		case 'ap': case 'joined': case 'adopted': case 'forgotten': case 'reset': case 'reboot': return _('Access point');
		default: return _('Unknown event type');
		}
	},

	dhcp: function(d) {
		if (d.ok === false) return error(d, _('DHCP sync failed'));
		return [
			_('DHCP assist') + ': ' + (d.dhcp_assist ? _('Enabled') : _('Disabled')),
			_('Controller IP') + ': ' + (d.controller_ip || '-'),
			_('Vendor class (option 60)') + ': ' + (d.vendor_class || '-'),
			_('Managed options') + ': ' + ((d.managed || []).map(function(o) {
				return o.section + ' → ' + o.value;
			}).join('; ') || _('None')),
			_('DHCP networks') + ': ' + ((d.networks || []).map(function(o) {
				return o.section + ' → ' + (o.dhcp_option || []).join('; ');
			}).join('\n') || _('None'))
		].join('\n');
	},

	firmware: function(result) {
		var labels = {
			model: _('Model'), hardware: _('Hardware'), current: _('Current version'),
			latest: _('Latest version'), update_available: _('Update available'),
			package: _('Package file'), verified: _('Verified'), installable: _('Installable'),
			reason: _('Reason'), identity: _('Identity'), ok: _('Status')
		};
		return Object.keys(result).map(function(k) {
			var v = result[k];
			if (typeof v === 'boolean') v = v ? _('yes') : _('no');
			else if (k === 'reason') v = message(v);
			return (labels[k] || k) + ': ' + (v == null ? '-' : v);
		}).join('\n');
	}
});
