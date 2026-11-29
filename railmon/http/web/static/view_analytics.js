'use strict';

(function () {
  function buildExportCard(DOM) {
    var fmtSel = DOM.el('select', { className: 'dash-select' }, [
      DOM.el('option', { value: 'csv', text: 'Format: CSV' }),
      DOM.el('option', { value: 'geojson', text: 'Format: GeoJSON' }),
    ]);
    var qtypeSel = DOM.el('select', { className: 'dash-select' }, [
      DOM.el('option', { value: 'telemetry', text: 'Query: Telemetry' }),
      DOM.el('option', { value: 'punctuality', text: 'Query: Punctuality' }),
      DOM.el('option', { value: 'dwell', text: 'Query: Station Dwell' }),
      DOM.el('option', { value: 'trips', text: 'Query: Trips' }),
    ]);
    var trainInput = DOM.el('input', {
      type: 'text',
      className: 'dash-input',
      placeholder: 'Train No (e.g. IC52)',
    });
    var downloadLink = DOM.el('a', {
      className: 'dash-btn',
      href: '/api/export?format=csv&query_type=trips',
      text: 'Download Export',
    });

    function syncHref() {
      var sp = new URLSearchParams();
      sp.set('format', fmtSel.value);
      if (fmtSel.value === 'csv') {
        sp.set('query_type', qtypeSel.value);
      }
      if (trainInput.value.trim()) {
        sp.set('train_number', trainInput.value.trim());
      }
      downloadLink.setAttribute('href', '/api/export?' + sp.toString());
    }

    fmtSel.addEventListener('change', syncHref);
    qtypeSel.addEventListener('change', syncHref);
    trainInput.addEventListener('input', syncHref);
    syncHref();

    return DOM.el('div', { className: 'dash-card' }, [
      DOM.el('h3', { className: 'dash-card-title', text: 'Data Export Builder (RFC 7946 GeoJSON / Formula-Safe CSV)' }),
      DOM.el('div', { className: 'dash-toolbar' }, [fmtSel, qtypeSel, trainInput, downloadLink]),
    ]);
  }

  function loadAnalytics() {
    var root = document.getElementById('view-analytics');
    var DOM = window.RailmonDOM;
    if (!root || !DOM) {
      return;
    }

    var state = window.RailmonStore ? window.RailmonStore.getState() : null;
    if (state && state.health && !state.capabilities.dbAvailable) {
      DOM.clearNode(root);
      root.appendChild(
        DOM.el('div', { className: 'shell-placeholder-card' }, [
          DOM.el('h2', { text: 'Historical SQLite Database Not Attached' }),
          DOM.el('p', {
            text: 'Start railmon serve with --db <file.db>, --record, or --replay <file.db> to enable corridor punctuality, station bottlenecks, segment transit times, and GeoJSON/CSV exports.',
          }),
        ])
      );
      return;
    }

    DOM.clearNode(root);
    root.appendChild(DOM.el('div', { className: 'dash-empty', text: 'Loading historical analytics...' }));

    Promise.all([
      DOM.fetchJsonSafe('/api/analytics/punctuality'),
      DOM.fetchJsonSafe('/api/analytics/bottlenecks?limit=15'),
      DOM.fetchJsonSafe('/api/analytics/segments?limit=25'),
      DOM.fetchJsonSafe('/api/history/trips?limit=25'),
    ]).then(function (results) {
      DOM.clearNode(root);
      if (results[0].status === 503) {
        root.appendChild(
          DOM.el('div', { className: 'shell-placeholder-card' }, [
            DOM.el('h2', { text: 'Historical SQLite Database Not Attached' }),
            DOM.el('p', {
              text: 'Attach a SQLite history database (--db, --record, or --replay) to query historical analytics.',
            }),
          ])
        );
        return;
      }

      var punctItems = (results[0].ok && results[0].data && results[0].data.items) || [];
      var bnReport = (results[1].ok && results[1].data && results[1].data.report) || {};
      var bnNodes = Array.isArray(bnReport.bottlenecks) ? bnReport.bottlenecks : [];
      var segReport = (results[2].ok && results[2].data && results[2].data.report) || {};
      var segItems = Array.isArray(segReport.segments) ? segReport.segments : [];
      var tripItems = (results[3].ok && results[3].data && results[3].data.items) || [];

      var punctTbody = DOM.el('tbody');
      punctItems.forEach(function (p) {
        var otp = Number(p.on_time_pct || 0);
        var color = otp >= 80 ? '#22c55e' : otp >= 60 ? '#f59e0b' : '#ef4444';
        punctTbody.appendChild(
          DOM.el('tr', null, [
            DOM.el('td', { text: String(p.corridor || '--') }),
            DOM.el('td', { text: String(p.total_trips || 0) }),
            DOM.el('td', null, [DOM.svgBar(otp, otp.toFixed(1) + '%', color)]),
            DOM.el('td', { text: Number(p.avg_delay_min || 0).toFixed(1) + 'm' }),
            DOM.el('td', { text: Number(p.max_delay_min || 0).toFixed(1) + 'm' }),
          ])
        );
      });

      var bnTbody = DOM.el('tbody');
      var maxDwell = bnNodes.reduce(function (m, n) {
        return Math.max(m, Number(n.p90_dwell_sec || n.avg_dwell_sec || 1));
      }, 1);
      bnNodes.forEach(function (n) {
        var dwell = Number(n.p90_dwell_sec || n.avg_dwell_sec || 0);
        var pct = Math.min(100, (dwell / maxDwell) * 100);
        bnTbody.appendChild(
          DOM.el('tr', null, [
            DOM.el('td', { text: String(n.station_name || '--') }),
            DOM.el('td', { text: String(n.corridor || '--') }),
            DOM.el('td', { text: String(n.sample_count || 0) }),
            DOM.el('td', null, [DOM.svgBar(pct, Math.round(dwell) + 's', '#f59e0b')]),
          ])
        );
      });

      var segTbody = DOM.el('tbody');
      segItems.forEach(function (s) {
        segTbody.appendChild(
          DOM.el('tr', null, [
            DOM.el('td', { text: String(s.from_station || '') + ' -> ' + String(s.to_station || '') }),
            DOM.el('td', { text: String(s.sample_count || 0) }),
            DOM.el('td', { text: Math.round(Number(s.median_transit_sec || s.avg_transit_sec || 0)) + 's' }),
            DOM.el('td', { text: Number(s.avg_speed_kmh || 0).toFixed(1) + ' km/h' }),
          ])
        );
      });

      var refreshBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'Refresh Analytics' });
      refreshBtn.addEventListener('click', loadAnalytics);

      root.appendChild(
        DOM.el('div', { className: 'dash-section' }, [
          DOM.el('div', { className: 'dash-toolbar' }, [
            DOM.el('strong', { text: 'SQLite Historical Analytics' }),
            DOM.el('span', { className: 'badge-pill badge-info', text: tripItems.length + ' recent trips' }),
            refreshBtn,
          ]),
          buildExportCard(DOM),
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'Corridor Punctuality' }),
            punctItems.length
              ? DOM.el('div', { className: 'dash-table-wrap' }, [
                  DOM.el('table', { className: 'dash-table' }, [
                    DOM.el('thead', null, [
                      DOM.el('tr', null, [
                        DOM.el('th', { text: 'Corridor' }),
                        DOM.el('th', { text: 'Trips' }),
                        DOM.el('th', { text: 'On-Time %' }),
                        DOM.el('th', { text: 'Avg Delay' }),
                        DOM.el('th', { text: 'Max Delay' }),
                      ]),
                    ]),
                    punctTbody,
                  ]),
                ])
              : DOM.el('div', { className: 'dash-empty', text: 'No punctuality records yet.' }),
          ]),
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'Station Bottlenecks (F-9.1)' }),
            bnNodes.length
              ? DOM.el('div', { className: 'dash-table-wrap' }, [
                  DOM.el('table', { className: 'dash-table' }, [
                    DOM.el('thead', null, [
                      DOM.el('tr', null, [
                        DOM.el('th', { text: 'Station' }),
                        DOM.el('th', { text: 'Corridor' }),
                        DOM.el('th', { text: 'Samples' }),
                        DOM.el('th', { text: 'P90 Dwell' }),
                      ]),
                    ]),
                    bnTbody,
                  ]),
                ])
              : DOM.el('div', { className: 'dash-empty', text: 'No bottleneck records yet.' }),
          ]),
          DOM.el('div', { className: 'dash-card' }, [
            DOM.el('h3', { className: 'dash-card-title', text: 'Inter-Station Segment Transit Times (F-9.2)' }),
            segItems.length
              ? DOM.el('div', { className: 'dash-table-wrap' }, [
                  DOM.el('table', { className: 'dash-table' }, [
                    DOM.el('thead', null, [
                      DOM.el('tr', null, [
                        DOM.el('th', { text: 'Segment' }),
                        DOM.el('th', { text: 'Samples' }),
                        DOM.el('th', { text: 'Median Transit' }),
                        DOM.el('th', { text: 'Avg Speed' }),
                      ]),
                    ]),
                    segTbody,
                  ]),
                ])
              : DOM.el('div', { className: 'dash-empty', text: 'No segment transit records yet.' }),
          ]),
        ])
      );
    });
  }

  if (window.RailmonRouter) {
    window.RailmonRouter.registerView('analytics', {
      onMount: function () {
        loadAnalytics();
      },
    });
  }
})();
