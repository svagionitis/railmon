'use strict';

(function () {
  var VALID_ROUTES = ['map', 'fleet', 'stations', 'safety', 'analytics', 'ops'];
  var registeredViews = {};
  var currentRoute = 'map';
  var currentParams = {};

  function parseHash(rawHash) {
    var cleaned = String(rawHash || '').replace(/^#\/?/, '');
    if (!cleaned) {
      return { route: 'map', params: {} };
    }
    var parts = cleaned.split('?');
    var route = parts[0].trim().toLowerCase();
    if (VALID_ROUTES.indexOf(route) === -1) {
      route = 'map';
    }
    var params = {};
    if (parts[1]) {
      var sp = new URLSearchParams(parts[1]);
      sp.forEach(function (val, key) {
        params[key] = val;
      });
    }
    return { route: route, params: params };
  }

  function applyRoute(route, params) {
    currentRoute = route;
    currentParams = params || {};

    var mainWorkspace = document.querySelector('.main-container, main');
    if (mainWorkspace) {
      mainWorkspace.hidden = route !== 'map';
    }

    var panels = document.querySelectorAll('.view-panel[data-view]');
    panels.forEach(function (panel) {
      var target = panel.getAttribute('data-view');
      panel.hidden = target !== route;
    });

    var navButtons = document.querySelectorAll('.railmon-nav-btn[data-route]');
    navButtons.forEach(function (btn) {
      var active = btn.getAttribute('data-route') === route;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-current', active ? 'page' : 'false');
    });

    if (route === 'map' && window.map && typeof window.map.invalidateSize === 'function') {
      setTimeout(function () {
        window.map.invalidateSize();
      }, 60);
    }

    var hooks = registeredViews[route];
    if (hooks && typeof hooks.onMount === 'function') {
      hooks.onMount(currentParams);
    }
  }

  function navigate(route, params) {
    var target = VALID_ROUTES.indexOf(route) >= 0 ? route : 'map';
    var qs = '';
    if (params && typeof params === 'object') {
      var sp = new URLSearchParams();
      Object.keys(params).forEach(function (k) {
        if (params[k] !== null && params[k] !== undefined && params[k] !== '') {
          sp.set(k, String(params[k]));
        }
      });
      var encoded = sp.toString();
      if (encoded) {
        qs = '?' + encoded;
      }
    }
    var nextHash = '#' + target + qs;
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash;
    } else {
      applyRoute(target, params || {});
    }
  }

  function registerView(route, hooks) {
    if (VALID_ROUTES.indexOf(route) >= 0 && hooks && typeof hooks === 'object') {
      registeredViews[route] = hooks;
    }
  }

  function handleHashChange() {
    var parsed = parseHash(window.location.hash);
    applyRoute(parsed.route, parsed.params);
  }

  function start() {
    window.addEventListener('hashchange', handleHashChange);
    handleHashChange();
  }

  window.RailmonRouter = Object.freeze({
    VALID_ROUTES: VALID_ROUTES,
    start: start,
    navigate: navigate,
    registerView: registerView,
    getRoute: function () {
      return { route: currentRoute, params: currentParams };
    },
  });
})();
