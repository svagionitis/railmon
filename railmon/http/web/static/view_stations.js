'use strict';

(function () {
  var stationsList = [];
  var selectedStationId = '';
  var radiusKm = 80;
  var mounted = false;

  function loadBoard() {
    var DOM = window.RailmonDOM;
    var boardBox = document.getElementById('station-board-content');
    if (!DOM || !boardBox || !selectedStationId) {
      return;
    }
    DOM.clearNode(boardBox);
    boardBox.appendChild(DOM.el('div', { className: 'dash-empty', text: 'Loading station board...' }));

    var url =
      '/api/stations/' +
      encodeURIComponent(selectedStationId) +
      '/board?radius_km=' +
      encodeURIComponent(String(radiusKm));

    DOM.fetchJsonSafe(url).then(function (res) {
      DOM.clearNode(boardBox);
      if (!res.ok || !res.data) {
        boardBox.appendChild(
          DOM.el('div', {
            className: 'dash-empty',
            text: (res.data && res.data.message) || 'Failed to load station departure board.',
          })
        );
        return;
      }

      var stn = res.data.station || {};
      var entries = Array.isArray(res.data.entries) ? res.data.entries : [];

      boardBox.appendChild(
        DOM.el('div', { className: 'kpi-grid' }, [
          DOM.el('div', { className: 'kpi-card' }, [
            DOM.el('div', { className: 'kpi-label', text: 'Station' }),
            DOM.el('div', { className: 'kpi-value', text: String(stn.name_en || stn.name_el || stn.id || '') }),
          ]),
          DOM.el('div', { className: 'kpi-card' }, [
            DOM.el('div', { className: 'kpi-label', text: 'Corridor' }),
            DOM.el('div', { className: 'kpi-value', text: String(stn.corridor || '--') }),
          ]),
          DOM.el('div', { className: 'kpi-card' }, [
            DOM.el('div', { className: 'kpi-label', text: 'Approaching / Matched' }),
            DOM.el('div', { className: 'kpi-value', text: String(entries.length) }),
          ]),
        ])
      );

      if (!entries.length) {
        boardBox.appendChild(
          DOM.el('div', { className: 'dash-empty', text: 'No trains within ' + radiusKm + ' km.' })
        );
        return;
      }

      var tbody = DOM.el('tbody');
      entries.forEach(function (e) {
        var dly = Number(e.delay_min || 0);
        var dlyClass = dly >= 10 ? 'badge-danger' : dly >= 5 ? 'badge-warn' : 'badge-ok';
        tbody.appendChild(
          DOM.el('tr', null, [
            DOM.el('td', { text: String(e.train_number || e.train_id) }),
            DOM.el('td', { text: String(e.direction || '--') }),
            DOM.el('td', { text: Number(e.distance_km || 0).toFixed(1) + ' km' }),
            DOM.el('td', { text: String(e.eta_str || '--') }),
            DOM.el('td', { text: Math.round(Number(e.speed_kmh || 0)) + ' km/h' }),
            DOM.el('td', null, [DOM.el('span', { className: 'badge-pill ' + dlyClass, text: (dly > 0 ? '+' : '') + dly + 'm' })]),
            DOM.el('td', { text: e.is_ghost ? 'SCHEDULED' : String(e.sensor_state || 'LIVE') }),
          ])
        );
      });

      boardBox.appendChild(
        DOM.el('div', { className: 'dash-card' }, [
          DOM.el('div', { className: 'dash-table-wrap' }, [
            DOM.el('table', { className: 'dash-table' }, [
              DOM.el('thead', null, [
                DOM.el('tr', null, [
                  DOM.el('th', { text: 'Train' }),
                  DOM.el('th', { text: 'Dir' }),
                  DOM.el('th', { text: 'Distance' }),
                  DOM.el('th', { text: 'ETA' }),
                  DOM.el('th', { text: 'Speed' }),
                  DOM.el('th', { text: 'Delay' }),
                  DOM.el('th', { text: 'State' }),
                ]),
              ]),
              tbody,
            ]),
          ]),
        ])
      );
    });
  }

  function populateStations(selectEl, preferredId) {
    var DOM = window.RailmonDOM;
    DOM.fetchJsonSafe('/api/stations').then(function (res) {
      if (!res.ok || !res.data || !Array.isArray(res.data.features)) {
        return;
      }
      stationsList = res.data.features.map(function (f) {
        var p = f.properties || {};
        return {
          id: String(f.id || p.id || p.name_en || ''),
          label: String(p.name_en || p.name_el || f.id || ''),
          isHub: Boolean(p.is_hub),
        };
      });
      stationsList.sort(function (a, b) {
        if (a.isHub !== b.isHub) {
          return a.isHub ? -1 : 1;
        }
        return a.label.localeCompare(b.label);
      });

      DOM.clearNode(selectEl);
      stationsList.forEach(function (s) {
        selectEl.appendChild(
          DOM.el('option', { value: s.id, text: (s.isHub ? '* ' : '') + s.label })
        );
      });

      selectedStationId = preferredId || (stationsList[0] ? stationsList[0].id : '');
      if (selectedStationId) {
        selectEl.value = selectedStationId;
        loadBoard();
      }
    });
  }

  function ensureScaffold(params) {
    var root = document.getElementById('view-stations');
    var DOM = window.RailmonDOM;
    if (!root || !DOM) {
      return;
    }
    if (mounted) {
      if (params && params.id) {
        selectedStationId = params.id;
      }
      loadBoard();
      return;
    }
    mounted = true;
    DOM.clearNode(root);

    var stnSelect = DOM.el('select', { id: 'station-picker', className: 'dash-select' });
    stnSelect.addEventListener('change', function () {
      selectedStationId = stnSelect.value;
      loadBoard();
    });

    var radSelect = DOM.el('select', { className: 'dash-select' }, [
      DOM.el('option', { value: '25', text: 'Radius: 25 km' }),
      DOM.el('option', { value: '50', text: 'Radius: 50 km' }),
      DOM.el('option', { value: '80', text: 'Radius: 80 km', selected: true }),
      DOM.el('option', { value: '150', text: 'Radius: 150 km' }),
      DOM.el('option', { value: '250', text: 'Radius: 250 km' }),
    ]);
    radSelect.addEventListener('change', function () {
      radiusKm = Number(radSelect.value) || 80;
      loadBoard();
    });

    var refreshBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'Refresh' });
    refreshBtn.addEventListener('click', loadBoard);

    root.appendChild(
      DOM.el('div', { className: 'dash-section' }, [
        DOM.el('div', { className: 'dash-toolbar' }, [stnSelect, radSelect, refreshBtn]),
        DOM.el('div', { id: 'station-board-content' }),
      ])
    );
    populateStations(stnSelect, params && params.id ? params.id : '');
  }

  if (window.RailmonRouter) {
    window.RailmonRouter.registerView('stations', {
      onMount: function (params) {
        ensureScaffold(params);
      },
    });
  }
})();
