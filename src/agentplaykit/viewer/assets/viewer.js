// SPDX-License-Identifier: MIT
// AgentPlay viewer (SPEC-012). Builds the page from the embedded run log, or from a live stream.
// Log content is untrusted: every value is inserted with textContent, never as HTML (VWR-006).
(function () {
  "use strict";

  // ---------- small DOM helpers ----------
  var byId = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function show(node, visible) { node.hidden = !visible; }
  function data(id) {
    var node = byId(id);
    if (!node) return null;
    try { return JSON.parse(node.textContent); } catch (e) { return null; }
  }
  function json(value) {
    try { return JSON.stringify(value, null, 2); } catch (e) { return String(value); }
  }
  function brief(value) {
    if (typeof value === "string") return value;
    try { return JSON.stringify(value); } catch (e) { return String(value); }
  }
  function money(x) { return typeof x === "number" ? "$" + x.toFixed(4) : "unknown"; }
  function recipients(to) {
    if (to === "*") return "everyone";
    if (Array.isArray(to)) return to.join(", ");
    return brief(to);
  }

  // ---------- turning a log into turns ----------
  // Every turn_start begins a turn; events up to the next turn_start belong to it.
  function Model() {
    this.events = [];
    this.start = null;
    this.end = null;
    this.frames = [];
    this.before = [];
    this.cost = [];          // running total cost after each frame
    this.reported = {};      // agent -> {model, provider} as reported in usage events
    this.messageCount = 0;
  }
  Model.prototype.add = function (e) {
    if (!e || typeof e !== "object") return;
    this.events.push(e);
    var cur = this.frames.length ? this.frames[this.frames.length - 1] : null;
    switch (e.type) {
      case "run_start": this.start = e; return;
      case "turn_start":
        cur = { step: e.step, toAct: e.to_act || [], obs: [], actions: [], results: [], usage: [],
                messages: [], dropped: [], other: [] };
        this.frames.push(cur);
        this.cost.push(this.cost.length ? this.cost[this.cost.length - 1] : 0);
        return;
      case "run_end": this.end = e; (cur ? cur.other : this.before).push(e); return;
    }
    if (!cur) { this.before.push(e); return; }
    switch (e.type) {
      case "observation": cur.obs.push(e); break;
      case "action": cur.actions.push(e); break;
      case "step_result": cur.results.push(e); break;
      case "message": cur.messages.push(e); this.messageCount += 1; break;
      case "message_dropped": cur.dropped.push(e); break;
      case "usage":
        cur.usage.push(e);
        if (typeof e.total_cost_usd === "number") this.cost[this.cost.length - 1] = e.total_cost_usd;
        if (e.model || e.provider) this.reported[e.agent] = { model: e.model, provider: e.provider };
        break;
      default: cur.other.push(e);
    }
  };
  // Agents of the last turn that have not answered yet ("waiting for x").
  Model.prototype.waitingFor = function () {
    if (this.end || !this.frames.length) return [];
    var f = this.frames[this.frames.length - 1];
    var done = {};
    f.actions.concat(f.other).forEach(function (e) { if (e.agent) done[e.agent] = true; });
    return f.toAct.filter(function (a) { return !done[a]; });
  };

  // ---------- page state ----------
  var mode = data("agentplay-mode") || { live: false };
  var evals = data("agentplay-evals") || [];
  var model = new Model();
  var current = 0;
  var timer = null;
  var following = true;
  var liveDone = false;

  // ---------- header ----------
  function renderHeader() {
    var s = model.start || {};
    var world = s.world || {};
    byId("world").textContent = (world.name || "unknown world") + (world.version ? " v" + world.version : "");
    var e = model.end;
    var result;
    if (e) {
      var o = e.outcome;
      var verdict = !o ? "no result" : (o.winners && o.winners.length ? o.winners.join(", ") + (o.winners.length === 1 ? " wins" : " win") : "draw");
      result = e.reason + ": " + verdict;
      if (o && o.scores) result += " (scores " + Object.keys(o.scores).map(function (k) { return k + " " + o.scores[k]; }).join(", ") + ")";
    } else {
      result = mode.live && !liveDone ? "running…" : "no result yet";
    }
    byId("result").textContent = result;
    var cost = e && typeof e.total_cost_usd === "number" ? e.total_cost_usd : (model.cost.length ? model.cost[model.cost.length - 1] : 0);
    var meta = ["seed " + (s.seed === undefined ? "?" : s.seed), (e ? e.steps : model.frames.length) + " steps", "cost " + money(cost)];
    if (e && typeof e.duration_s === "number") meta.push(e.duration_s.toFixed(1) + " s");
    byId("meta").textContent = meta.join(" · ");

    var tbody = byId("agents");
    clear(tbody);
    (s.agents || []).forEach(function (a) {
      var rep = model.reported[a.id] || {};
      var tr = el("tr");
      tr.appendChild(el("td", "who", a.id));
      tr.appendChild(el("td", null, a.kind || ""));
      tr.appendChild(el("td", null, rep.model || a.model || "—"));
      tr.appendChild(el("td", null, rep.provider || "—"));
      tbody.appendChild(tr);
    });
    byId("limits").textContent = json(s.limits || {});

    var box = byId("evals");
    clear(box);
    if (evals.length) {
      box.appendChild(el("h2", null, "Evaluations"));
      var ul = el("ul", "list");
      evals.forEach(function (r) {
        var state = r.passed === true ? "passed" : r.passed === false ? "failed" : "no verdict";
        var li = el("li");
        li.appendChild(el("span", "who", r.name + ": "));
        li.appendChild(el("span", r.passed === true ? "ok" : r.passed === false ? "bad" : "muted", state));
        if (typeof r.score === "number") li.appendChild(el("span", "muted", " (score " + r.score + ")"));
        if (r.error) li.appendChild(el("span", "reason", "error: " + r.error));
        if (r.details && r.details.reason) li.appendChild(el("span", "reason", r.details.reason));
        ul.appendChild(li);
      });
      box.appendChild(ul);
    }
    var banner = byId("banner");
    if (!e && !mode.live) {
      banner.textContent = "This run is incomplete: the log has no run_end event (the run was interrupted, or is still being written).";
      show(banner, true);
    }
  }

  // ---------- one turn ----------
  function cellText(value) {
    if (value === null || value === undefined) return "";
    return brief(value);
  }
  function renderBoard(frame) {
    var board = byId("board");
    clear(board);
    var view = (model.start && model.start.world && model.start.world.view) || null;
    var obs = frame.obs.length ? frame.obs[0].data : null;
    if (!view || view.type !== "grid" || !obs || !Array.isArray(obs[view.key])) { show(board, false); return false; }
    var cells = obs[view.key];
    var rows = view.rows | 0, cols = view.cols | 0;
    if (rows <= 0 || cols <= 0 || cells.length !== rows * cols) { show(board, false); return false; }
    board.style.gridTemplateColumns = "repeat(" + cols + ", minmax(0, 1fr))";
    var marks = {};
    frame.actions.forEach(function (a) {
      if (typeof a.action === "number" && a.action % 1 === 0 && a.action >= 0 && a.action < cells.length) marks[a.action] = a.agent;
    });
    cells.forEach(function (value, i) {
      var cell = el("div", "cell" + (i in marks ? " highlight" : ""), cellText(value) || (i in marks ? marks[i] : ""));
      cell.title = "cell " + i;
      board.appendChild(cell);
    });
    show(board, true);
    return true;
  }
  function resultFor(frame, agent) {
    for (var i = 0; i < frame.results.length; i++) if (frame.results[i].agent === agent) return frame.results[i];
    return null;
  }
  function usageFor(frame, agent) {
    for (var i = 0; i < frame.usage.length; i++) if (frame.usage[i].agent === agent) return frame.usage[i];
    return null;
  }
  function describeEvent(e) {
    switch (e.type) {
      case "provider_error": return ["bad", (e.agent || "") + ": provider error (attempt " + e.attempt + (e.retryable ? ", retried" : "") + "): " + e.message];
      case "agent_error": return ["bad", (e.agent || "") + ": agent error: " + e.message];
      case "warning": return ["warn", "warning" + (e.agent ? " (" + e.agent + ")" : "") + ": " + e.message];
      case "forfeit": return ["bad", e.agent + " forfeits: " + e.reason];
      case "limit_hit": return ["warn", "limit reached: " + e.limit + " = " + e.value];
      case "run_end": return ["muted", "run ended: " + e.reason];
      default: return ["muted", e.type + ": " + brief(e)];
    }
  }
  function renderFrame() {
    var n = model.frames.length;
    var slider = byId("slider");
    slider.max = String(Math.max(n - 1, 0));
    slider.value = String(current);
    byId("step-label").textContent = n ? "Turn " + (current + 1) + " of " + n : "Turn 0 of 0";
    var frame = model.frames[current];
    var actions = byId("actions"), events = byId("events");
    clear(actions); clear(events);
    if (!frame) {
      byId("turn-title").textContent = mode.live ? "Waiting for the first turn…" : "No turns in this log";
      show(byId("board"), false);
      byId("observation").textContent = "";
      model.before.forEach(function (e) { var d = describeEvent(e); events.appendChild(el("li", d[0], d[1])); });
      renderChat();
      return;
    }
    byId("turn-title").textContent = "Turn " + (current + 1) + (frame.toAct.length > 1 ? ": " + frame.toAct.join(" and ") + " choose at the same time" : ": " + frame.toAct.join(", "));
    var hasBoard = renderBoard(frame);
    byId("observation-box").open = !hasBoard;  // without a board, what they saw is the main view
    frame.actions.forEach(function (a) {
      var li = el("li");
      li.appendChild(el("span", "who", a.agent));
      li.appendChild(el("span", null, " plays "));
      li.appendChild(el("span", "code", brief(a.action)));
      var r = resultFor(frame, a.agent);
      if (r) li.appendChild(el("span", r.ok ? "ok" : "bad", r.ok ? "  ✓ legal" : "  ✗ rejected: " + r.error));
      if (a.reasoning) li.appendChild(el("span", "reason", "“" + a.reasoning + "”"));
      var u = usageFor(frame, a.agent);
      if (u && (u.input_tokens || u.output_tokens || u.cost_usd)) {
        li.appendChild(el("span", "reason", u.input_tokens + " in / " + u.output_tokens + " out tokens, " + money(u.cost_usd) + (u.model ? " · " + u.model : "")));
      }
      actions.appendChild(li);
    });
    frame.other.forEach(function (e) { var d = describeEvent(e); events.appendChild(el("li", d[0], d[1])); });
    var obs = frame.obs;
    byId("observation-title").textContent = obs.length > 1 ? "What they saw" : obs.length ? "What " + obs[0].agent + " saw" : "What they saw";
    byId("observation").textContent = obs.map(function (o) { return (obs.length > 1 ? o.agent + ":\n" : "") + json(o.data); }).join("\n\n");
    renderChat();
  }
  function renderChat() {
    var chat = byId("chat");
    clear(chat);
    var count = 0;
    for (var i = 0; i <= current && i < model.frames.length; i++) {
      var f = model.frames[i];
      f.messages.forEach(function (m) {
        var li = el("li");
        li.appendChild(el("span", "who", m.from));
        li.appendChild(el("span", "to", " → " + recipients(m.to) + " (turn " + (i + 1) + "): "));
        li.appendChild(el("span", null, m.text));
        chat.appendChild(li); count += 1;
      });
      f.dropped.forEach(function (m) {
        var li = el("li", "dropped");
        li.appendChild(el("span", "who", m.from));
        li.appendChild(el("span", "to", " → " + recipients(m.to) + " (turn " + (i + 1) + ") dropped: " + m.reason));
        if (m.text) li.appendChild(el("span", "reason", m.text));
        chat.appendChild(li); count += 1;
      });
    }
    show(byId("chat-empty"), count === 0);
  }

  // ---------- navigation ----------
  function go(index, byUser) {
    var n = model.frames.length;
    current = Math.max(0, Math.min(index, n - 1));
    if (mode.live && byUser) {
      following = current >= n - 1;
      renderLive();
    }
    renderFrame();
  }
  function stop() {
    if (timer) { clearInterval(timer); timer = null; }
    byId("play").textContent = "Play";
  }
  function play() {
    if (timer) { stop(); return; }
    if (current >= model.frames.length - 1) go(0, true); else go(current + 1, true);
    byId("play").textContent = "Pause";
    timer = setInterval(function () {
      if (current >= model.frames.length - 1) { stop(); return; }
      go(current + 1, true);
    }, Number(byId("speed").value) || 1000);
  }
  function wire() {
    byId("first").addEventListener("click", function () { stop(); go(0, true); });
    byId("prev").addEventListener("click", function () { stop(); go(current - 1, true); });
    byId("next").addEventListener("click", function () { stop(); go(current + 1, true); });
    byId("last").addEventListener("click", function () { stop(); go(model.frames.length - 1, true); });
    byId("play").addEventListener("click", play);
    byId("speed").addEventListener("change", function () { if (timer) { stop(); play(); } });
    byId("slider").addEventListener("input", function () { stop(); go(Number(byId("slider").value), true); });
    byId("follow").addEventListener("click", function () { following = true; go(model.frames.length - 1, false); renderLive(); });
    document.addEventListener("keydown", function (e) {
      var tag = e.target && e.target.tagName;
      if (tag === "SELECT" || tag === "INPUT" || tag === "TEXTAREA" || e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === " " && tag === "BUTTON") return;
      var handled = true;
      if (e.key === "ArrowRight") { stop(); go(current + 1, true); }
      else if (e.key === "ArrowLeft") { stop(); go(current - 1, true); }
      else if (e.key === "Home") { stop(); go(0, true); }
      else if (e.key === "End") { stop(); go(model.frames.length - 1, true); }
      else if (e.key === " ") { play(); }
      else handled = false;
      if (handled) e.preventDefault();
    });
  }

  // ---------- live mode (VWR-019..023) ----------
  var runInfo = null;
  function renderLive() {
    var status = byId("live-status");
    if (!mode.live || liveDone) { show(status, false); show(byId("follow"), false); return; }
    var prefix = runInfo && runInfo.count > 1 ? "Run " + (runInfo.index + 1) + " of " + runInfo.count + " · " : "";
    var waiting = model.waitingFor();
    var text = following ? "Live" : "Paused (the run continues)";
    if (waiting.length) text += " · waiting for " + waiting.join(", ") + "…";
    else if (!model.start) text += " · waiting for the run to start…";
    status.textContent = prefix + text;
    show(status, true);
    show(byId("follow"), !following);
  }
  function resetRun(info) {
    runInfo = info;
    model = new Model();
    current = 0;
    following = true;
    show(byId("run"), true);
    show(byId("summary"), false);
    show(byId("banner"), false);
  }
  function startLive() {
    if (typeof EventSource === "undefined") {
      byId("banner").textContent = "This browser cannot follow a live run (no EventSource).";
      show(byId("banner"), true);
      return;
    }
    var source = new EventSource("events");
    source.addEventListener("run", function (msg) { resetRun(JSON.parse(msg.data)); renderHeader(); renderFrame(); renderLive(); });
    source.onmessage = function (msg) {
      var e;
      try { e = JSON.parse(msg.data); } catch (err) { return; }
      var before = model.frames.length;
      model.add(e);
      if (following) current = Math.max(model.frames.length - 1, 0);
      if (e.type === "run_start" || e.type === "run_end" || e.type === "usage" || before !== model.frames.length) renderHeader();
      renderFrame();
      renderLive();
    };
    source.addEventListener("summary", function (msg) { renderSummary(JSON.parse(msg.data), true); });
    source.addEventListener("end", function () { liveDone = true; source.close(); renderHeader(); renderLive(); });
    source.onerror = function () {
      if (liveDone) return;
      source.close();
      liveDone = true;
      var banner = byId("banner");
      banner.textContent = "Lost the connection to the live run. Everything that arrived is still shown.";
      show(banner, true);
      renderLive();
    };
  }

  // ---------- summary page (VWR-014) ----------
  function stat(dl, label, value) {
    dl.appendChild(el("dt", null, label));
    dl.appendChild(el("dd", null, value));
  }
  function spread(s, unit) {
    if (!s) return "—";
    var f = function (x) { return unit === "$" ? money(x) : String(x); };
    return "mean " + f(s.mean) + ", stdev " + f(s.stdev) + ", min " + f(s.min) + ", max " + f(s.max);
  }
  function counts(obj) {
    var keys = Object.keys(obj || {});
    return keys.length ? keys.map(function (k) { return k + " " + obj[k]; }).join(", ") : "—";
  }
  function renderSummary(s, live) {
    show(byId("run"), false);
    show(byId("summary"), true);
    var seeds = s.seeds || [];
    byId("summary-title").textContent = (s.scenario || "summary") + ": " + (s.runs || 0) + " runs" + (seeds.length ? ", seeds " + seeds[0] + " to " + seeds[seeds.length - 1] : "");
    var dl = byId("summary-stats");
    clear(dl);
    stat(dl, "Results", counts(s.reasons));
    stat(dl, "Winners", counts(s.outcomes));
    Object.keys(s.errors || {}).forEach(function (msg) { stat(dl, "Errors", s.errors[msg] + "× " + msg); });
    stat(dl, "Steps", spread(s.steps));
    stat(dl, "Cost", spread(s.cost_usd, "$") + (s.cost_usd ? ", total " + money(s.cost_usd.total) : ""));
    Object.keys(s.evals || {}).forEach(function (name) {
      var e = s.evals[name];
      var line = e.pass_rate === null || e.pass_rate === undefined ? "no verdicts" : "pass rate " + Math.round(e.pass_rate * 100) + "% (" + e.passed + "/" + e.judged + ")";
      if (e.score) line += ", mean score " + e.score.mean;
      if (e.errors) line += ", " + e.errors + " errors";
      stat(dl, name, line);
    });
    var tbody = byId("summary-runs");
    clear(tbody);
    (s.rows || []).forEach(function (row) {
      var tr = el("tr");
      tr.appendChild(el("td", null, row.seed));
      tr.appendChild(el("td", row.error ? "bad" : null, row.reason + (row.error ? ": " + row.error : "")));
      tr.appendChild(el("td", null, row.winners === null || row.winners === undefined ? "—" : row.winners.length ? row.winners.join(", ") : "draw"));
      tr.appendChild(el("td", null, row.steps));
      tr.appendChild(el("td", null, money(row.cost_usd)));
      tr.appendChild(el("td", null, Object.keys(row.evals || {}).map(function (k) { var r = row.evals[k]; return k + ": " + (r.passed === true ? "passed" : r.passed === false ? "failed" : "—"); }).join(", ") || "—"));
      var td = el("td");
      if (!live && typeof row.page === "string" && /^[A-Za-z0-9_.-]+\.html$/.test(row.page)) {
        var a = el("a", null, "replay");
        a.setAttribute("href", row.page);
        td.appendChild(a);
      } else {
        td.textContent = "—";
      }
      tr.appendChild(td);
      tbody.appendChild(tr);
    });
  }

  // ---------- start ----------
  var summary = data("agentplay-summary");
  if (summary) { renderSummary(summary, false); return; }
  wire();
  show(byId("run"), true);
  (data("agentplay-log") || []).forEach(function (e) { model.add(e); });
  renderHeader();
  renderFrame();
  if (mode.live) { renderLive(); startLive(); }
})();
