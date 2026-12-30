/* Ailurus Memory — lightweight local Canvas 2D force-directed graph view.
 * No external dependencies, no CDN, compatible with strict `default-src 'self'` CSP.
 */
(function () {
  "use strict";

  var PALETTE = [
    "#3b82f6",
    "#10b981",
    "#8b5cf6",
    "#ec4899",
    "#14b8a6",
    "#eab308",
  ];

  function hashColor(ns) {
    var h = 0;
    for (var i = 0; i < ns.length; i++) {
      h = ((h << 5) - h + ns.charCodeAt(i)) | 0;
    }
    return PALETTE[Math.abs(h) % PALETTE.length];
  }

  function cssVar(name, fallback) {
    var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }

  function mount(container, options) {
    var opts = options || {};
    var i18n = opts.i18n || {};
    var canvas = container.querySelector("canvas");
    var tip = container.querySelector(".graphtip");
    var empty = container.querySelector(".graphempty");
    if (!canvas) {
      throw new Error("AilurusGraph: container missing <canvas>");
    }
    var ctx = canvas.getContext("2d");

    var nodes = [];
    var links = [];
    var nodeById = {};
    var adj = {};
    var focusId = opts.focusId || null;
    // The largest a label gets in graph units (draw() makes it smaller as you zoom in).
    var LABEL_FONT = "500 13px system-ui, -apple-system, sans-serif";
    var LABEL_HEIGHT = 18;
    var highlightQuery = "";
    var hovered = null;
    var dragged = null;
    var panning = false;
    var dragMoved = false;
    var pointerStart = { x: 0, y: 0 };
    var panStart = { x: 0, y: 0 };
    var tx = 0;
    var ty = 0;
    var scale = 1;
    var width = 600;
    var height = 400;
    var dpr = window.devicePixelRatio || 1;
    var alpha = 0;
    var autoFitPending = false;
    var rafId = null;
    var destroyed = false;
    var loadSeq = 0;

    function resize() {
      var rect = container.getBoundingClientRect();
      width = Math.max(120, Math.floor(rect.width));
      height = Math.max(120, Math.floor(rect.height));
      dpr = window.devicePixelRatio || 1;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = width + "px";
      canvas.style.height = height + "px";
      draw();
    }

    function toWorld(sx, sy) {
      return {
        x: (sx - width / 2 - tx) / scale,
        y: (sy - height / 2 - ty) / scale,
      };
    }

    function nodeRadius(n) {
      var deg = adj[n.id] ? adj[n.id].size : 0;
      var base = 6 + Math.min(8, Math.sqrt(deg) * 2.2);
      if (focusId && n.id === focusId) base += 3;
      return base;
    }

    function findNode(sx, sy) {
      var w = toWorld(sx, sy);
      for (var i = nodes.length - 1; i >= 0; i--) {
        var n = nodes[i];
        var r = nodeRadius(n) + 5 / scale;
        var dx = w.x - n.x;
        var dy = w.y - n.y;
        if (dx * dx + dy * dy <= r * r) return n;
      }
      return null;
    }

    function matchesHighlight(n) {
      if (!highlightQuery) return false;
      var q = highlightQuery;
      if (n.id.toLowerCase().indexOf(q) >= 0) return true;
      if ((n.description || "").toLowerCase().indexOf(q) >= 0) return true;
      var tags = n.tags || [];
      for (var i = 0; i < tags.length; i++) {
        if (tags[i].toLowerCase().indexOf(q) >= 0) return true;
      }
      return false;
    }

    function isDimmed(n) {
      if (hovered) {
        if (n.id === hovered.id) return false;
        return !(adj[hovered.id] && adj[hovered.id].has(n.id));
      }
      if (highlightQuery) {
        return !matchesHighlight(n);
      }
      return false;
    }

    // Half the width of what a node takes up: its circle or its label, whichever is wider.
    function halfWidth(n) {
      return Math.max(nodeRadius(n), n.labelWidth / 2);
    }

    function fitView() {
      placeView();
      draw();
    }

    function placeView() {
      if (!nodes.length) {
        tx = 0;
        ty = 0;
        scale = 1;
        return;
      }
      var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        var hw = halfWidth(n);
        if (n.x - hw < minX) minX = n.x - hw;
        if (n.x + hw > maxX) maxX = n.x + hw;
        if (n.y < minY) minY = n.y;
        if (n.y > maxY) maxY = n.y;
      }
      var pad = 36;
      var spanX = Math.max(80, maxX - minX + pad * 2);
      var spanY = Math.max(80, maxY - minY + pad * 2);
      scale = Math.max(0.25, Math.min(2.2, Math.min(width / spanX, height / spanY)));
      var cx = (minX + maxX) / 2;
      var cy = (minY + maxY) / 2;
      tx = -cx * scale;
      ty = -cy * scale;
    }

    function showEmpty(msg) {
      if (!empty) return;
      if (!msg) {
        empty.hidden = true;
        empty.textContent = "";
      } else {
        empty.textContent = msg;
        empty.hidden = false;
      }
    }

    function hideTip() {
      if (!tip) return;
      tip.hidden = true;
      tip.textContent = "";
    }

    function showTip(n, sx, sy) {
      if (!tip) return;
      tip.textContent = "";
      var title = document.createElement("div");
      title.className = "graphtip-title";
      title.textContent = n.id;
      tip.appendChild(title);
      if (n.description) {
        var desc = document.createElement("div");
        desc.className = "graphtip-desc";
        desc.textContent = n.description;
        tip.appendChild(desc);
      }
      if (n.tags && n.tags.length) {
        var tags = document.createElement("div");
        tags.className = "graphtip-tags";
        tags.textContent = n.tags.join(", ");
        tip.appendChild(tags);
      }
      tip.hidden = false;
      var left = sx + 14;
      var top = sy + 14;
      var tw = tip.offsetWidth || 200;
      var th = tip.offsetHeight || 60;
      if (left + tw > width - 8) left = Math.max(8, sx - tw - 14);
      if (top + th > height - 8) top = Math.max(8, sy - th - 14);
      tip.style.left = left + "px";
      tip.style.top = top + "px";
    }

    function stepPhysics() {
      var nCount = nodes.length;
      if (nCount === 0) {
        alpha = 0;
        return;
      }
      var repulsion = 3600;
      var springLen = 105;
      var springK = 0.045;
      var gravity = 0.018;
      var damping = 0.82;

      for (var i = 0; i < nCount; i++) {
        var a = nodes[i];
        a.fx = -a.x * gravity * alpha;
        a.fy = -a.y * gravity * alpha;
      }

      for (var i2 = 0; i2 < nCount; i2++) {
        var na = nodes[i2];
        for (var j = i2 + 1; j < nCount; j++) {
          var nb = nodes[j];
          var dx = na.x - nb.x;
          var dy = na.y - nb.y;
          var d2 = dx * dx + dy * dy + 0.01;
          var dist = Math.sqrt(d2);
          var force = (repulsion / d2) * alpha;
          var fx = (dx / dist) * force;
          var fy = (dy / dist) * force;
          na.fx += fx;
          na.fy += fy;
          nb.fx -= fx;
          nb.fy -= fy;
        }
      }

      for (var e = 0; e < links.length; e++) {
        var l = links[e];
        var s = l.s;
        var t = l.t;
        var ex = t.x - s.x;
        var ey = t.y - s.y;
        var edist = Math.sqrt(ex * ex + ey * ey) || 0.01;
        var ef = (edist - springLen) * springK * alpha;
        var efx = (ex / edist) * ef;
        var efy = (ey / edist) * ef;
        s.fx += efx;
        s.fy += efy;
        t.fx -= efx;
        t.fy -= efy;
      }

      var maxSpeed = 14;
      for (var k = 0; k < nCount; k++) {
        var node = nodes[k];
        if (node === dragged) {
          node.vx = 0;
          node.vy = 0;
          continue;
        }
        node.vx = (node.vx + node.fx) * damping;
        node.vy = (node.vy + node.fy) * damping;
        var spd = Math.sqrt(node.vx * node.vx + node.vy * node.vy);
        if (spd > maxSpeed) {
          node.vx = (node.vx / spd) * maxSpeed;
          node.vy = (node.vy / spd) * maxSpeed;
        }
        node.x += node.vx;
        node.y += node.vy;
      }

      separateLabels();

      alpha *= 0.985;
      // Keep everything in view until the layout settles or the user takes over.
      if (autoFitPending) {
        placeView();
        if (alpha < 0.004) autoFitPending = false;
      }
    }

    // Push apart nodes whose circles or labels overlap, along the shorter way out.
    function separateLabels() {
      for (var i = 0; i < nodes.length; i++) {
        var a = nodes[i];
        var ra = nodeRadius(a);
        for (var j = i + 1; j < nodes.length; j++) {
          var b = nodes[j];
          var dx = b.x - a.x;
          var ox = halfWidth(a) + halfWidth(b) + 8 - Math.abs(dx);
          if (ox <= 0) continue;
          var rb = nodeRadius(b);
          var dy = b.y - a.y;
          // The label hangs below its circle, so the upper node needs the room.
          var oy = ra + rb + LABEL_HEIGHT + 4 - Math.abs(dy);
          if (oy <= 0) continue;
          var mx = 0;
          var my = 0;
          if (ox < oy) mx = (dx < 0 ? -1 : 1) * ox * 0.25;
          else my = (dy < 0 ? -1 : 1) * oy * 0.25;
          if (a !== dragged) {
            a.x -= mx;
            a.y -= my;
          }
          if (b !== dragged) {
            b.x += mx;
            b.y += my;
          }
        }
      }
    }

    function draw() {
      if (destroyed) return;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      var fg = cssVar("--fg", "#1b1c1e");
      var muted = cssVar("--muted", "#5f6268");
      var border = cssVar("--border", "#dcdde0");
      var accent = cssVar("--accent", "#d96a00");
      var bg = cssVar("--bg", "#f5f5f6");

      ctx.translate(width / 2 + tx, height / 2 + ty);
      ctx.scale(scale, scale);

      // Edges with subtle directional arrowheads
      for (var i = 0; i < links.length; i++) {
        var l = links[i];
        var s = l.s;
        var t = l.t;
        var active = hovered
          ? (s.id === hovered.id || t.id === hovered.id)
          : (highlightQuery ? (matchesHighlight(s) && matchesHighlight(t)) : false);
        var dimmed = hovered ? !active : (highlightQuery ? !active : false);

        ctx.globalAlpha = dimmed ? 0.14 : (active ? 0.95 : 0.65);
        ctx.strokeStyle = active ? accent : (dimmed ? border : muted);
        ctx.lineWidth = (active ? 1.8 : 1.1) / Math.max(0.7, Math.sqrt(scale));

        var dx = t.x - s.x;
        var dy = t.y - s.y;
        var dist = Math.sqrt(dx * dx + dy * dy) || 1;
        var ux = dx / dist;
        var uy = dy / dist;
        var sr = nodeRadius(s);
        var tr = nodeRadius(t);
        var sx = s.x + ux * sr;
        var sy = s.y + uy * sr;
        var ex = t.x - ux * (tr + 2);
        var ey = t.y - uy * (tr + 2);

        ctx.beginPath();
        ctx.moveTo(sx, sy);
        ctx.lineTo(ex, ey);
        ctx.stroke();

        // Arrowhead
        if (dist > sr + tr + 10) {
          var ah = 6;
          ctx.beginPath();
          ctx.moveTo(ex, ey);
          ctx.lineTo(ex - ux * ah - uy * (ah * 0.45), ey - uy * ah + ux * (ah * 0.45));
          ctx.lineTo(ex - ux * ah + uy * (ah * 0.45), ey - uy * ah - ux * (ah * 0.45));
          ctx.closePath();
          ctx.fillStyle = ctx.strokeStyle;
          ctx.fill();
        }
      }

      // Nodes
      var showAllLabels = scale >= 0.7 || nodes.length <= 60;
      ctx.font = "500 " + (11 / Math.max(0.85, Math.min(1.4, scale))) + "px system-ui, -apple-system, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "top";

      for (var k = 0; k < nodes.length; k++) {
        var n = nodes[k];
        var r = nodeRadius(n);
        var dim = isDimmed(n);
        var isFocus = focusId && n.id === focusId;
        var isHover = hovered && n.id === hovered.id;
        var isMatch = highlightQuery && matchesHighlight(n);

        ctx.globalAlpha = dim ? 0.2 : 1;
        ctx.beginPath();
        ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
        ctx.fillStyle = (isFocus || isMatch) ? accent : hashColor(n.namespace || "shared");
        ctx.fill();

        if (isFocus || isHover || isMatch) {
          ctx.lineWidth = 2.4;
          ctx.strokeStyle = isHover ? fg : accent;
          ctx.stroke();
        } else {
          ctx.lineWidth = 1.2;
          ctx.strokeStyle = bg;
          ctx.stroke();
        }

        var showLabel = showAllLabels || isFocus || isHover || isMatch ||
          (hovered && adj[hovered.id] && adj[hovered.id].has(n.id));
        if (showLabel) {
          ctx.fillStyle = dim ? muted : fg;
          ctx.fillText(n.label || n.name, n.x, n.y + r + 3);
        }
      }

      ctx.restore();
    }

    function schedule() {
      if (destroyed || rafId !== null) return;
      rafId = requestAnimationFrame(loop);
    }

    function loop() {
      rafId = null;
      if (destroyed) return;
      if (alpha >= 0.004 || dragged) {
        stepPhysics();
        draw();
        if (alpha >= 0.004 || dragged) {
          schedule();
        }
      } else {
        draw();
      }
    }

    function reheat(val) {
      alpha = Math.max(alpha, val || 0.4);
      schedule();
    }

    function setData(data) {
      var prev = nodeById;
      nodes = [];
      links = [];
      nodeById = {};
      adj = {};
      hovered = null;
      dragged = null;
      hideTip();

      var rawNodes = (data && data.nodes) || [];
      var rawLinks = (data && data.links) || [];
      var golden = Math.PI * (3 - Math.sqrt(5));
      ctx.font = LABEL_FONT;

      for (var i = 0; i < rawNodes.length; i++) {
        var rn = rawNodes[i];
        var old = prev[rn.id];
        var x = 0;
        var y = 0;
        if (old) {
          x = old.x;
          y = old.y;
        } else if (focusId && rn.id === focusId) {
          x = 0;
          y = 0;
        } else {
          var rad = 38 * Math.sqrt(i + 1);
          var ang = i * golden;
          x = Math.cos(ang) * rad;
          y = Math.sin(ang) * rad;
        }
        var node = {
          id: rn.id,
          namespace: rn.namespace,
          name: rn.name,
          label: rn.label || rn.name,
          labelWidth: ctx.measureText(rn.label || rn.name).width,
          description: rn.description || "",
          tags: rn.tags || [],
          x: x,
          y: y,
          vx: 0,
          vy: 0,
          fx: 0,
          fy: 0,
        };
        nodes.push(node);
        nodeById[node.id] = node;
        adj[node.id] = new Set();
      }

      for (var j = 0; j < rawLinks.length; j++) {
        var rl = rawLinks[j];
        var s = nodeById[rl.source];
        var t = nodeById[rl.target];
        if (!s || !t || s === t) continue;
        links.push({ s: s, t: t, type: rl.type || "wiki_link" });
        adj[s.id].add(t.id);
        adj[t.id].add(s.id);
      }

      if (typeof opts.onStats === "function") {
        opts.onStats(nodes.length, links.length);
      }

      if (!nodes.length) {
        showEmpty(i18n.emptyText || "No records match this filter.");
        draw();
        return;
      }
      if (nodes.length === 1 && focusId && nodes[0].id === focusId) {
        showEmpty(i18n.noNeighborsText || "");
      } else {
        showEmpty("");
      }

      autoFitPending = true;
      alpha = 1;
      schedule();
    }

    function load(url) {
      var seq = ++loadSeq;
      return fetch(url)
        .then(function (res) {
          if (!res.ok) throw new Error("HTTP " + res.status);
          return res.json();
        })
        .then(function (data) {
          if (destroyed || seq !== loadSeq) return;
          setData(data);
        })
        .catch(function () {
          if (destroyed || seq !== loadSeq) return;
          showEmpty(i18n.loadFail || "Failed to load graph.");
          draw();
        });
    }

    function getPointer(ev) {
      var rect = canvas.getBoundingClientRect();
      return { x: ev.clientX - rect.left, y: ev.clientY - rect.top };
    }

    function onMouseDown(ev) {
      if (ev.button !== 0) return;
      autoFitPending = false;
      var p = getPointer(ev);
      pointerStart = p;
      dragMoved = false;
      var hit = findNode(p.x, p.y);
      if (hit) {
        dragged = hit;
        container.classList.add("dragging");
        reheat(0.3);
      } else {
        panning = true;
        panStart = { x: tx, y: ty };
        container.classList.add("dragging");
      }
    }

    function onMouseMove(ev) {
      var p = getPointer(ev);
      if (dragged) {
        var dx = p.x - pointerStart.x;
        var dy = p.y - pointerStart.y;
        if (Math.abs(dx) + Math.abs(dy) >= 5) dragMoved = true;
        var w = toWorld(p.x, p.y);
        dragged.x = w.x;
        dragged.y = w.y;
        dragged.vx = 0;
        dragged.vy = 0;
        showTip(dragged, p.x, p.y);
        reheat(0.2);
        return;
      }
      if (panning) {
        var pdx = p.x - pointerStart.x;
        var pdy = p.y - pointerStart.y;
        if (Math.abs(pdx) + Math.abs(pdy) >= 5) dragMoved = true;
        tx = panStart.x + pdx;
        ty = panStart.y + pdy;
        draw();
        return;
      }
      var hit = findNode(p.x, p.y);
      if (hit !== hovered) {
        hovered = hit;
        canvas.style.cursor = hit ? "pointer" : "grab";
        draw();
      }
      if (hit) showTip(hit, p.x, p.y);
      else hideTip();
    }

    function onMouseUp(ev) {
      var p = getPointer(ev);
      if (dragged) {
        var clicked = !dragMoved ? dragged : null;
        dragged = null;
        container.classList.remove("dragging");
        if (clicked && clicked.id !== focusId) {
          window.location.href =
            "/memory?ns=" + encodeURIComponent(clicked.namespace) +
            "&name=" + encodeURIComponent(clicked.name);
        }
        return;
      }
      if (panning) {
        panning = false;
        container.classList.remove("dragging");
        if (!dragMoved && !findNode(p.x, p.y)) {
          hovered = null;
          hideTip();
          draw();
        }
      }
    }

    function onMouseLeave() {
      if (!dragged && !panning) {
        hovered = null;
        hideTip();
        draw();
      }
    }

    function onWheel(ev) {
      ev.preventDefault();
      autoFitPending = false;
      var p = getPointer(ev);
      var before = toWorld(p.x, p.y);
      var factor = ev.deltaY < 0 ? 1.14 : 1 / 1.14;
      scale = Math.max(0.2, Math.min(4.5, scale * factor));
      tx = p.x - width / 2 - before.x * scale;
      ty = p.y - height / 2 - before.y * scale;
      draw();
    }

    function zoomBy(factor) {
      autoFitPending = false;
      scale = Math.max(0.2, Math.min(4.5, scale * factor));
      draw();
    }

    canvas.addEventListener("mousedown", onMouseDown);
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
    canvas.addEventListener("mouseleave", onMouseLeave);
    canvas.addEventListener("wheel", onWheel, { passive: false });

    var ro = null;
    if (typeof ResizeObserver === "function") {
      ro = new ResizeObserver(resize);
      ro.observe(container);
    } else {
      window.addEventListener("resize", resize);
    }

    resize();
    if (opts.url) {
      load(opts.url);
    }

    return {
      load: function (url, newFocusId) {
        if (arguments.length >= 2) focusId = newFocusId || null;
        return load(url);
      },
      setHighlight: function (q) {
        highlightQuery = String(q || "").trim().toLowerCase();
        draw();
      },
      zoomIn: function () { zoomBy(1.25); },
      zoomOut: function () { zoomBy(0.8); },
      fitView: fitView,
      destroy: function () {
        destroyed = true;
        if (rafId !== null) cancelAnimationFrame(rafId);
        canvas.removeEventListener("mousedown", onMouseDown);
        window.removeEventListener("mousemove", onMouseMove);
        window.removeEventListener("mouseup", onMouseUp);
        canvas.removeEventListener("mouseleave", onMouseLeave);
        canvas.removeEventListener("wheel", onWheel);
        if (ro) ro.disconnect();
        else window.removeEventListener("resize", resize);
      },
    };
  }

  window.AilurusGraph = { mount: mount };
})();
