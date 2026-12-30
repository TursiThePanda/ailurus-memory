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
  // By type of record, the most common first; the rest is grey
  var TYPE_PALETTE = ["#3b82f6", "#10b981", "#ec4899", "#eab308", "#8b5cf6", "#14b8a6"];
  var TYPE_REST = "#8b9098";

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

  // ---- Many records: groups in boxes ------------------------------------------------
  // One force layout of a few hundred linked records is a ball of lines. Above FEW records
  // they are sorted into groups first. Each group gets a box with a title, and only the
  // inside of a box is laid out by its links.

  var FEW = 60;          // up to this many records: one free layout with every name
  var GROUP_MAX = 60;    // a larger group is split again
  var GROUP_MIN = 4;     // a smaller one joins the group it is closest to
  var GROUPS_MAX = 22;
  // First words that say what kind of record it is, not what it is about, and filler words
  var PLAIN = ("project reference feedback user note reminder decision problem analysis device " +
    "preference plan idea convention config the and for not with from before after first " +
    "check new old use how why").split(" ");

  function words(name) {
    return name.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(function (w, i, all) {
      return w.length > 2 && !/^\d+$/.test(w) && PLAIN.indexOf(w) < 0 && all.indexOf(w) === i;
    });
  }

  // Louvain: move every node to the neighbouring community that gains most, join each
  // community into one node, repeat. No randomness, so the picture is the same every time.
  // `near` is a list of Maps: neighbour index -> weight.
  function communities(near, gamma) {
    var member = near.map(function (_, i) { return i; });
    for (var level = 0; level < 12; level++) {
      var n = near.length;
      var com = near.map(function (_, i) { return i; });
      var deg = near.map(function (m) {
        var sum = 0;
        m.forEach(function (w) { sum += w; });
        return sum;
      });
      var total = deg.slice();
      var all = deg.reduce(function (a, b) { return a + b; }, 0) || 1;
      var moved = false;
      for (var pass = 0; pass < 20; pass++) {
        var changes = 0;
        for (var i = 0; i < n; i++) {
          var to = new Map();
          near[i].forEach(function (w, j) {
            if (j !== i) to.set(com[j], (to.get(com[j]) || 0) + w);
          });
          var own = com[i];
          total[own] -= deg[i];
          var best = own;
          var bestGain = (to.get(own) || 0) - (gamma * deg[i] * total[own]) / all;
          to.forEach(function (w, c) {
            var gain = w - (gamma * deg[i] * total[c]) / all;
            if (gain > bestGain + 1e-9) {
              best = c;
              bestGain = gain;
            }
          });
          total[best] += deg[i];
          if (best !== own) {
            com[i] = best;
            changes++;
          }
        }
        if (!changes) break;
        moved = true;
      }
      if (!moved) break;
      var index = new Map();
      com.forEach(function (c) { if (!index.has(c)) index.set(c, index.size); });
      var next = [];
      for (var k = 0; k < index.size; k++) next.push(new Map());
      near.forEach(function (m, a) {
        var ca = index.get(com[a]);
        m.forEach(function (w, b) {
          var cb = index.get(com[b]);
          next[ca].set(cb, (next[ca].get(cb) || 0) + w);
        });
      });
      member = member.map(function (c) { return index.get(com[c]); });
      near = next;
    }
    return member;
  }

  // Sort records into groups. What holds them together: links, and also shared words in the
  // names and shared tags, so a record without links still gets to its subject.
  function groupRecords(nodes, links) {
    var n = nodes.length;
    var place = new Map();
    nodes.forEach(function (nd, i) { place.set(nd.id, i); });
    var pairs = new Set();
    var deg = new Array(n).fill(0);
    links.forEach(function (l) {
      var a = place.get(l.s.id);
      var b = place.get(l.t.id);
      var key = Math.min(a, b) + "-" + Math.max(a, b);
      if (a === b || pairs.has(key)) return;
      pairs.add(key);
      deg[a]++;
      deg[b]++;
    });
    var traits = new Map();   // "w:word" or "t:tag" -> records that have it
    nodes.forEach(function (nd, i) {
      words(nd.name).map(function (w) { return "w:" + w; })
        .concat(nd.tags.map(function (t) { return "t:" + t.toLowerCase(); }))
        .forEach(function (key) {
          if (!traits.has(key)) traits.set(key, []);
          traits.get(key).push(i);
        });
    });

    function split(items, gamma) {
      var at = new Map();
      items.forEach(function (i, k) { at.set(i, k); });
      var near = items.map(function () { return new Map(); });
      function join(a, b, w) {
        near[a].set(b, (near[a].get(b) || 0) + w);
        near[b].set(a, (near[b].get(a) || 0) + w);
      }
      pairs.forEach(function (key) {
        var p = key.split("-");
        var a = at.get(+p[0]);
        var b = at.get(+p[1]);
        // a record that everything links to says little about what belongs together
        if (a !== undefined && b !== undefined) {
          join(a, b, 1 / Math.sqrt(1 + Math.max(deg[+p[0]], deg[+p[1]]) / 6));
        }
      });
      traits.forEach(function (who, key) {
        var here = who.filter(function (i) { return at.has(i); });
        if (here.length < 2 || here.length > items.length * 0.6) return;
        var rare = 1 - Math.log(here.length) / Math.log(items.length + 1);
        var w = (key[0] === "w" ? 1.6 : 0.8) * rare;
        near.push(new Map());
        here.forEach(function (i) { join(at.get(i), near.length - 1, w); });
      });
      var com = communities(near, gamma);
      var out = new Map();
      items.forEach(function (i, k) {
        if (!out.has(com[k])) out.set(com[k], []);
        out.get(com[k]).push(i);
      });
      return Array.from(out.values());
    }

    var groups = [];
    (function cut(items, gamma, depth) {
      split(items, gamma).forEach(function (g) {
        if (g.length <= GROUP_MAX) groups.push(g);
        else if (depth < 6) cut(g, gamma * 1.4, depth + 1);
        else for (var i = 0; i < g.length; i += GROUP_MAX) groups.push(g.slice(i, i + GROUP_MAX));
      });
    })(nodes.map(function (_, i) { return i; }).sort(function (a, b) {
      return nodes[a].id < nodes[b].id ? -1 : 1;
    }), 1, 0);

    // Small groups join the closest one that has room; what fits nowhere ends up together.
    // How close `last` is to every other group, in one pass over the links and traits.
    function closeness(last) {
      var owner = new Map();
      groups.forEach(function (g) { g.forEach(function (i) { owner.set(i, g); }); });
      var mine = new Set(last);
      var sum = new Map();
      function add(g, w) { if (g) sum.set(g, (sum.get(g) || 0) + w); }
      pairs.forEach(function (key) {
        var p = key.split("-");
        if (mine.has(+p[0])) add(owner.get(+p[1]), 1);
        if (mine.has(+p[1])) add(owner.get(+p[0]), 1);
      });
      traits.forEach(function (who, key) {
        var x = who.filter(function (i) { return mine.has(i); }).length;
        if (!x) return;
        var w = ((key[0] === "w" ? 1.5 : 1) * x) / who.length;
        who.forEach(function (i) { add(owner.get(i), w); });
      });
      return sum;
    }
    var loose = [];
    for (;;) {
      groups.sort(function (a, b) { return b.length - a.length || a[0] - b[0]; });
      var last = groups[groups.length - 1];
      if (groups.length < 2 ||
          (last.length >= GROUP_MIN && groups.length <= GROUPS_MAX)) break;
      groups.pop();
      var near = closeness(last);
      var best = null;
      var bestScore = 0;
      groups.forEach(function (g) {
        if (g.length + last.length > GROUP_MAX) return;
        var c = (near.get(g) || 0) / Math.sqrt(g.length);
        if (c > bestScore) {
          best = g;
          bestScore = c;
        }
      });
      if (best) Array.prototype.push.apply(best, last);
      else loose = loose.concat(last);
    }

    // The title: the word or tag that most of the group has and few others have, and a second
    // one when the first fits less than half of it. Else the name of the most linked record.
    var used = new Set();
    function trait(items, floor) {
      var found = null;
      traits.forEach(function (who, key) {
        var word = key.slice(2);
        if (used.has(word)) return;
        var have = who.filter(function (i) { return items.indexOf(i) >= 0; });
        if (have.length < 2) return;
        var f = (2 * have.length) / (who.length + items.length) + (key[0] === "w" ? 0.08 : 0);
        if (f > floor) {
          floor = f;
          found = { word: word, have: have };
        }
      });
      if (found) used.add(found.word);
      return found;
    }
    var result = groups.map(function (g) {
      var first = trait(g, 0.3);
      var title = first ? first.word : "";
      if (first && first.have.length < g.length / 2) {
        var second = trait(g.filter(function (i) { return first.have.indexOf(i) < 0; }), 0.2);
        if (second && second.have.length >= g.length / 4) title += ", " + second.word;
      }
      if (!title) {
        title = nodes[g.slice().sort(function (a, b) { return deg[b] - deg[a] || a - b; })[0]].label;
      }
      return { title: title, items: g };
    });
    for (var i = 0; i < loose.length; i += GROUP_MAX) {
      result.push({ title: null, items: loose.slice(i, i + GROUP_MAX) });
    }
    return result.map(function (g) {
      return { title: g.title, nodes: g.items.map(function (i) { return nodes[i]; }) };
    });
  }

  // Squarified treemap: boxes with an area by the number of records, as square as possible.
  function placeBoxes(groups, w, h) {
    var sum = 0;
    groups.forEach(function (g) {
      g.size = g.nodes.length + 5;   // room for the title of a small group
      sum += g.size;
    });
    groups.sort(function (a, b) { return b.size - a.size; });
    var x = -w / 2, y = -h / 2;
    var unit = (w * h) / sum;
    var rest = groups.slice();
    while (rest.length) {
      var across = w >= h;             // fill a column on the left, else a row on top
      var side = across ? h : w;
      var row = [];
      var area = 0;
      var worst = Infinity;
      while (rest.length) {
        var tryArea = area + rest[0].size * unit;
        var thick = tryArea / side;
        var bad = 0;
        row.concat(rest[0]).forEach(function (g) {
          var bw = across ? thick : (g.size * unit) / thick;
          var bh = across ? (g.size * unit) / thick : thick;
          bad = Math.max(bad, bw / 1.5 / bh, bh / (bw / 1.5));  // names are wide: 3 to 2
        });
        if (row.length && bad > worst) break;
        worst = bad;
        area = tryArea;
        row.push(rest.shift());
      }
      var depth = area / side;
      var pos = 0;
      row.forEach(function (g) {
        var len = (g.size * unit) / depth;
        g.x = across ? x : x + pos;
        g.y = across ? y + pos : y;
        g.w = across ? depth : len;
        g.h = across ? len : depth;
        pos += len;
      });
      if (across) { x += depth; w -= depth; } else { y += depth; h -= depth; }
    }
    groups.forEach(function (g) {
      g.x += 4; g.y += 4; g.w -= 8; g.h -= 8;
    });
  }

  // Fruchterman-Reingold inside one box: linked records get close, all stay in the box.
  function placeInside(g, links) {
    var x0 = g.x + 14, x1 = g.x + g.w - 14;
    var y0 = g.y + 34, y1 = g.y + g.h - 14;
    if (x1 < x0) x0 = x1 = g.x + g.w / 2;
    if (y1 < y0) y0 = y1 = g.y + g.h / 2;
    var ns = g.nodes;
    var n = ns.length;
    var cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    var k = Math.sqrt(((x1 - x0) * (y1 - y0)) / n) || 1;
    var inside = new Set(ns);
    var own = links.filter(function (l) { return inside.has(l.s) && inside.has(l.t); });
    // just strong enough to spread the records over the box instead of against its walls
    var wide = Math.max(0.2, Math.min(5, (x1 - x0) / (y1 - y0 || 1)));
    var golden = Math.PI * (3 - Math.sqrt(5));
    ns.forEach(function (nd, i) {
      var r = Math.sqrt((i + 0.5) / n) / 2;
      nd.x = cx + Math.cos(i * golden) * r * (x1 - x0);
      nd.y = cy + Math.sin(i * golden) * r * (y1 - y0);
    });
    function clamp(nd) {
      nd.x = Math.max(x0, Math.min(x1, nd.x));
      nd.y = Math.max(y0, Math.min(y1, nd.y));
    }
    for (var step = 0; step < 260; step++) {
      var heat = k * 0.5 * (1 - step / 260) + 0.2;
      ns.forEach(function (nd) { nd.fx = ((cx - nd.x) * 3) / wide; nd.fy = (cy - nd.y) * 3 * wide; });
      for (var i = 0; i < n; i++) {
        for (var j = i + 1; j < n; j++) {
          var dx = ns[i].x - ns[j].x;
          var dy = ns[i].y - ns[j].y || 0.01;
          var push = (k * k) / (dx * dx + dy * dy + 1);
          // one that comes too close is pushed off harder than a link can pull
          if (dx * dx + dy * dy < k * k * 0.36) push *= 3;
          ns[i].fx += dx * push;
          ns[i].fy += dy * push;
          ns[j].fx -= dx * push;
          ns[j].fy -= dy * push;
        }
      }
      own.forEach(function (l) {
        var dx = l.t.x - l.s.x;
        var dy = l.t.y - l.s.y;
        var pull = Math.sqrt(dx * dx + dy * dy) / k / 2;
        l.s.fx += dx * pull;
        l.s.fy += dy * pull;
        l.t.fx -= dx * pull;
        l.t.fy -= dy * pull;
      });
      ns.forEach(function (nd) {
        var f = Math.sqrt(nd.fx * nd.fx + nd.fy * nd.fy) || 1;
        var go = Math.min(f, heat) / f;
        nd.x += nd.fx * go;
        nd.y += nd.fy * go;
        clamp(nd);
      });
    }
    // Last, no two on top of each other
    var room = Math.min(20, k * 0.7);
    for (var again = 0; again < 60; again++) {
      var close = false;
      for (var a = 0; a < n; a++) {
        for (var b = a + 1; b < n; b++) {
          var ex = ns[b].x - ns[a].x;
          var ey = ns[b].y - ns[a].y;
          var d = Math.sqrt(ex * ex + ey * ey);
          if (d >= room) continue;
          close = true;
          if (d < 0.1) { ex = Math.cos(b * golden); ey = Math.sin(b * golden); d = 1; }
          var by = (room - Math.min(d, room)) / 2 + 0.3;
          ns[a].x -= (ex / d) * by;
          ns[a].y -= (ey / d) * by;
          ns[b].x += (ex / d) * by;
          ns[b].y += (ey / d) * by;
          clamp(ns[a]);
          clamp(ns[b]);
        }
      }
      if (!close) break;
    }
  }

  function arrange(nodes, links, w, h) {
    var groups = groupRecords(nodes, links);
    placeBoxes(groups, w, h);
    groups.forEach(function (g) {
      placeInside(g, links);
      g.nodes.forEach(function (nd) { nd.group = g; });
    });
    return groups;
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
    var legend = opts.legend || null;
    var many = false;         // groups in boxes instead of one free layout
    var groups = [];
    var typeColor = {};
    var hoveredGroup = null;
    var pressed = null;
    var opened = null;        // the group the view is zoomed to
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
    var arrangedW = 0;
    var arrangedH = 0;

    function layOutGroups() {
      arrangedW = width;
      arrangedH = height;
      opened = null;
      groups = arrange(nodes, links, width, height);
    }

    function resize() {
      var rect = container.getBoundingClientRect();
      width = Math.max(120, Math.floor(rect.width));
      height = Math.max(120, Math.floor(rect.height));
      dpr = window.devicePixelRatio || 1;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = width + "px";
      canvas.style.height = height + "px";
      if (many && (width !== arrangedW || height !== arrangedH)) {
        layOutGroups();
        fitView();
        return;
      }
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
      if (many) return (3.5 + Math.min(5, Math.sqrt(deg))) / Math.sqrt(Math.max(1, scale));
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

    function findGroup(sx, sy) {
      var w = toWorld(sx, sy);
      for (var i = 0; i < groups.length; i++) {
        var g = groups[i];
        if (w.x >= g.x && w.x <= g.x + g.w && w.y >= g.y && w.y <= g.y + g.h) return g;
      }
      return null;
    }

    function openGroup(g) {
      opened = g;
      scale = Math.max(0.2, Math.min(4.5, Math.min((width - 24) / g.w, (height - 24) / g.h)));
      tx = -(g.x + g.w / 2) * scale;
      ty = -(g.y + g.h / 2) * scale;
      draw();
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
      if (!nodes.length || many) {   // the boxes are made to fill the canvas
        opened = null;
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

    // Cut a text to a width at the current font
    function clip(text, room) {
      if (ctx.measureText(text).width <= room) return text;
      while (text.length > 1 && ctx.measureText(text + "…").width > room) text = text.slice(0, -1);
      return text + "…";
    }

    function drawGroups(fg, muted, border, accent, bg) {
      var px = 1 / scale;      // one pixel on the screen
      var surface = cssVar("--surface", "#ffffff");
      var near = hovered ? adj[hovered.id] : null;
      var FONT = "px system-ui, -apple-system, sans-serif";
      var taken = [];          // what a name must not cover: titles and other names

      groups.forEach(function (g) {
        var hit = g === hoveredGroup && !hovered && g !== opened;
        ctx.globalAlpha = 1;
        ctx.fillStyle = surface;
        ctx.strokeStyle = hit ? accent : border;
        ctx.lineWidth = (hit ? 1.6 : 1) * px;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(g.x, g.y, g.w, g.h, 7);
        else ctx.rect(g.x, g.y, g.w, g.h);
        ctx.fill();
        ctx.stroke();
      });

      // At rest only links inside a group, faintly. The links of the record under the pointer
      // are drawn wherever they lead.
      links.forEach(function (l) {
        var active = hovered && (l.s === hovered || l.t === hovered);
        if (!active && l.s.group !== l.t.group) return;
        ctx.globalAlpha = active ? 0.95 : (hovered || highlightQuery ? 0.1 : 0.32);
        ctx.strokeStyle = active ? accent : muted;
        ctx.lineWidth = (active ? 1.8 : 1) * px;
        ctx.beginPath();
        ctx.moveTo(l.s.x, l.s.y);
        ctx.lineTo(l.t.x, l.t.y);
        ctx.stroke();
      });

      nodes.forEach(function (n) {
        var mark = n === hovered || n.id === focusId || (highlightQuery && matchesHighlight(n));
        ctx.globalAlpha = isDimmed(n) ? 0.2 : 1;
        ctx.beginPath();
        ctx.arc(n.x, n.y, nodeRadius(n), 0, Math.PI * 2);
        ctx.fillStyle = typeColor[n.type] || TYPE_REST;
        ctx.fill();
        ctx.lineWidth = (mark ? 2.4 : 1) * px;
        ctx.strokeStyle = mark ? accent : surface;
        ctx.stroke();
      });

      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.globalAlpha = 1;
      groups.forEach(function (g) {
        var size = 14 * px;
        ctx.font = "700 " + size + FONT;
        var count = " " + g.nodes.length;
        var room = g.w - 18 * px - ctx.measureText(count).width;
        var title = clip(g.title || i18n.otherText || "Other", room);
        var wide = ctx.measureText(title).width;
        var x = g.x + 9 * px;
        var y = g.y + 7 * px;
        ctx.fillStyle = fg;
        ctx.fillText(title, x, y);
        ctx.fillStyle = muted;
        ctx.font = "500 " + size + FONT;
        ctx.fillText(count, x + wide, y);
        taken.push([x, y, x + wide + ctx.measureText(count).width, y + size * 1.2]);
      });

      // Names: the record under the pointer and its neighbours, then what was looked for,
      // then the most linked. The others only where they cover nothing.
      var size = 11 * px;
      ctx.font = "500 " + size + FONT;
      var order = nodes.map(function (n) {
        var must = n === hovered || n.id === focusId;
        var want = (near && near.has(n.id)) || (highlightQuery && matchesHighlight(n));
        return { n: n, must: must, want: want, rank: (must ? 2e4 : want ? 1e4 : 0) + adj[n.id].size };
      }).sort(function (a, b) { return b.rank - a.rank; });
      var viewX = (-width / 2 - tx) * px, viewY = (-height / 2 - ty) * px;

      order.forEach(function (o) {
        var n = o.n;
        if (!o.must && !o.want && isDimmed(n)) return;
        var text = n.label;
        if (!o.must && !o.want && text.length > 34) text = text.slice(0, 33) + "…";
        var w = ctx.measureText(text).width;
        var h = size * 1.2;
        var r = nodeRadius(n) + 3 * px;
        var g = o.must || o.want
          ? { x: viewX, y: viewY, w: width * px, h: height * px } : n.group;
        var spots = [[n.x - w / 2, n.y + r], [n.x + r, n.y - h / 2],
                     [n.x - r - w, n.y - h / 2], [n.x - w / 2, n.y - r - h]];
        var spot = null;
        for (var i = 0; i < spots.length && !spot; i++) {
          var x = spots[i][0], y = spots[i][1];
          if (x < g.x + 3 * px || x + w > g.x + g.w - 3 * px ||
              y < g.y + 3 * px || y + h > g.y + g.h - 2 * px) continue;
          var covers = taken.some(function (t) {
            return x < t[2] + 3 * px && x + w > t[0] - 3 * px && y < t[3] && y + h > t[1];
          }) || (!o.want && !o.must && n.group.nodes.some(function (m) {
            var mr = nodeRadius(m);
            return m !== n && m.x + mr > x && m.x - mr < x + w && m.y + mr > y && m.y - mr < y + h;
          }));
          if (!covers) spot = spots[i];
        }
        if (!spot && o.must) spot = spots[0];
        if (!spot) return;
        taken.push([spot[0], spot[1], spot[0] + w, spot[1] + h]);
        ctx.globalAlpha = 1;
        ctx.lineJoin = "round";
        ctx.lineWidth = 3.5 * px;
        ctx.strokeStyle = surface;
        ctx.strokeText(text, spot[0], spot[1]);
        ctx.fillStyle = o.must || o.want ? fg : muted;
        ctx.fillText(text, spot[0], spot[1]);
      });
    }

    function colorTypes() {
      var count = {};
      nodes.forEach(function (n) { count[n.type] = (count[n.type] || 0) + 1; });
      var types = Object.keys(count).filter(Boolean).sort(function (a, b) {
        return count[b] - count[a] || (a < b ? -1 : 1);
      }).slice(0, TYPE_PALETTE.length);
      typeColor = {};
      types.forEach(function (t, i) { typeColor[t] = TYPE_PALETTE[i]; });
      if (!legend) return;
      legend.textContent = "";
      legend.hidden = !many;
      if (many) types.forEach(function (t) {
        var item = document.createElement("span");
        var dot = document.createElement("i");
        dot.style.background = typeColor[t];
        item.appendChild(dot);
        item.appendChild(document.createTextNode(t));
        legend.appendChild(item);
      });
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
      if (many) {
        drawGroups(fg, muted, border, accent, bg);
        ctx.restore();
        return;
      }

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
      groups = [];
      many = false;
      hoveredGroup = null;
      pressed = null;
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
          type: rn.type || "",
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
        opts.onStats(nodes.length, links.length, nodes.length > FEW);
      }

      many = nodes.length > FEW;
      colorTypes();
      if (many) {
        showEmpty("");
        autoFitPending = false;
        alpha = 0;
        layOutGroups();
        fitView();
        return;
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
      if (many) {
        pressed = hit;
        panning = true;
        panStart = { x: tx, y: ty };
        return;
      }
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
        if (many && !dragMoved) return;
        if (many) container.classList.add("dragging");
        tx = panStart.x + pdx;
        ty = panStart.y + pdy;
        draw();
        return;
      }
      var hit = findNode(p.x, p.y);
      var over = ev.target === canvas ? findGroup(p.x, p.y) : null;
      if (hit !== hovered || over !== hoveredGroup) {
        hovered = hit;
        hoveredGroup = over;
        canvas.style.cursor = hit || (over && over !== opened) ? "pointer" : "grab";
        draw();
      }
      if (hit) showTip(hit, p.x, p.y);
      else hideTip();
    }

    function openRecord(n) {
      window.location.href =
        "/memory?ns=" + encodeURIComponent(n.namespace) +
        "&name=" + encodeURIComponent(n.name);
    }

    function onKeyDown(ev) {
      if (ev.key === "Escape" && many && scale !== 1) fitView();
    }

    function onMouseUp(ev) {
      var p = getPointer(ev);
      if (dragged) {
        var clicked = !dragMoved ? dragged : null;
        dragged = null;
        container.classList.remove("dragging");
        if (clicked && clicked.id !== focusId) openRecord(clicked);
        return;
      }
      if (panning && many) {
        panning = false;
        container.classList.remove("dragging");
        if (dragMoved) return;
        var g = findGroup(p.x, p.y);
        if (pressed) openRecord(pressed);
        else if (g && g !== opened) openGroup(g);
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
        hoveredGroup = null;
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
    window.addEventListener("keydown", onKeyDown);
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
        window.removeEventListener("keydown", onKeyDown);
        canvas.removeEventListener("mouseleave", onMouseLeave);
        canvas.removeEventListener("wheel", onWheel);
        if (ro) ro.disconnect();
        else window.removeEventListener("resize", resize);
      },
    };
  }

  window.AilurusGraph = { mount: mount, arrange: arrange };
})();
