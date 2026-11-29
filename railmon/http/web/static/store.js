'use strict';

(function () {
  var BASE_RETRY_MS = 1000;
  var MAX_RETRY_MS = 30000;

  var state = {
    connectionStatus: 'CONNECTING',
    trains: [],
    ghosts: [],
    conflicts: [],
    health: null,
    capabilities: {
      dbAvailable: false,
      scheduleAvailable: false,
    },
    lastUpdatedAt: 0,
  };

  var listeners = [];
  var eventSource = null;
  var retryDelayMs = BASE_RETRY_MS;
  var retryTimer = null;
  var started = false;

  function emit() {
    var snapshot = getState();
    listeners.forEach(function (fn) {
      try {
        fn(snapshot);
      } catch (_err) {
        /* isolate subscriber errors */
      }
    });
  }

  function getState() {
    return {
      connectionStatus: state.connectionStatus,
      trains: state.trains,
      ghosts: state.ghosts,
      conflicts: state.conflicts,
      health: state.health,
      capabilities: {
        dbAvailable: state.capabilities.dbAvailable,
        scheduleAvailable: state.capabilities.scheduleAvailable,
      },
      lastUpdatedAt: state.lastUpdatedAt,
    };
  }

  function subscribe(fn) {
    if (typeof fn !== 'function') {
      return function () {};
    }
    listeners.push(fn);
    return function () {
      var idx = listeners.indexOf(fn);
      if (idx >= 0) {
        listeners.splice(idx, 1);
      }
    };
  }

  function fetchJson(url) {
    return fetch(url, { headers: { Accept: 'application/json' } }).then(function (resp) {
      if (!resp.ok) {
        return null;
      }
      return resp.json();
    });
  }

  function refreshHealth() {
    return fetchJson('/api/health')
      .then(function (data) {
        if (!data) {
          return;
        }
        state.health = data;
        state.capabilities.dbAvailable = Boolean(data.db_available);
        state.capabilities.scheduleAvailable = Boolean(data.schedule_fetcher_available);
        emit();
      })
      .catch(function () {});
  }

  function hydrateInitial() {
    refreshHealth();
    fetchJson('/api/trains')
      .then(function (data) {
        if (data && Array.isArray(data.trains)) {
          state.trains = data.trains;
          state.ghosts = Array.isArray(data.ghosts) ? data.ghosts : [];
          state.lastUpdatedAt = Date.now();
          emit();
        }
      })
      .catch(function () {});
    fetchJson('/api/conflicts')
      .then(function (data) {
        if (data && Array.isArray(data.conflicts)) {
          state.conflicts = data.conflicts;
          emit();
        }
      })
      .catch(function () {});
  }

  function connectStream() {
    if (typeof EventSource === 'undefined') {
      return;
    }
    if (eventSource) {
      try {
        eventSource.close();
      } catch (_err) {}
    }
    eventSource = new EventSource('/api/stream');
    eventSource.onopen = function () {
      retryDelayMs = BASE_RETRY_MS;
      state.connectionStatus = 'CONNECTED';
      emit();
    };
    eventSource.addEventListener('trainPositions', function (ev) {
      try {
        var parsed = JSON.parse(ev.data);
        if (parsed && Array.isArray(parsed.trains)) {
          state.trains = parsed.trains;
          state.ghosts = Array.isArray(parsed.ghosts) ? parsed.ghosts : state.ghosts;
          state.lastUpdatedAt = Date.now();
          emit();
        }
      } catch (_err) {}
    });
    eventSource.addEventListener('conflicts', function (ev) {
      try {
        var parsed = JSON.parse(ev.data);
        if (parsed && Array.isArray(parsed.conflicts)) {
          state.conflicts = parsed.conflicts;
          emit();
        }
      } catch (_err) {}
    });
    eventSource.onerror = function () {
      state.connectionStatus = 'RECONNECTING';
      emit();
      try {
        eventSource.close();
      } catch (_err) {}
      if (retryTimer) {
        clearTimeout(retryTimer);
      }
      var wait = retryDelayMs;
      retryDelayMs = Math.min(MAX_RETRY_MS, retryDelayMs * 2);
      retryTimer = setTimeout(connectStream, wait);
    };
  }

  function start() {
    if (started) {
      return;
    }
    started = true;
    hydrateInitial();
    connectStream();
  }

  window.RailmonStore = Object.freeze({
    start: start,
    getState: getState,
    subscribe: subscribe,
    refreshHealth: refreshHealth,
  });
})();
