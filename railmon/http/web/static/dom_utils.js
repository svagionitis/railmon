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
        } else if (
          key === 'title' ||
          key === 'id' ||
          key === 'type' ||
          key === 'role' ||
          key === 'placeholder' ||
          key === 'value' ||
          key === 'href' ||
          key === 'target' ||
          key === 'rel' ||
          key === 'download' ||
          key === 'for'
        ) {
          node.setAttribute(key, String(val));
        } else if (key === 'checked' || key === 'disabled' || key === 'selected') {
          node[key] = Boolean(val);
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

  function svgBar(pct, label, fillColor) {
    var SVG_NS = 'http://www.w3.org/2000/svg';
    var clamped = Math.max(0, Math.min(100, Number(pct) || 0));
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', '110');
    svg.setAttribute('height', '12');
    svg.setAttribute('viewBox', '0 0 110 12');

    var bg = document.createElementNS(SVG_NS, 'rect');
    bg.setAttribute('x', '0');
    bg.setAttribute('y', '1');
    bg.setAttribute('width', '110');
    bg.setAttribute('height', '10');
    bg.setAttribute('rx', '4');
    bg.setAttribute('fill', 'rgba(148,163,184,0.2)');
    svg.appendChild(bg);

    var fg = document.createElementNS(SVG_NS, 'rect');
    fg.setAttribute('x', '0');
    fg.setAttribute('y', '1');
    fg.setAttribute('width', String(Math.round((clamped / 100) * 110)));
    fg.setAttribute('height', '10');
    fg.setAttribute('rx', '4');
    fg.setAttribute('fill', fillColor || '#38bdf8');
    svg.appendChild(fg);

    return el('span', { className: 'svg-bar-wrap' }, [
      svg,
      el('span', { text: String(label) }),
    ]);
  }

  function fetchJsonSafe(url) {
    return fetch(url, { headers: { Accept: 'application/json' } })
      .then(function (resp) {
        return resp
          .json()
          .then(function (data) {
            return { ok: resp.ok, status: resp.status, data: data };
          })
          .catch(function () {
            return { ok: resp.ok, status: resp.status, data: null };
          });
      })
      .catch(function () {
        return { ok: false, status: 0, data: null };
      });
  }

  window.RailmonDOM = Object.freeze({
    el: el,
    clearNode: clearNode,
    safeExternalUrl: safeExternalUrl,
    formatAthensClock: formatAthensClock,
    svgBar: svgBar,
    fetchJsonSafe: fetchJsonSafe,
  });
})();
