'use strict';

(function () {
  var searchQuery = '';
  var sortBy = 'train_number';
  var includeGhosts = true;
  var mounted = false;

  function openTimetableDrawer(train) {
    var DOM = window.RailmonDOM;
    var storeState = window.RailmonStore ? window.RailmonStore.getState() : null;
    var dbAvail = Boolean(storeState && storeState.capabilities && storeState.capabilities.dbAvailable);
    var trainNum = String(train.train_number || train.train_id || train.id || '');

    var backdrop = document.getElementById('railmon-train-drawer');
    if (!backdrop) {
      backdrop = DOM.el('div', { id: 'railmon-train-drawer', className: 'drawer-backdrop', hidden: true });
      backdrop.addEventListener('click', function (ev) {
        if (ev.target === backdrop) {
          backdrop.hidden = true;
        }
      });
      document.body.appendChild(backdrop);
    }
    DOM.clearNode(backdrop);

    var closeBtn = DOM.el('button', { type: 'button', className: 'dash-btn dash-btn-secondary', text: 'Close' });
    closeBtn.addEventListener('click', function () {
      backdrop.hidden = true;
    });

    var mapBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'View on Map' });
    mapBtn.addEventListener('click', function () {
      backdrop.hidden = true;
      if (window.RailmonRouter) {
        window.RailmonRouter.navigate('map', { train: trainNum });
      }
    });

    var actions = [mapBtn];
    if (dbAvail && trainNum) {
      actions.push(
        DOM.el('a', {
          className: 'dash-btn dash-btn-secondary',
          href: '/api/export?format=geojson&train_number=' + encodeURIComponent(trainNum),
          text: 'Export GeoJSON',
        }),
        DOM.el('a', {
          className: 'dash-btn dash-btn-secondary',
          href: '/api/export?format=csv&query_type=telemetry&train_number=' + encodeURIComponent(trainNum),
          text: 'Export CSV',
        })
      );
    }

    var schedContainer = DOM.el('div', { className: 'dash-empty', text: 'Loading timetable...' });
    var drawer = DOM.el('div', { className: 'train-drawer' }, [
      DOM.el('div', { className: 'drawer-header' }, [
        DOM.el('h3', { text: 'Train ' + trainNum + ' — Inspector & Timetable' }),
        closeBtn,
      ]),
      DOM.el('div', { className: 'drawer-actions' }, actions),
      DOM.el('div', { className: 'dash-card' }, [
        DOM.el('div', {
          text:
            'Route: ' +
            (train.origin || 'N/A') +
            ' -> ' +
            (train.destination || 'N/A') +
            ' | Speed: ' +
            Math.round(Number(train.speed || 0)) +
            ' km/h | Delay: ' +
            Math.round(Number(train.delay || 0)) +
            'm',
        }),
      ]),
      schedContainer,
    ]);
    backdrop.appendChild(drawer);
    backdrop.hidden = false;

    DOM.fetchJsonSafe('/api/schedules/train/' + encodeURIComponent(trainNum)).then(function (res) {
      DOM.clearNode(schedContainer);
      if (!res.ok || !res.data || !res.data.schedule) {
        schedContainer.appendChild(
          DOM.el('div', {
            className: 'dash-empty',
            text: (res.data && res.data.message) || 'Timetable unavailable for this train.',
          })
        );
        return;
      }
      var stops = Array.isArray(res.data.schedule.stops) ? res.data.schedule.stops : [];
      if (!stops.length) {
        schedContainer.appendChild(DOM.el('div', { className: 'dash-empty', text: 'No intermediate stops reported.' }));
        return;
      }
      var tbody = DOM.el('tbody');
      stops.forEach(function (st) {
        tbody.appendChild(
          DOM.el('tr', null, [
            DOM.el('td', { text: String(st.stopSequence || '') }),
            DOM.el('td', { text: String(st.stationNameEnglish || st.stationNameGreek || st.stationId || '') }),
            DOM.el('td', { text: String(st.scheduledArrival || st.scheduledDeparture || '--') }),
            DOM.el('td', { text: String(st.actualArrival || st.actualDeparture || '--') }),
            DOM.el('td', { text: String(st.status || '') }),
          ])
        );
      });
      schedContainer.appendChild(
        DOM.el('div', { className: 'dash-table-wrap' }, [
          DOM.el('table', { className: 'dash-table' }, [
            DOM.el('thead', null, [
              DOM.el('tr', null, [
                DOM.el('th', { text: '#' }),
                DOM.el('th', { text: 'Station' }),
                DOM.el('th', { text: 'Sched' }),
                DOM.el('th', { text: 'Actual' }),
                DOM.el('th', { text: 'Status' }),
              ]),
            ]),
            tbody,
          ]),
        ])
      );
    });
  }

  function renderFleet(snapshot) {
    var root = document.getElementById('view-fleet');
    var DOM = window.RailmonDOM;
    if (!root || !DOM || root.hidden) {
      return;
    }

    var tbody = document.getElementById('fleet-tbody');
    var countEl = document.getElementById('fleet-count-label');
    if (!tbody) {
      return;
    }

    var rows = (snapshot.trains || []).map(function (t) {
      return Object.assign({ _isGhost: false }, t);
    });
    if (includeGhosts && Array.isArray(snapshot.ghosts)) {
      snapshot.ghosts.forEach(function (g) {
        rows.push(Object.assign({ _isGhost: true }, g));
      });
    }

    var q = searchQuery.trim().toLowerCase();
    if (q) {
      rows = rows.filter(function (r) {
        var hay = [r.train_number, r.train_id, r.id, r.origin, r.destination, r.next_station, r.train_type]
          .join(' ')
          .toLowerCase();
        return hay.indexOf(q) >= 0;
      });
    }

    rows.sort(function (a, b) {
      if (sortBy === 'speed') {
        return Number(b.speed || 0) - Number(a.speed || 0);
      }
      if (sortBy === 'delay') {
        return Number(b.delay || 0) - Number(a.delay || 0);
      }
      return String(a.train_number || a.id || '').localeCompare(String(b.train_number || b.id || ''));
    });

    if (countEl) {
      countEl.textContent = rows.length + ' trains shown';
    }
    DOM.clearNode(tbody);
    if (!rows.length) {
      tbody.appendChild(DOM.el('tr', null, [DOM.el('td', { text: 'No trains match filter.' })]));
      return;
    }

    rows.forEach(function (t) {
      var dly = Math.round(Number(t.delay || 0));
      var dlyClass = dly >= 10 ? 'badge-danger' : dly >= 5 ? 'badge-warn' : 'badge-ok';
      var statusBadge = t._isGhost
        ? DOM.el('span', { className: 'badge-pill badge-muted', text: 'GHOST' })
        : DOM.el('span', { className: 'badge-pill badge-info', text: String(t.sensor_state || 'LIVE') });

      var inspectBtn = DOM.el('button', { type: 'button', className: 'dash-btn', text: 'Timetable' });
      inspectBtn.addEventListener('click', function () {
        openTimetableDrawer(t);
      });

      tbody.appendChild(
        DOM.el('tr', null, [
          DOM.el('td', { text: String(t.train_number || t.train_id || t.id || '') }),
          DOM.el('td', { text: String(t.train_type || 'Passenger') }),
          DOM.el('td', { text: (t.origin || '--') + ' -> ' + (t.destination || '--') }),
          DOM.el('td', { text: String(t.next_station || '--') }),
          DOM.el('td', { text: Math.round(Number(t.speed || 0)) + ' km/h' }),
          DOM.el('td', null, [DOM.el('span', { className: 'badge-pill ' + dlyClass, text: (dly > 0 ? '+' : '') + dly + 'm' })]),
          DOM.el('td', null, [statusBadge]),
          DOM.el('td', null, [inspectBtn]),
        ])
      );
    });
  }

  function ensureScaffold() {
    if (mounted) {
      return;
    }
    var root = document.getElementById('view-fleet');
    var DOM = window.RailmonDOM;
    if (!root || !DOM) {
      return;
    }
    mounted = true;
    DOM.clearNode(root);

    var searchInput = DOM.el('input', {
      type: 'text',
      className: 'dash-input',
      placeholder: 'Search train, route, station...',
    });
    searchInput.addEventListener('input', function () {
      searchQuery = searchInput.value;
      if (window.RailmonStore) {
        renderFleet(window.RailmonStore.getState());
      }
    });

    var sortSel = DOM.el('select', { className: 'dash-select' }, [
      DOM.el('option', { value: 'train_number', text: 'Sort: Train ID' }),
      DOM.el('option', { value: 'speed', text: 'Sort: Speed (desc)' }),
      DOM.el('option', { value: 'delay', text: 'Sort: Delay (desc)' }),
    ]);
    sortSel.addEventListener('change', function () {
      sortBy = sortSel.value;
      if (window.RailmonStore) {
        renderFleet(window.RailmonStore.getState());
      }
    });

    var ghostChk = DOM.el('input', { type: 'checkbox', checked: true });
    ghostChk.addEventListener('change', function () {
      includeGhosts = ghostChk.checked;
      if (window.RailmonStore) {
        renderFleet(window.RailmonStore.getState());
      }
    });

    root.appendChild(
      DOM.el('div', { className: 'dash-section' }, [
        DOM.el('div', { className: 'dash-toolbar' }, [
          searchInput,
          sortSel,
          DOM.el('label', { className: 'layer-toggle-label' }, [ghostChk, ' Include Scheduled Ghosts']),
          DOM.el('span', { id: 'fleet-count-label', className: 'badge-pill badge-muted', text: '0 trains shown' }),
        ]),
        DOM.el('div', { className: 'dash-card' }, [
          DOM.el('div', { className: 'dash-table-wrap' }, [
            DOM.el('table', { className: 'dash-table' }, [
              DOM.el('thead', null, [
                DOM.el('tr', null, [
                  DOM.el('th', { text: 'Train' }),
                  DOM.el('th', { text: 'Type' }),
                  DOM.el('th', { text: 'Route' }),
                  DOM.el('th', { text: 'Next Station' }),
                  DOM.el('th', { text: 'Speed' }),
                  DOM.el('th', { text: 'Delay' }),
                  DOM.el('th', { text: 'Status' }),
                  DOM.el('th', { text: 'Actions' }),
                ]),
              ]),
              DOM.el('tbody', { id: 'fleet-tbody' }),
            ]),
          ]),
        ]),
      ])
    );
  }

  if (window.RailmonRouter) {
    window.RailmonRouter.registerView('fleet', {
      onMount: function () {
        ensureScaffold();
        if (window.RailmonStore) {
          renderFleet(window.RailmonStore.getState());
        }
      },
    });
  }
  if (window.RailmonStore) {
    window.RailmonStore.subscribe(renderFleet);
  }
})();
