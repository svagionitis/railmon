'use strict';

(function () {
  var activeStateFilter = '';
  var STATES = ['', 'DROPPED', 'FROZEN', 'STALE', 'TUNNEL', 'STATION_DWELL', 'HEALTHY'];

  function renderTable(DOM, headers, rows, emptyMsg) {
    if (!rows.length) {
      return DOM.el('div', { className: 'dash-empty', text: emptyMsg });
    }
    var thead = DOM.el('thead', null, [
      DOM.el(
        'tr',
        null,
        headers.map(function (h) {
          return DOM.el('th', { text: h });
        })
      ),
    ]);
    var tbody = DOM.el('tbody', null, rows);
    return DOM.el('div', { className: 'dash-table-wrap' }, [
      DOM.el('table', { className: 'dash-table' }, [thead, tbody]),
    ]);
  }

  function loadSafety() {
    var root = document.getElementById('view-safety');
    var DOM = window.RailmonDOM;
    if (!root || !DOM) {
      return;
    }

    var shUrl = activeStateFilter
      ? '/api/sensor-health?state=' + encodeURIComponent(activeStateFilter)
      : '/api/sensor-health';

    Promise.all([
      DOM.fetchJsonSafe('/api/conflicts'),
      DOM.fetchJsonSafe(shUrl),
      DOM.fetchJsonSafe('/api/slow-orders?active_only=1'),
    ]).then(function (results) {
      var confData = (results[0].ok && results[0].data) || {};
      var shData = (results[1].ok && results[1].data) || {};
      var tsrData = (results[2].ok && results[2].data) || {};

      var conflicts = Array.isArray(confData.conflicts) ? confData.conflicts : [];
      var assessments = Array.isArray(shData.assessments) ? shData.assessments : [];
      var counts = shData.counts || {};
      var slowOrders = Array.isArray(tsrData.slow_orders) ? tsrData.slow_orders : [];
      var overspeeds = Array.isArray(tsrData.overspeed_trains) ? tsrData.overspeed_trains : [];

      DOM.clearNode(root);

      var refreshBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'Refresh Safety' });
      refreshBtn.addEventListener('click', loadSafety);

      var kpis = DOM.el('div', { className: 'kpi-grid' }, [
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'Active Conflicts' }),
          DOM.el('div', { className: 'kpi-value', text: String(conflicts.length) }),
        ]),
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'Dropped / Frozen' }),
          DOM.el('div', {
            className: 'kpi-value',
            text: String((counts.DROPPED || 0) + (counts.FROZEN || 0)),
          }),
        ]),
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'Overspeeding Trains' }),
          DOM.el('div', { className: 'kpi-value', text: String(overspeeds.length) }),
        ]),
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'Active TSR Slow Orders' }),
          DOM.el('div', { className: 'kpi-value', text: String(slowOrders.length) }),
        ]),
      ]);

      var conflictRows = conflicts.map(function (c) {
        var sev = String(c.severity || 'ADVISORY').toUpperCase();
        var cls = sev === 'CRITICAL' ? 'badge-danger' : sev === 'WARNING' ? 'badge-warn' : 'badge-info';
        return DOM.el('tr', null, [
          DOM.el('td', null, [DOM.el('span', { className: 'badge-pill ' + cls, text: sev })]),
          DOM.el('td', { text: String(c.conflict_type || '--') }),
          DOM.el('td', { text: String(c.train_number_1 || '') + ' / ' + String(c.train_number_2 || '') }),
          DOM.el('td', { text: String(c.corridor_name || c.corridor_id || '--') }),
          DOM.el('td', { text: Number(c.distance_km || 0).toFixed(2) + ' km' }),
          DOM.el('td', { text: String(c.description || '') }),
        ]);
      });

      var filterBar = DOM.el(
        'div',
        { className: 'filter-pills' },
        STATES.map(function (st) {
          var btn = DOM.el('button', {
            type: 'button',
            className: 'filter-pill' + (activeStateFilter === st ? ' is-active' : ''),
            text: st || 'ALL',
          });
          btn.addEventListener('click', function () {
            activeStateFilter = st;
            loadSafety();
          });
          return btn;
        })
      );

      var shRows = assessments.map(function (a) {
        var cls = a.is_alert ? 'badge-danger' : a.state === 'HEALTHY' ? 'badge-ok' : 'badge-warn';
        return DOM.el('tr', null, [
          DOM.el('td', { text: String(a.train_number || a.train_id) }),
          DOM.el('td', null, [DOM.el('span', { className: 'badge-pill ' + cls, text: String(a.state) })]),
          DOM.el('td', { text: Number(a.elapsed_sec || 0).toFixed(1) + 's' }),
          DOM.el('td', { text: Math.round(Number(a.current_speed_kmh || 0)) + ' km/h' }),
          DOM.el('td', { text: String(a.description || '') }),
        ]);
      });

      var tsrRows = slowOrders.map(function (o) {
        return DOM.el('tr', null, [
          DOM.el('td', { text: String(o.id || '') }),
          DOM.el('td', { text: String(o.corridor_id || '') }),
          DOM.el('td', { text: String(o.name || '') }),
          DOM.el('td', null, [
            DOM.el('span', { className: 'badge-pill badge-warn', text: Math.round(Number(o.max_speed_kmh || 0)) + ' km/h' }),
          ]),
          DOM.el('td', { text: String(o.reason || '--') }),
        ]);
      });

      root.appendChild(
        DOM.el('div', { className: 'dash-section' }, [
          DOM.el('div', { className: 'dash-toolbar' }, [
            DOM.el('strong', { text: 'Safety & Watchdogs Center' }),
            refreshBtn,
          ]),
          kpis,
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'Track Conflicts (F-5.1)' }),
            renderTable(
              DOM,
              ['Severity', 'Type', 'Trains', 'Corridor', 'Distance', 'Description'],
              conflictRows,
              'No active track conflicts.'
            ),
          ]),
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'Sensor Health & Telemetry Drops (F-5.2)' }),
            filterBar,
            renderTable(
              DOM,
              ['Train', 'State', 'Elapsed', 'Speed', 'Assessment'],
              shRows,
              'No sensor assessments match filter.'
            ),
          ]),
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'Active Slow Orders / TSRs (F-5.3)' }),
            renderTable(
              DOM,
              ['ID', 'Corridor', 'Zone', 'Limit', 'Reason'],
              tsrRows,
              'No active Temporary Speed Restrictions.'
            ),
          ]),
        ])
      );
    });
  }

  if (window.RailmonRouter) {
    window.RailmonRouter.registerView('safety', {
      onMount: function () {
        loadSafety();
      },
    });
  }
})();
