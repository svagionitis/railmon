'use strict';

(function () {
  var THEMES = ['dark', 'light', 'high-contrast'];
  var THEME_STORAGE_KEY = 'railmon.web.theme';

  function loadSavedTheme() {
    try {
      var saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (saved && THEMES.indexOf(saved) >= 0) {
        return saved;
      }
    } catch (_err) {}
    return 'dark';
  }

  function applyTheme(themeName) {
    var chosen = THEMES.indexOf(themeName) >= 0 ? themeName : 'dark';
    document.documentElement.setAttribute('data-theme', chosen);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, chosen);
    } catch (_err) {}
    var btn = document.getElementById('railmon-theme-toggle');
    if (btn) {
      btn.textContent = 'Theme: ' + chosen;
    }
  }

  function cycleTheme() {
    var cur = document.documentElement.getAttribute('data-theme') || 'dark';
    var nextIdx = (THEMES.indexOf(cur) + 1) % THEMES.length;
    applyTheme(THEMES[nextIdx]);
  }

  function updateClock() {
    var el = document.getElementById('railmon-athens-clock');
    if (el && window.RailmonDOM) {
      el.textContent = window.RailmonDOM.formatAthensClock(new Date());
    }
  }

  function updateNavBadges(snapshot) {
    var safetyBadge = document.getElementById('nav-badge-safety');
    if (safetyBadge) {
      var alertCount = Array.isArray(snapshot.conflicts) ? snapshot.conflicts.length : 0;
      safetyBadge.textContent = String(alertCount);
      safetyBadge.hidden = alertCount === 0;
    }
  }

  function bindNavEvents() {
    var nav = document.getElementById('railmon-nav');
    if (nav) {
      nav.addEventListener('click', function (ev) {
        var btn = ev.target.closest('.railmon-nav-btn[data-route]');
        if (btn && window.RailmonRouter) {
          window.RailmonRouter.navigate(btn.getAttribute('data-route'));
        }
      });
    }

    var themeBtn = document.getElementById('railmon-theme-toggle');
    if (themeBtn) {
      themeBtn.addEventListener('click', cycleTheme);
    }

    document.addEventListener('keydown', function (ev) {
      var tag = ev.target && ev.target.tagName ? ev.target.tagName.toUpperCase() : '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || ev.ctrlKey || ev.metaKey || ev.altKey) {
        return;
      }
      var idx = parseInt(ev.key, 10) - 1;
      if (window.RailmonRouter && idx >= 0 && idx < window.RailmonRouter.VALID_ROUTES.length) {
        window.RailmonRouter.navigate(window.RailmonRouter.VALID_ROUTES[idx]);
      }
    });
  }

  function bootstrap() {
    applyTheme(loadSavedTheme());
    bindNavEvents();
    updateClock();
    setInterval(updateClock, 1000);

    if (window.RailmonStore) {
      window.RailmonStore.subscribe(updateNavBadges);
      window.RailmonStore.start();
    }
    if (window.RailmonRouter) {
      window.RailmonRouter.start();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrap);
  } else {
    bootstrap();
  }
})();
