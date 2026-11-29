'use strict';

(function () {
  function loadOps() {
    var root = document.getElementById('view-ops');
    var DOM = window.RailmonDOM;
    if (!root || !DOM) {
      return;
    }

    Promise.all([
      DOM.fetchJsonSafe('/api/health'),
      DOM.fetchJsonSafe('/api/metrics/summary'),
      DOM.fetchJsonSafe('/api/history/stats'),
    ]).then(function (results) {
      var health = (results[0].ok && results[0].data) || {};
      var metricsWrap = (results[1].ok && results[1].data) || {};
      var metricsMap = metricsWrap.metrics || {};
      var dbStats = (results[2].ok && results[2].data && results[2].data.stats) || null;

      DOM.clearNode(root);

      var refreshBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'Refresh Ops' });
      refreshBtn.addEventListener('click', loadOps);

      var kpis = DOM.el('div', { className: 'kpi-grid' }, [
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'Uptime' }),
          DOM.el('div', { className: 'kpi-value', text: Math.round(Number(health.uptime_seconds || 0)) + 's' }),
        ]),
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'SSE Clients' }),
          DOM.el('div', { className: 'kpi-value', text: String(health.active_clients || 0) }),
        ]),
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'SQLite History' }),
          DOM.el('div', { className: 'kpi-value', text: health.db_available ? 'ATTACHED' : 'OFF' }),
        ]),
        DOM.el('div', { className: 'kpi-card' }, [
          DOM.el('div', { className: 'kpi-label', text: 'Metric Families' }),
          DOM.el('div', { className: 'kpi-value', text: String(metricsWrap.family_count || 0) }),
        ]),
      ]);

      var metricTbody = DOM.el('tbody');
      Object.keys(metricsMap)
        .sort()
        .slice(0, 30)
        .forEach(function (k) {
          var v = metricsMap[k];
          var displayVal = Array.isArray(v) ? v.length + ' series' : String(v);
          metricTbody.appendChild(
            DOM.el('tr', null, [
              DOM.el('td', { text: k }),
              DOM.el('td', { text: displayVal }),
            ])
          );
        });

      var gtfsPreviewPre = DOM.el('pre', {
        className: 'dash-pre',
        text: 'Click "Preview JSON Feed" to inspect live GTFS-Realtime v2.0 output.',
      });
      var previewBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'Preview JSON Feed' });
      previewBtn.addEventListener('click', function () {
        gtfsPreviewPre.textContent = 'Loading /gtfs-rt/feed?format=json ...';
        DOM.fetchJsonSafe('/gtfs-rt/feed?format=json').then(function (res) {
          if (res.ok && res.data) {
            gtfsPreviewPre.textContent = JSON.stringify(res.data, null, 2).slice(0, 12000);
          } else {
            gtfsPreviewPre.textContent = 'Failed to fetch GTFS-RT JSON feed (HTTP ' + res.status + ').';
          }
        });
      });

      var cards = [
        DOM.el('div', { className: 'dash-toolbar' }, [
          DOM.el('strong', { text: 'Operational Observability & Open Standards' }),
          refreshBtn,
          DOM.el('a', { className: 'dash-btn dash-btn-secondary', href: '/metrics', target: '_blank', rel: 'noopener noreferrer', text: 'Raw /metrics' }),
        ]),
        kpis,
      ];

      if (dbStats) {
        cards.push(
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'SQLite WAL Database Statistics' }),
            DOM.el('div', {
              text:
                'Telemetry rows: ' +
                String(dbStats.telemetry_rows || 0) +
                ' | Trips: ' +
                String(dbStats.scheduled_trips || 0) +
                ' | Sessions: ' +
                String(dbStats.recording_sessions || 0) +
                ' | Size: ' +
                Math.round(Number(dbStats.db_size_bytes || 0) / 1024) +
                ' KB',
            }),
          ])
        );
      }

      cards.push(
        DOM.el('div', { className: 'dash-card' }, [
          DOM.el('h3', { className: 'dash-card-title', text: 'GTFS-Realtime v2.0 Feed Explorer' }),
          DOM.el('div', { className: 'dash-toolbar' }, [
            previewBtn,
            DOM.el('a', { className: 'dash-btn dash-btn-secondary', href: '/gtfs-rt/vehicle-positions', text: 'vehicle-positions.pb' }),
            DOM.el('a', { className: 'dash-btn dash-btn-secondary', href: '/gtfs-rt/trip-updates', text: 'trip-updates.pb' }),
            DOM.el('a', { className: 'dash-btn dash-btn-secondary', href: '/gtfs-rt/alerts', text: 'alerts.pb' }),
          ]),
          gtfsPreviewPre,
        ]),
        DOM.el('div', { className: 'dash-card' }, [
          DOM.el('h3', { className: 'dash-card-title', text: 'Prometheus / OpenMetrics Summary' }),
          DOM.el('div', { className: 'dash-table-wrap' }, [
            DOM.el('table', { className: 'dash-table' }, [
              DOM.el('thead', null, [
                DOM.el('tr', null, [
                  DOM.el('th', { text: 'Metric Family' }),
                  DOM.el('th', { text: 'Value / Cardinality' }),
                ]),
              ]),
              metricTbody,
            ]),
          ]),
        ])
      );

      root.appendChild(DOM.el('div', { className: 'dash-section' }, cards));
    });
  }

  if (window.RailmonRouter) {
    window.RailmonRouter.registerView('ops', {
      onMount: function () {
        loadOps();
      },
    });
  }
})();
