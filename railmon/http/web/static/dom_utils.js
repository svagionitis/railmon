'use strict';

(function () {
  /**
   * XSS-safe DOM builder: all text is written strictly via textContent.
   * Never uses innerHTML, outerHTML, document.write, or eval.
   */
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs && typeof attrs === 'object') {
      Object.keys(attrs).forEach(function (key) {
        var val = attrs[key];
        if (val === null || val === undefined || val === false) {
          return;
        }
        if (key === 'className') {
          node.className = String(val);
        } else if (key === 'text') {
          node.textContent = String(val);
        } else if (key.indexOf('data-') === 0 || key.indexOf('aria-') === 0) {
          node.setAttribute(key, String(val));
        } else if (key === 'hidden') {
          node.hidden = Boolean(val);
        } else if (key === 'title' || key === 'id' || key === 'type' || key === 'role') {
          node.setAttribute(key, String(val));
        }
      });
    }
    if (Array.isArray(children)) {
      children.forEach(function (child) {
        if (child === null || child === undefined) {
          return;
        }
        if (typeof child === 'string' || typeof child === 'number') {
          node.appendChild(document.createTextNode(String(child)));
        } else if (child instanceof Node) {
          node.appendChild(child);
        }
      });
    }
    return node;
  }

  function clearNode(node) {
    if (!node) {
      return;
    }
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function safeExternalUrl(rawUrl) {
    if (typeof rawUrl !== 'string' || !rawUrl.trim()) {
      return null;
    }
    try {
      var parsed = new URL(rawUrl.trim());
      if (parsed.protocol === 'https:') {
        return parsed.toString();
      }
      return null;
    } catch (_err) {
      return null;
    }
  }

  function formatAthensClock(dateObj) {
    var d = dateObj instanceof Date ? dateObj : new Date();
    try {
      return new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Europe/Athens',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        timeZoneName: 'short',
        hour12: false,
      }).format(d);
    } catch (_err) {
      return d.toISOString().slice(11, 19) + ' UTC';
    }
  }

  window.RailmonDOM = Object.freeze({
    el: el,
    clearNode: clearNode,
    safeExternalUrl: safeExternalUrl,
    formatAthensClock: formatAthensClock,
  });
})();
