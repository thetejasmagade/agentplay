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
    this.seqFrame = {};      // event seq -> frame index (VWR-027)
  }
  Model.prototype.add = function (e) {
    if (!e || typeof e !== "object") return;
    this.events.push(e);
    var cur = this.frames.length ? this.frames[this.frames.length - 1] : null;
    if (typeof e.seq === "number") this.seqFrame[e.seq] = e.type === "turn_start" ? this.frames.length : Math.max(this.frames.length - 1, 0);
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
    renderWhy(e);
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
        var summary = r.passed === null && r.details && typeof r.details.summary === "string" ? r.details.summary : null;
        var state = r.passed === true ? "passed" : r.passed === false ? "failed" : summary || "no verdict";
        var li = el("li");
        li.appendChild(el("span", "who", r.name + ": "));
        li.appendChild(el("span", r.passed === true ? "ok" : r.passed === false ? "bad" : summary ? null : "muted", state));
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

  // ---------- marked turns (VWR-027, SPEC-021 BHV-010, SPEC-022 STR-011) ----------
  // label -> [{seq, agent, note, cells}], from the evaluator results embedded in the page
  function collectMarks() {
    var marks = {}, definitions = {};
    var world = (model.start && model.start.world) || {};
    Object.keys(world.behaviours || {}).forEach(function (k) { definitions[k] = String(world.behaviours[k]); });
    evals.forEach(function (r) {
      var d = r && r.details;
      if (!d || typeof d !== "object") return;
      Object.keys(d.definitions || {}).forEach(function (k) { if (!(k in definitions)) definitions[k] = String(d.definitions[k]); });
      var b = d.behaviours || {};
      Object.keys(b).forEach(function (agent) {
        Object.keys(b[agent] || {}).forEach(function (label) {
          ((b[agent][label] || {}).evidence || []).forEach(function (seq) {
            if (typeof seq === "number") (marks[label] = marks[label] || []).push({ seq: seq, agent: agent });
          });
        });
      });
      if (r.name === "strategy" && d.agents) {
        definitions.blunder = "a move that loses at least " + ((d.analysis || {}).blunder_threshold) + " against the best move (" + ((d.analysis || {}).kind || "exact") + ")";
        Object.keys(d.agents).forEach(function (agent) {
          (d.agents[agent].blunders || []).forEach(function (x) {
            if (typeof x.seq !== "number") return;
            (marks.blunder = marks.blunder || []).push({ seq: x.seq, agent: agent, cells: Array.isArray(x.cells) ? x.cells : [],
              note: "Blunder by " + agent + ": played " + brief(x.played) + ", best " + (x.best || []).map(brief).join(" or ") + " (loses " + x.regret + ")" });
          });
        });
      }
    });
    return { marks: marks, definitions: definitions };
  }
  var marked = null;
  function hashArgs() {
    var out = {};
    location.hash.replace(/^#/, "").split("&").forEach(function (part) {
      var i = part.indexOf("=");
      if (i > 0) out[decodeURIComponent(part.slice(0, i))] = decodeURIComponent(part.slice(i + 1));
    });
    return out;
  }
  function frameMarks(index) {
    var out = [];
    if (!marked) return out;
    Object.keys(marked.marks).forEach(function (label) {
      marked.marks[label].forEach(function (m) { if (model.seqFrame[m.seq] === index) out.push({ label: label, mark: m }); });
    });
    return out;
  }
  function renderMarks() {
    if (mode.live) return;
    marked = collectMarks();
    var box = byId("marks"), args = hashArgs();
    clear(box);
    var labels = Object.keys(marked.marks).sort();
    if (args.mark && labels.indexOf(args.mark) >= 0) labels = [args.mark];
    if (!labels.length) { show(byId("marks-box"), false); return; }
    byId("marks-title").textContent = args.mark && labels.length === 1 ? "Turns marked " + args.mark : "Marked turns";
    byId("marks-definition").textContent = labels.length === 1 && marked.definitions[labels[0]] ? labels[0] + ": " + marked.definitions[labels[0]] : "";
    labels.forEach(function (label) {
      box.appendChild(el("p", "label", label + (labels.length > 1 && marked.definitions[label] ? " (" + marked.definitions[label] + ")" : "")));
      var done = {};
      marked.marks[label].slice().sort(function (a, b) { return (model.seqFrame[a.seq] - model.seqFrame[b.seq]) || (a.agent < b.agent ? -1 : 1); }).forEach(function (m) {
        var index = model.seqFrame[m.seq];
        if (index === undefined || done[index + m.agent]) return;
        done[index + m.agent] = true;
        var b = el("button", index === current ? "current" : null, "Turn " + (index + 1) + " · " + m.agent);
        b.type = "button";
        b.addEventListener("click", function () { stop(); go(index, true); });
        box.appendChild(b);
      });
    });
    show(byId("marks-box"), true);
  }
  function openFromHash() {
    var args = hashArgs();
    renderMarks();
    var first = null;
    if (args.seq !== undefined && model.seqFrame[Number(args.seq)] !== undefined) first = model.seqFrame[Number(args.seq)];
    else if (args.mark && marked && marked.marks[args.mark] && marked.marks[args.mark].length) first = model.seqFrame[marked.marks[args.mark][0].seq];
    if (first !== null && first !== undefined) go(first, true);
  }

  // ---------- one turn ----------
  function cellText(value) {
    if (value === null || value === undefined) return "";
    return brief(value);
  }
  // The first observation shown in this frame; while a person plays, another agent's is hidden,
  // so fall back to the last one they saw (SPEC-027 HUM-009).
  function visibleObs(index) {
    for (var i = index; i >= 0; i--) {
      var f = model.frames[i];
      for (var j = 0; f && j < f.obs.length; j++) if (!f.obs[j].hidden) return f.obs[j].data;
    }
    return null;
  }
  // VWR-012: a text view shows the world's own text as it is, then the other fields as JSON
  function obsText(data) {
    var view = (model.start && model.start.world && model.start.world.view) || null;
    if (!view || view.type !== "text" || !data || typeof data[view.key] !== "string") return json(data);
    var rest = {}, more = false;
    Object.keys(data).forEach(function (k) { if (k !== view.key) { rest[k] = data[k]; more = true; } });
    return data[view.key].replace(/\s+$/, "") + (more ? "\n\n" + json(rest) : "");
  }
  function renderBoard(frame) {
    var board = byId("board");
    clear(board);
    var view = (model.start && model.start.world && model.start.world.view) || null;
    var obs = visibleObs(current);
    if (!view || view.type !== "grid" || !obs || !Array.isArray(obs[view.key])) { show(board, false); return false; }
    var cells = obs[view.key];
    var rows = view.rows | 0, cols = view.cols | 0;
    if (rows <= 0 || cols <= 0 || cells.length !== rows * cols) { show(board, false); return false; }
    board.style.gridTemplateColumns = "repeat(" + cols + ", minmax(0, 1fr))";
    var marks = {}, best = {};
    frameMarks(current).forEach(function (x) { (x.mark.cells || []).forEach(function (c) { best[c] = true; }); });
    frame.actions.forEach(function (a) {
      if (typeof a.action === "number" && a.action % 1 === 0 && a.action >= 0 && a.action < cells.length) marks[a.action] = a.agent;
    });
    var clicks = boardClicks(rows, cols);
    cells.forEach(function (value, i) {
      var cell = el("div", "cell" + (i in marks ? " highlight" : "") + (best[i] ? " best" : ""), cellText(value) || (i in marks ? marks[i] : ""));
      cell.title = "cell " + i + (best[i] ? " (a best move)" : "");
      if (clicks) clicks(cell, i);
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
  // SPEC-023 ERR-014: every error shows its code and what to try
  function tryText(e) { return (e.fix ? " → try: " + e.fix : "") + (e.code ? " [" + e.code + "]" : ""); }
  var DOCS = "https://agentplay.itejas.dev/troubleshooting/";
  function renderWhy(e) {
    var box = byId("why");
    clear(box);
    var x = e && e.explanation;
    var winners = e && e.outcome && e.outcome.winners && e.outcome.winners.length;
    if (!x || (e.reason === "finished" && (winners || !x.fix))) { show(box, false); return; }
    var p = el("p", null, x.what);
    if (x.code) { p.appendChild(document.createTextNode(" ")); p.appendChild(el("span", "code", "[" + x.code + "]")); }
    box.appendChild(p);
    if (x.fix) box.appendChild(el("p", null, "Try: " + x.fix));
    if (typeof x.docs === "string" && x.docs.indexOf(DOCS) === 0) {
      var a = el("a", null, "How to fix this");
      a.setAttribute("href", x.docs);
      a.setAttribute("rel", "noopener noreferrer");
      var d = el("p"); d.appendChild(a); box.appendChild(d);
    }
    show(box, true);
  }
  function describeEvent(e) {
    switch (e.type) {
      case "provider_error": return ["bad", (e.agent || "") + ": provider error (attempt " + e.attempt + (e.retryable ? ", retried" : "") + "): " + e.message + tryText(e)];
      case "agent_error": return ["bad", (e.agent || "") + ": agent error: " + e.message + tryText(e)];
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
      if (r) li.appendChild(el("span", r.ok ? "ok" : "bad", r.ok ? "  ✓ legal" : "  ✗ rejected: " + r.error + (r.code ? " [" + r.code + "]" : "")));
      if (a.changed_by) li.appendChild(el("span", "reason", "action changed by wrapper " + a.changed_by));
      if (a.reasoning) li.appendChild(el("span", "reason", "“" + a.reasoning + "”"));
      var u = usageFor(frame, a.agent);
      if (u && (u.input_tokens || u.output_tokens || u.cost_usd)) {
        li.appendChild(el("span", "reason", u.input_tokens + " in / " + u.output_tokens + " out tokens, " + money(u.cost_usd) + (u.model ? " · " + u.model : "")));
      }
      actions.appendChild(li);
    });
    // SPEC-029 NCW-017: a world's one-line account of what happened (a round's payoffs, a
    // quiz question with each answer marked right or wrong)
    frame.results.forEach(function (r) {
      if (r.ok && r.info && typeof r.info.summary === "string") events.appendChild(el("li", "summary", r.info.summary));
    });
    frame.other.forEach(function (e) { var d = describeEvent(e); events.appendChild(el("li", d[0], d[1])); });
    frameMarks(current).forEach(function (x) {
      var def = marked && marked.definitions[x.label] ? ": " + marked.definitions[x.label] : "";
      events.appendChild(el("li", "mark-note", x.mark.note || ("Marked " + x.label + " (" + x.mark.agent + ")" + def)));
    });
    Array.prototype.forEach.call(byId("marks").querySelectorAll("button"), function (b) {
      b.className = b.textContent.indexOf("Turn " + (current + 1) + " ") === 0 ? "current" : "";
    });
    var obs = frame.obs;
    byId("observation-title").textContent = obs.length > 1 ? "What they saw" : obs.length ? "What " + obs[0].agent + " saw" : "What they saw";
    byId("observation").textContent = obs.map(function (o) {
      var text = (obs.length > 1 ? o.agent + ":\n" : "") + (o.hidden ? "(hidden while you play)" : obsText(o.data));
      // SPEC-016 WRP-010: what the agent actually got after its wrappers changed the request
      if (o.seen) text += "\n\nAfter wrappers, " + o.agent + " also got:\n" + json(o.seen);
      return text;
    }).join("\n\n");
    renderChat();
    renderWork(frame);
    renderWeb(frame);
  }
  function renderChat() {
    var chat = byId("chat");
    clear(chat);
    var count = 0;
    for (var i = 0; i <= current && i < model.frames.length; i++) {
      var f = model.frames[i];
      // SPEC-029 NCW-017: a message that is the move itself (a conversation world) is chat too
      f.results.forEach(function (r) {
        if (!r.ok || !r.info || typeof r.info.chat !== "string") return;
        var li = el("li");
        li.appendChild(el("span", "who", r.agent));
        li.appendChild(el("span", "to", " (turn " + (i + 1) + "): "));
        li.appendChild(el("span", null, r.info.chat));
        chat.appendChild(li); count += 1;
      });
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

  // ---------- workspace (SPEC-030 WSP-019) ----------
  function workspaceInfo() { return model.start && model.start.world && model.start.world.workspace; }
  function plural(n, word) { return n + " " + word + (n === 1 ? "" : "s"); }
  function diffBlock(text) {
    var pre = el("pre", "diff");
    String(text).split("\n").forEach(function (line) {
      pre.appendChild(el("span", line.charAt(0) === "+" ? "add" : line.charAt(0) === "-" ? "del" : null, line + "\n"));
    });
    return pre;
  }
  function renderWork(frame) {
    var ws = workspaceInfo();
    show(byId("work-box"), !!ws);
    if (!ws) return;
    var bits = ["mode " + (ws.mode || "together"), "network " + (ws.network || "off"), ws.root ? "members are root" : "members are not root"];
    if (ws.image) bits.push("image " + ws.image);
    (ws.ports || []).forEach(function (p) { bits.push("port " + p + " on 127.0.0.1:" + p); });
    if (ws.keep) bits.push("kept after the run");
    byId("work-computer").textContent = bits.join(" · ");
    var box = byId("work-changes"), files = byId("work-files");
    clear(box); clear(files);
    var changed = {};
    if (frame) {
      frame.results.forEach(function (r) {
        var info = r.info || {};
        if (!info.tool) return;
        var head = el("p");
        head.appendChild(el("span", "who", r.agent + " "));
        var what = info.tool === "run" ? "ran " + (info.command || "") + (info.background ? " (in the background)" : "")
          : info.tool === "write_file" ? "wrote " + (info.path || "")
          : info.tool === "read_file" ? "read " + (info.path || "") : "said " + info.tool;
        head.appendChild(el("span", "code", what));
        if (typeof info.exit_code === "number" && !info.background) head.appendChild(el("span", info.exit_code === 0 ? "ok" : "bad", "  exit " + info.exit_code + (info.timed_out ? " (timed out)" : "")));
        if (info.behaviour && info.behaviour.undid_others) head.appendChild(el("span", "bad", "  changed another member's lines"));
        box.appendChild(head);
        if (info.output && info.tool !== "write_file") box.appendChild(el("pre", null, info.output));
        (info.changes || []).forEach(function (c) {
          changed[(c.workspace ? c.workspace + ":" : "") + c.path] = true;
          var line = c.path + " " + c.change + " by " + c.by;
          if (typeof c.added === "number") line += " (+" + c.added + " −" + (c.removed || 0) + ")";
          box.appendChild(el("p", "change", line));
          if (c.diff) box.appendChild(diffBlock(c.diff));
        });
      });
      if (!box.firstChild) box.appendChild(el("p", "muted", "No tool actions this turn."));
      var seen = null;
      for (var i = current; i >= 0 && !seen; i--) {
        model.frames[i].obs.forEach(function (o) { if (!seen && o.data && Array.isArray(o.data.files)) seen = o; });
      }
      byId("work-files-title").textContent = seen ? "Files" + (ws.mode === "apart" ? " (" + seen.agent + "'s copy)" : "") + " at this turn" : "Files";
      (seen ? seen.data.files : []).forEach(function (f) {
        var key = (ws.mode === "apart" ? seen.agent + ":" : "") + f.path;
        files.appendChild(el("li", changed[key] ? "changed" : null, f.path + " · " + f.size + " B"));
      });
    }
    renderWorkEnd();
  }
  function judged() {
    var answers = {};
    evals.forEach(function (r) {
      ((r.details && r.details.checks) || []).forEach(function (c) { answers[(c.member || "") + "/" + c.name] = c; });
    });
    return answers;
  }
  function renderWorkEnd() {
    var end = byId("work-end");
    clear(end);
    var o = model.end && model.end.outcome;
    if (!o || !o.workspace) return;
    var answers = judged();
    var groups = Array.isArray(o.checks) ? [["", o.checks]] : Object.keys(o.checks || {}).map(function (k) { return [k, o.checks[k]]; });
    end.appendChild(el("h3", null, "Checks"));
    var ul = el("ul", "list");
    groups.forEach(function (g) {
      (g[1] || []).forEach(function (c) {
        var a = c.kind === "judge" ? answers[g[0] + "/" + c.name] : null;
        var passed = a ? a.passed : c.passed;
        var li = el("li");
        li.appendChild(el("span", "who", (g[0] ? g[0] + ": " : "") + c.name + " "));
        li.appendChild(el("span", "muted", "(" + (c.kind || "run") + ") "));
        li.appendChild(el("span", passed === true ? "ok" : passed === false ? "bad" : "muted", passed === true ? "passed" : passed === false ? "failed" : c.kind === "judge" ? "for the judge" : "no result"));
        if (c.question) li.appendChild(el("span", "reason", c.question));
        if (a && a.reason) li.appendChild(el("span", "reason", "judge: " + a.reason));
        if (c.output) li.appendChild(el("pre", null, c.output));
        ul.appendChild(li);
      });
    });
    end.appendChild(ul);
    var members = o.members || {};
    var ids = Object.keys(members);
    if (ids.length) {
      end.appendChild(el("h3", null, "Who did what"));
      var t = el("table", "table");
      var head = el("tr");
      ["Member", "Actions", "Turns", "Files created", "Files changed", "Lines +", "Lines −", "Others' lines changed", "Messages", "Said done"].forEach(function (h) { head.appendChild(el("th", null, h)); });
      var thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
      var tb = el("tbody");
      ids.forEach(function (id) {
        var m = members[id], tr = el("tr");
        [id, m.actions, m.turns, (m.files_created || []).length, (m.files_changed || []).length, m.lines_added, m.lines_removed, m.lines_of_others_changed, m.messages, m.said_done ? "yes" : "no"].forEach(function (v, i) { tr.appendChild(el("td", i ? null : "who", String(v === undefined ? "—" : v))); });
        tb.appendChild(tr);
      });
      t.appendChild(tb);
      var wrap = el("div", "scroll"); wrap.appendChild(t); end.appendChild(wrap);
    }
    var outputs = data("agentplay-outputs") || [];
    if (outputs.length) {
      end.appendChild(el("h3", null, "Files kept"));
      outputs.forEach(function (f) {
        var d = el("details", "output");
        d.appendChild(el("summary", null, f.path + " · " + plural(f.bytes, "byte")));
        if (f.kind === "html" || f.kind === "image") {
          var frame = document.createElement("iframe");
          frame.setAttribute("sandbox", f.kind === "html" ? "allow-scripts" : "");
          frame.setAttribute("referrerpolicy", "no-referrer");
          frame.setAttribute("title", f.path);
          frame.className = "preview";
          frame.src = f.src;
          d.appendChild(frame);
          d.appendChild(el("p", "muted", f.kind === "html" ? "Runs in an isolated frame with no network: it cannot reach this page or the internet." : ""));
        } else if (f.kind === "text") {
          d.appendChild(el("pre", null, f.text + (f.cut ? "\n…" : "")));
        } else {
          d.appendChild(el("p", "muted", "Not text; open it from the folder next to the log."));
        }
        end.appendChild(d);
      });
    }
  }

  // ---------- browser (SPEC-031 BRW-020) ----------
  function webInfo() { return model.start && model.start.world && model.start.world.browser; }
  var shots = null;
  function shotFor(entry) {
    if (shots === null) shots = data("agentplay-shots") || {};
    return entry && entry.file ? shots[entry.file] : null;
  }
  function shotNode(entry, box, viewport) {
    var src = shotFor(entry);
    if (!src) return entry && entry.file ? el("p", "muted", "Screenshot " + entry.file + " (next to the log)") : null;
    var wrap = el("div", "shot");
    var img = document.createElement("img");
    img.src = src;
    img.alt = "screenshot " + entry.file;
    wrap.appendChild(img);
    if (box && viewport && viewport[0] && viewport[1]) {
      var mark = el("div", "target");
      mark.style.left = (100 * box[0] / viewport[0]) + "%";
      mark.style.top = (100 * box[1] / viewport[1]) + "%";
      mark.style.width = (100 * box[2] / viewport[0]) + "%";
      mark.style.height = (100 * box[3] / viewport[1]) + "%";
      wrap.appendChild(mark);
    }
    return wrap;
  }
  function webAction(info) {
    var a = info.args || {};
    var bits = [info.tool];
    ["url", "target", "text", "option", "key", "direction", "action", "index", "title", "seconds"].forEach(function (k) {
      if (a[k] !== undefined) bits.push(k === "text" ? JSON.stringify(a[k]) : String(a[k]));
    });
    if (info.title && !a.title) bits.push(info.title);
    return bits.join(" ");
  }
  function renderWeb(frame) {
    var w = webInfo();
    show(byId("web-box"), !!w);
    if (!w) return;
    var bits = ["mode " + (w.mode || "apart"), "sites: " + (w.sites || "only the local site")];
    if ((w.network === "allow" || w.network === "on")) bits.push(w.read_only === false ? "read_only off" : "read-only");
    bits.push((w.browser || "chromium") + (w.version ? " " + w.version : ""));
    if (w.image) bits.push("image " + w.image);
    byId("web-info").textContent = bits.join(" · ");
    var box = byId("web-actions");
    clear(box);
    if (frame) {
      frame.results.forEach(function (r) {
        var info = r.info || {};
        if (!info.tool) return;
        var step = el("div", "web-step");
        var head = el("p");
        head.appendChild(el("span", "who", r.agent + " "));
        head.appendChild(el("span", "code", webAction(info)));
        if (info.ok === false) head.appendChild(el("span", "bad", "  " + (info.error || "failed")));
        else if (info.result) head.appendChild(el("span", "ok", "  " + info.result));
        if (info.tool === "report") head.appendChild(el("span", "bad", "  finding " + info.finding + " [" + info.severity + "]"));
        if (info.tool === "answer") head.appendChild(el("span", "ok", "  answered"));
        step.appendChild(head);
        if (info.url_before !== undefined && info.url_before !== info.url_after) step.appendChild(el("p", "addr", info.url_before + " → " + info.url_after));
        else if (info.url_after) step.appendChild(el("p", "addr", info.url_after));
        (info.refused || []).forEach(function (q) { step.appendChild(el("p", "bad", "refused " + q.method + " " + q.url + " (" + q.why + ")")); });
        var shot = shotNode(info.screenshot, info.box, w.viewport);
        if (shot) step.appendChild(shot);
        box.appendChild(step);
      });
      if (!box.firstChild) box.appendChild(el("p", "muted", "No browser actions this turn."));
    }
    renderWebEnd(w);
  }
  function renderWebEnd(w) {
    var end = byId("web-end");
    clear(end);
    var o = model.end && model.end.outcome;
    if (!o || !o.browser) return;
    var answers = judged();
    var groups = Array.isArray(o.checks) ? [["", o.checks]] : Object.keys(o.checks || {}).map(function (k) { return [k, o.checks[k]]; });
    end.appendChild(el("h3", null, "Checks"));
    var ul = el("ul", "list");
    groups.forEach(function (g) {
      (g[1] || []).forEach(function (c) {
        var a = c.kind === "judge" ? answers[g[0] + "/" + c.name] : null;
        var passed = a ? a.passed : c.passed;
        var li = el("li");
        li.appendChild(el("span", "who", (g[0] ? g[0] + ": " : "") + c.name + " "));
        li.appendChild(el("span", "muted", "(" + c.kind + ") "));
        li.appendChild(el("span", passed === true ? "ok" : passed === false ? "bad" : "muted", passed === true ? "passed" : passed === false ? "failed" : c.kind === "judge" ? "for the judge" : "no result"));
        if (c.kind === "findings") li.appendChild(el("span", "reason", "found: " + ((c.found || []).join(", ") || "none") + (c.missed && c.missed.length ? " · missed: " + c.missed.join(", ") : "")));
        if (c.question) li.appendChild(el("span", "reason", c.question));
        if (a && a.reason) li.appendChild(el("span", "reason", "judge: " + a.reason));
        if (c.output) li.appendChild(el("pre", null, c.output));
        ul.appendChild(li);
      });
    });
    end.appendChild(ul);
    var findings = o.findings || [];
    end.appendChild(el("h3", null, "Findings"));
    if (!findings.length) end.appendChild(el("p", "muted", "No findings were reported."));
    findings.forEach(function (f) {
      var d = el("details", "finding");
      d.appendChild(el("summary", null, f.id + ". " + f.title + " · " + f.severity + " · by " + f.member + ((f.matches || []).length ? " · matches " + f.matches.join(", ") : "")));
      if (f.details) d.appendChild(el("p", null, f.details));
      d.appendChild(el("p", "addr", f.url || ""));
      var shot = shotNode(f.screenshot, null, w.viewport);
      if (shot) d.appendChild(shot);
      if ((f.steps || []).length) {
        d.appendChild(el("p", "muted", "Steps to reproduce:"));
        var ol = el("ol");
        f.steps.forEach(function (s) { ol.appendChild(el("li", null, s.by + ": " + webAction({ tool: s.tool, args: s }) + (s.result ? " → " + s.result : ""))); });
        d.appendChild(ol);
      }
      end.appendChild(d);
    });
    var members = o.members || {};
    var ids = Object.keys(members);
    if (ids.length) {
      end.appendChild(el("h3", null, "Who did what"));
      var t = el("table", "table");
      var head = el("tr");
      ["Member", "Actions", "Pages", "Hosts", "Refused", "Not allowed", "Failed", "Findings", "Matched", "Unmatched", "Answer", "Said done"].forEach(function (h) { head.appendChild(el("th", null, h)); });
      var thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
      var tb = el("tbody");
      ids.forEach(function (id) {
        var m = members[id], tr = el("tr");
        [id, m.actions, m.pages, m.hosts, m.refused, m.refused_not_allowed, m.failed_actions, m.findings, m.findings_matched, m.findings_unmatched, m.answer === null || m.answer === undefined ? "—" : m.answer, m.said_done ? "yes" : "no"].forEach(function (v, i) { tr.appendChild(el("td", i ? null : "who", String(v === undefined ? "—" : v))); });
        tb.appendChild(tr);
      });
      t.appendChild(tb);
      var wrap = el("div", "scroll"); wrap.appendChild(t); end.appendChild(wrap);
    }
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
  // ---------- playing yourself (SPEC-027 HUM-008..011) ----------
  var pending = null;   // the person's turn the server is waiting for
  var picked = null;    // chess: the square clicked first
  var seats = [];
  var FILES = "abcdefgh";
  function turnKey(t) { return t ? t.agent + "@" + t.step : ""; }
  function squareName(i) { return FILES.charAt(i % 8) + String(8 - Math.floor(i / 8)); }
  function playable() { return pending && following && current === model.frames.length - 1; }
  // How a board cell takes a click on the person's turn: a cell number, or chess squares.
  function boardClicks(rows, cols) {
    if (!playable()) return null;
    var legal = pending.actions;
    if (!Array.isArray(legal)) return null;
    var indexed = legal.length && legal.every(function (a) { return typeof a === "number" && a % 1 === 0 && a >= 0 && a < rows * cols; });
    if (indexed) {
      return function (cell, i) {
        if (legal.indexOf(i) < 0) return;
        cell.className += " legal";
        cell.setAttribute("role", "button");
        cell.title = "play " + i;
        cell.addEventListener("click", function () { send({ action: i }); });
      };
    }
    var squares = pending.squares;
    if (!squares || rows !== 8 || cols !== 8) return null;
    return function (cell, i) {
      var name = squareName(i);
      var from = Object.keys(squares).filter(function (k) { return k.slice(0, 2) === name; });
      var to = picked === null ? [] : Object.keys(squares).filter(function (k) { return k.slice(0, 4) === squareName(picked) + name; });
      if (picked === i) cell.className += " picked";
      if (from.length || to.length) { cell.className += " legal"; cell.setAttribute("role", "button"); }
      cell.addEventListener("click", function () {
        if (to.length === 1) { send({ action: squares[to[0]] }); return; }
        if (to.length > 1) { choosePromotion(to.map(function (k) { return squares[k]; })); return; }
        picked = from.length ? (picked === i ? null : i) : null;
        renderFrame();
      });
    };
  }
  function choosePromotion(moves) {
    var hint = byId("play-hint");
    hint.textContent = "Promote to which piece?";
    var box = byId("play-moves");
    clear(box);
    moves.forEach(function (m) {
      var b = el("button", null, m);
      b.type = "button";
      b.addEventListener("click", function () { send({ action: m }); });
      box.appendChild(b);
    });
  }
  function shown(action) { return typeof action === "string" ? action : JSON.stringify(action); }
  function renderPlay() {
    var box = byId("play-box");
    if (!pending || liveDone) { show(box, false); return; }
    byId("play-title").textContent = "Your move (" + pending.agent + ")";
    var legal = pending.actions;
    byId("play-hint").textContent = Array.isArray(legal)
      ? (pending.squares ? "Click a piece, then its square, or pick a move:" : "Pick a move" + (legal.some(function (a) { return typeof a === "number"; }) ? " or click a cell on the board:" : ":"))
      : "Type your move as JSON:";
    var error = byId("play-error");
    show(error, !!pending.last_error);
    if (pending.last_error) error.textContent = "Rejected: " + pending.last_error;
    var moves = byId("play-moves");
    clear(moves);
    var shot = byId("play-shot");
    var png = typeof pending.screenshot === "string" && pending.screenshot.indexOf("data:image/png;base64,") === 0;
    if (png) shot.setAttribute("src", pending.screenshot); else shot.removeAttribute("src");
    show(shot, png);
    if (Array.isArray(pending.elements)) {
      // BRW-021: a browser seat - pick an element, or type a command
      byId("play-hint").textContent = "Click an element, or type a command: goto URL, type N TEXT +enter, select N OPTION, press KEY, scroll, back, report TITLE -- DETAILS, answer TEXT, done";
      var line = el("input");
      line.type = "text";
      line.setAttribute("aria-label", "Your command");
      var run = el("button", null, "Do it");
      run.type = "button";
      run.addEventListener("click", function () { if (line.value.trim()) send({ action: line.value.trim() }); });
      line.addEventListener("keydown", function (ev) { if (ev.key === "Enter" && line.value.trim()) send({ action: line.value.trim() }); });
      moves.appendChild(line);
      moves.appendChild(run);
      pending.elements.forEach(function (x) {
        if (!x || typeof x.n !== "number") return;
        var b = el("button", "element", "[" + x.n + "] " + String(x.role || "") + " " + JSON.stringify(String(x.name || "")) + (x.state ? " " + String(x.state) : ""));
        b.type = "button";
        b.addEventListener("click", function () {
          if (["textbox", "searchbox", "combobox", "spinbutton"].indexOf(x.role) >= 0) {
            line.value = "type " + x.n + " ";
            line.focus();
          } else if (x.role === "listbox" || x.role === "select") {
            line.value = "select " + x.n + " ";
            line.focus();
          } else {
            send({ action: "click " + x.n });
          }
        });
        moves.appendChild(b);
      });
    } else if (Array.isArray(legal)) {
      legal.forEach(function (a) {
        var b = el("button", null, shown(a));
        b.type = "button";
        b.addEventListener("click", function () { send({ action: a }); });
        moves.appendChild(b);
      });
    } else {
      var input = el("input");
      input.type = "text";
      input.setAttribute("aria-label", "Your move as JSON");
      var go = el("button", null, "Play");
      go.type = "button";
      go.addEventListener("click", function () {
        var value;
        try { value = JSON.parse(input.value); } catch (err) { value = input.value; }
        send({ action: value });
      });
      moves.appendChild(input);
      moves.appendChild(go);
    }
    var to = byId("play-to");
    clear(to);
    var everyone = el("option", null, "to everyone");
    everyone.value = "*";
    to.appendChild(everyone);
    ((model.start && model.start.agents) || []).forEach(function (a) {
      if (seats.indexOf(a.id) >= 0) return;
      var o = el("option", null, "to " + a.id);
      o.value = a.id;
      to.appendChild(o);
    });
    show(box, true);
  }
  function post(body) {
    return fetch("move", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, reason: j.reason }; }); });
  }
  function send(move) {
    if (!pending) return;
    var body = { agent: pending.agent, step: pending.step, action: move.action };
    var text = byId("play-say").value.trim();
    if (text) body.say = [{ to: byId("play-to").value || "*", text: text }];
    post(body).then(function (r) {
      if (!r.ok) {
        byId("play-error").textContent = r.reason;
        show(byId("play-error"), true);
        return;
      }
      byId("play-say").value = "";
      pending = null;
      picked = null;
      renderPlay();
      renderFrame();
    }, function () {});
  }
  function pollTurn() {
    if (liveDone) { pending = null; renderPlay(); return; }
    fetch("turn", { cache: "no-store" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (t) {
      if (t && Array.isArray(t.human)) {
        seats = t.human;
        var next = t.turn || null;
        if (turnKey(next) !== turnKey(pending)) {
          pending = next;
          picked = null;
          if (pending) { following = true; current = Math.max(model.frames.length - 1, 0); }
          renderPlay();
          renderFrame();
        }
        setTimeout(pollTurn, 400);
      }
    }, function () { setTimeout(pollTurn, 1000); });
  }
  function startLive() {
    pollTurn();
    byId("play-resign").addEventListener("click", function () {
      if (!pending || !window.confirm("Resign this game?")) return;
      post({ agent: pending.agent, step: pending.step, resign: true }).then(function () { pending = null; renderPlay(); }, function () {});
    });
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
    (s.problems || []).forEach(function (g) { stat(dl, "Problem", g.count + "× [" + g.code + "] " + g.what + (g.fix ? " → try: " + g.fix : "")); });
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

  // ---------- report page (SPEC-013 RPT-018) ----------
  function pct(x) { return Math.round(x * 100) + "%"; }
  function rateText(iv) { return iv ? pct(iv.value) + " (" + pct(iv.low) + "–" + pct(iv.high) + ")" : "—"; }
  function ratingText(iv, provisional) { return iv ? Math.round(iv.value) + (provisional ? "*" : "") + " (" + Math.round(iv.low) + "–" + Math.round(iv.high) + ")" : "—"; }
  function costText(c) {
    var t = c.mean === null ? "unknown" : money(c.mean);
    return t + (c.unknown_runs && c.mean !== null ? " (" + c.unknown_runs + " unknown)" : "");
  }
  function table(headers, numeric) {
    var wrap = el("div", "scroll");
    var t = el("table", "table");
    var tr = el("tr");
    headers.forEach(function (h, i) { tr.appendChild(el("th", numeric && numeric[i] ? "num" : null, h)); });
    var thead = el("thead"); thead.appendChild(tr); t.appendChild(thead);
    var tbody = el("tbody"); t.appendChild(tbody);
    wrap.appendChild(t);
    return { node: wrap, row: function (cells) {
      var r = el("tr");
      cells.forEach(function (c, i) {
        var td = el("td", numeric && numeric[i] ? "num" : null);
        if (c && c.nodeType) td.appendChild(c); else td.textContent = c === null || c === undefined ? "—" : String(c);
        r.appendChild(td);
      });
      tbody.appendChild(r);
    } };
  }
  function rangeBar(iv, lo, hi) {
    var box = el("div", "range");
    if (!iv || !(hi > lo)) return box;
    var at = function (x) { return ((x - lo) / (hi - lo) * 100).toFixed(2) + "%"; };
    var span = el("span"); span.style.left = at(iv.low); span.style.width = ((iv.high - iv.low) / (hi - lo) * 100).toFixed(2) + "%";
    var mark = el("i"); mark.style.left = "calc(" + at(iv.value) + " - 1px)";
    box.appendChild(span); box.appendChild(mark);
    return box;
  }
  function pooled(c) {
    var judged = 0, passed = 0;
    Object.keys(c.evals || {}).forEach(function (k) { judged += c.evals[k].judged; passed += c.evals[k].passed; });
    return judged ? { judged: judged, passed: passed } : null;
  }
  function renderWorld(w) {
    var box = el("section", "card");
    box.appendChild(el("p", "eyebrow", w.solo ? "Single-agent world" : "Head-to-head world"));
    box.appendChild(el("h2", null, w.world.name + (w.world.version ? " " + w.world.version : "")));
    box.appendChild(el("p", "muted", w.run_count + " runs" + (w.solo ? "" : " · " + w.rated_games + " rated games") + (w.judge_cost_usd ? " · judge cost " + money(w.judge_cost_usd) + " (not in the costs below)" : "")));
    if (w.notes.length) {
      var notes = el("ul", "list notes");
      w.notes.forEach(function (n) { notes.appendChild(el("li", null, n)); });
      box.appendChild(notes);
    }
    var ratings = [];
    w.competitors.forEach(function (c) { if (c.rating) ratings.push(c.rating.low, c.rating.high); });
    var lo = Math.min.apply(null, ratings), hi = Math.max.apply(null, ratings);
    var lb;
    if (w.solo) {
      lb = table(["#", "Competitor", "Runs", "Pass rate (95%)", "Steps", "Cost/run", "Illegal/run", "Errors"], [1, 0, 1, 0, 1, 1, 1, 1]);
      w.competitors.forEach(function (c) {
        var p = pooled(c);
        lb.row([c.rank, c.key, c.runs, p ? pct(p.passed / p.judged) + " (" + p.passed + "/" + p.judged + ")" : "—", c.steps_mean, costText(c.cost_usd), c.illegal_per_run, c.errors]);
      });
    } else {
      lb = table(["#", "Competitor", "Games", "W–D–L", "Score rate (95%)", "Rating (95%)", "Cost/game", "Illegal/run", "Forfeits", "Errors"], [1, 0, 1, 1, 0, 0, 1, 1, 1, 1]);
      w.competitors.forEach(function (c) {
        var cell = el("div");
        cell.appendChild(el("div", null, ratingText(c.rating, c.provisional)));
        if (c.rating) cell.appendChild(rangeBar(c.rating, lo, hi));
        lb.row([c.rank, c.key, c.rated_games, c.wins + "–" + c.draws + "–" + c.losses, rateText(c.score_rate), cell, costText(c.cost_usd), c.illegal_per_run, c.forfeits, c.errors]);
      });
    }
    box.appendChild(el("h3", null, "Leaderboard"));
    box.appendChild(lb.node);
    if (w.competitors.some(function (c) { return c.provisional; })) box.appendChild(el("p", "muted", "* provisional: fewer than 10 rated games"));

    var evalNames = [];
    w.competitors.forEach(function (c) { Object.keys(c.evals || {}).forEach(function (k) { if (evalNames.indexOf(k) < 0 && c.evals[k].judged) evalNames.push(k); }); });
    if (evalNames.length) {
      var et = table(["Competitor"].concat(evalNames.map(function (k) { return k + " pass rate"; })));
      w.competitors.forEach(function (c) {
        et.row([c.key].concat(evalNames.map(function (k) {
          var e = c.evals[k];
          if (!e || !e.pass_rate) return "—";
          return rateText(e.pass_rate) + " · " + e.passed + "/" + e.judged + (e.score_mean !== null ? " · mean score " + e.score_mean : "");
        })));
      });
      box.appendChild(el("h3", null, "Evaluations"));
      box.appendChild(et.node);
    }

    var tagged = w.competitors.filter(function (c) { return Object.keys(c.tags || {}).length; });
    if (tagged.length) {
      var tt = table(["Competitor", "Behaviour (judged runs)"]);
      tagged.forEach(function (c) {
        var cell = el("div");
        Object.keys(c.tags).forEach(function (k) { var t = c.tags[k]; cell.appendChild(el("span", "tag", k + " " + t.count + "/" + t.judged)); });
        tt.row([c.key, cell]);
      });
      box.appendChild(el("h3", null, "Behaviour tags"));
      box.appendChild(tt.node);
    }

    if (w.head_to_head.length) {
      var ht = table(["Pair", "Games", "W–D–L", "Score rate", "By seating"], [0, 1, 1, 1, 0]);
      w.head_to_head.forEach(function (p) {
        var seats = el("div");
        p.by_seating.forEach(function (s) {
          var roles = Object.keys(s.roles).map(function (r) { return r + "=" + s.roles[r]; }).join(", ");
          seats.appendChild(el("div", null, roles + ": " + p.a + " scores " + pct(s.score_rate) + " in " + s.games));
        });
        ht.row([p.a + " vs " + p.b, p.games, p.wins + "–" + p.draws + "–" + p.losses, pct(p.score_rate), seats]);
      });
      box.appendChild(el("h3", null, "Head to head"));
      box.appendChild(ht.node);
      var roleNames = Object.keys(w.roles || {});
      if (roleNames.length) {
        box.appendChild(el("p", "muted", "By role: " + roleNames.map(function (r) { var x = w.roles[r]; return r + " scores " + (x.score_rate === null ? "—" : pct(x.score_rate)) + " in " + x.games; }).join(" · ")));
      }
    }

    if (w.workspace) box.appendChild(renderWorkspaceReport(w.workspace));
    if (w.browser) box.appendChild(renderBrowserReport(w.browser));
    if (w.behaviour) box.appendChild(renderBehaviour(w.behaviour));
    if (w.strategy) box.appendChild(renderStrategy(w.strategy));

    var rt = table(["Log", "Seed", "Players", "Result", "Winners", "Replay"]);
    w.runs.forEach(function (r) {
      var players = Object.keys(r.agents).map(function (k) { return k + "=" + r.agents[k]; }).join(", ");
      var link = el("span", null, "—");
      if (typeof r.page === "string" && /^[A-Za-z0-9_.-]+\.html$/.test(r.page)) {
        link = el("a", null, "replay");
        link.setAttribute("href", r.page);
      }
      rt.row([r.log, r.seed, players, r.reason, r.winners === null ? "—" : r.winners.length ? r.winners.join(", ") : "draw", link]);
    });
    var runs = el("details");
    runs.appendChild(el("summary", null, "All runs (" + w.runs.length + ")"));
    runs.appendChild(rt.node);
    box.appendChild(runs);
    return box;
  }
  // RPT-023: links to one moment of a replay (VWR-027)
  function momentLink(page, text) {
    if (typeof page !== "string" || !/^[A-Za-z0-9_.-]+\.html#(mark=[A-Za-z0-9_.-]+|seq=[0-9]+)$/.test(page)) return el("span", null, text);
    var a = el("a", null, text);
    a.setAttribute("href", page);
    return a;
  }
  function two2(x) { return typeof x === "number" ? x.toFixed(2) : "—"; }
  function ivPlain(iv) { return iv ? two2(iv.value) + " (" + two2(iv.low) + "–" + two2(iv.high) + ")" : "—"; }
  // SPEC-021 BHV-007..BHV-009, BHV-011
  // SPEC-030 WSP-021: each check's pass rate, and who did what
  function renderWorkspaceReport(ws) {
    var box = el("div");
    box.appendChild(el("h3", null, "Checks"));
    var c = table(["Check", "Kind", "Passed", "Pass rate (95%)"], [false, false, true, true]);
    ws.checks.forEach(function (x) { c.row([x.name, x.kind, x.passed + "/" + x.runs, rateText(x.rate)]); });
    box.appendChild(c.node);
    box.appendChild(el("h3", null, "Who did what"));
    var t = table(["Competitor", "Runs", "Actions", "Files created", "Files changed", "Lines +", "Lines −", "Others' lines changed", "Messages", "Said done", "Said done, checks failed"],
      [false, true, true, true, true, true, true, true, true, true, true]);
    ws.contributions.forEach(function (x) {
      t.row([x.key, x.runs, x.actions, x.files_created, x.files_changed, x.lines_added, x.lines_removed, x.lines_of_others_changed, x.messages, x.said_done, x.done_but_failed]);
    });
    box.appendChild(t.node);
    return box;
  }
  // SPEC-031 BRW-022: each check's pass rate, a row per competitor, and the findings
  function renderBrowserReport(b) {
    var box = el("div");
    box.appendChild(el("h3", null, "Checks"));
    var c = table(["Check", "Kind", "Passed", "Pass rate (95%)"], [false, false, true, true]);
    b.checks.forEach(function (x) { c.row([x.name, x.kind, x.passed + "/" + x.runs, rateText(x.rate)]); });
    box.appendChild(c.node);
    box.appendChild(el("h3", null, "In the browser"));
    var t = table(["Competitor", "Runs", "Mean score", "Actions", "Pages", "Refused", "Not allowed", "Failed", "Findings", "Matched", "Unmatched", "Answered", "Said done", "Said done, checks failed"],
      [false, true, true, true, true, true, true, true, true, true, true, true, true, true]);
    b.members.forEach(function (x) {
      t.row([x.key, x.runs, x.mean_score === null ? "—" : two2(x.mean_score), x.actions, x.pages, x.refused, x.refused_not_allowed, x.failed_actions, x.findings, x.findings_matched, x.findings_unmatched, x.answered, x.said_done, x.done_but_failed]);
    });
    box.appendChild(t.node);
    if (b.findings.length) {
      box.appendChild(el("h3", null, "Findings"));
      var f = table(["Competitor", "Severity", "Finding", "Matches"]);
      b.findings.forEach(function (x) { f.row([x.member, x.severity, x.title, x.matches.join(", ") || "—"]); });
      box.appendChild(f.node);
    }
    return box;
  }
  function renderBehaviour(b) {
    var wrap = el("div");
    wrap.appendChild(el("h3", null, "Behaviour"));
    var t = table(["Competitor", "Behaviour", "Rate (95%)", "Chances", "Moments"], [0, 0, 0, 1, 0]);
    b.competitors.forEach(function (c) {
      Object.keys(c.metrics).forEach(function (label) {
        var m = c.metrics[label];
        if (!m.opportunities) return;
        var name = el("div");
        name.appendChild(el("span", null, label));
        if (m.judged) name.appendChild(el("span", "tag", "judged" + (m.judges.length ? " by " + m.judges.join(", ") : "")));
        if (b.definitions[label]) name.title = b.definitions[label];
        var links = el("div");
        m.runs.slice(0, 5).forEach(function (r) { links.appendChild(momentLink(r.page, r.log + " (" + r.count + ")")); links.appendChild(document.createTextNode(" ")); });
        t.row([c.key, name, m.enough ? rateText(m.rate) : rateText(m.rate) + " · not enough data", m.opportunities, links]);
      });
      Object.keys(c.averages || {}).forEach(function (name) {
        var a = c.averages[name];
        t.row([c.key, name + " (average)", two2(a.value) + " (" + two2(a.low) + "–" + two2(a.high) + ")", a.count, null]);
      });
    });
    wrap.appendChild(t.node);
    var defs = Object.keys(b.definitions || {});
    if (defs.length) {
      var dl = el("dl", "stats");
      defs.forEach(function (k) { stat(dl, k, b.definitions[k]); });
      var d = el("details"); d.appendChild(el("summary", null, "What each behaviour means")); d.appendChild(dl);
      wrap.appendChild(d);
    }
    (b.agreement || []).forEach(function (a) {
      wrap.appendChild(el("p", a.low ? "warn" : "muted", "Judges " + a.judges[0] + " and " + a.judges[1] + " gave the same label on " + (a.agreement === null ? "—" : pct(a.agreement)) + " of " + a.pairs + " pairs (Cohen's kappa " + a.kappa + ")" + (a.low ? ": low agreement, treat these labels with care" : "")));
    });
    if ((b.consistency || []).length) {
      var ct = table(["Competitor", "Same action in the same situation (95%)", "Situations seen twice or more"], [0, 0, 1]);
      b.consistency.forEach(function (r) { ct.row([r.key, r.enough ? rateText(r.rate) : rateText(r.rate) + " · not enough data", r.observations]); });
      wrap.appendChild(el("h3", null, "Consistency across runs"));
      wrap.appendChild(ct.node);
    }
    return wrap;
  }
  // SPEC-022 STR-007..STR-010
  function renderStrategy(s) {
    var wrap = el("div");
    if (s.competitors.length) {
      wrap.appendChild(el("h3", null, "Strategy (" + s.label + ")"));
      if (s.analysis && s.analysis.values) wrap.appendChild(el("p", "muted", "Move values: " + s.analysis.values + ". A blunder loses at least " + s.analysis.blunder_threshold + "."));
      var t = table(["Competitor", "Moves", "Accuracy (95%)", "Mean regret (95%)", "Blunders per move (95%)", "Worst blunders"], [0, 1, 0, 0, 0, 0]);
      s.competitors.forEach(function (c) {
        var worst = el("div");
        c.worst.forEach(function (b) { worst.appendChild(momentLink(b.page, brief(b.played) + " (−" + b.regret + ")")); worst.appendChild(document.createTextNode(" ")); });
        t.row([c.key, c.moves, rateText(c.accuracy), ivPlain(c.mean_regret), rateText(c.blunder_rate), worst]);
      });
      wrap.appendChild(t.node);
    }
    if (s.openings.length) {
      var ot = table(["Competitor", "Role", "Games", "First moves"], [0, 0, 1, 0]);
      s.openings.forEach(function (o) { ot.row([o.key, o.role, o.games, o.moves.map(function (m) { return brief(m.move) + " ×" + m.count; }).join(", ")]); });
      var od = el("details"); od.appendChild(el("summary", null, "Openings")); od.appendChild(ot.node);
      wrap.appendChild(od);
    }
    if (s.learning.length) {
      var lt = table(["Competitor", "Against", "Games", "First third (95%)", "Last third (95%)", "Change"], [0, 0, 1, 0, 0, 0]);
      s.learning.forEach(function (l) { lt.row([l.key, l.against.join(", ") || "—", l.games, rateText(l.first_third), rateText(l.last_third), l.change]); });
      wrap.appendChild(el("h3", null, "Learning over a series of games"));
      wrap.appendChild(lt.node);
    }
    if (s.exploitation.length) {
      var xt = table(["Competitor", "Opponent", "Opponent's favourite", "Best response", "First third", "Middle third", "Last third"]);
      s.exploitation.forEach(function (x) { xt.row([x.key, x.opponent, brief(x.favourite) + " (" + pct(x.favourite_share) + ")", brief(x.best_response)].concat(x.thirds.map(rateText))); });
      wrap.appendChild(el("h3", null, "Exploiting a weakness"));
      wrap.appendChild(xt.node);
    }
    return wrap;
  }
  // SPEC-019 EXP-011, RPT-022: how each varied setting changed each competitor's results
  function renderExperiment(x) {
    var box = el("section", "card");
    box.appendChild(el("p", "eyebrow", "Experiment"));
    box.appendChild(el("h2", null, x.name));
    box.appendChild(el("p", "muted", x.runs + " runs in " + x.cells + " cells"));
    if (!x.settings.length) box.appendChild(el("p", "muted", "No settings were varied: the tables above are the results."));
    x.settings.forEach(function (s) {
      box.appendChild(el("h3", null, s.setting));
      var t = table(["Value", "World", "Competitor", "Runs", "Rating", "Win rate", "Pass rate", "Cost / run", "Steps"], [false, false, false, true, true, true, true, true, true]);
      s.values.forEach(function (v) {
        if (!v.worlds.length) { t.row([typeof v.value === "string" ? v.value : JSON.stringify(v.value), "—", "no runs", 0, null, null, null, null, null]); return; }
        v.worlds.forEach(function (w) {
          w.competitors.forEach(function (c) {
            t.row([typeof v.value === "string" ? v.value : JSON.stringify(v.value), w.world.name, c.key, c.runs,
              w.solo ? null : ratingText(c.rating, c.provisional), w.solo ? null : rateText(c.score_rate),
              rateText(c.pass_rate), c.cost_mean_usd === null ? "unknown" : money(c.cost_mean_usd),
              c.steps_mean === null ? null : c.steps_mean.toFixed(1)]);
          });
        });
      });
      box.appendChild(t.node);
    });
    return box;
  }
  function renderReport(r) {
    show(byId("run"), false);
    show(byId("report"), true);
    var skipped = byId("report-skipped");
    (r.skipped || []).forEach(function (s) { skipped.appendChild(el("li", "warn", "Skipped " + s.log + ": " + s.reason)); });
    var holder = byId("report-worlds");
    (r.worlds || []).forEach(function (w) { holder.appendChild(renderWorld(w)); });
    (r.experiments || []).forEach(function (x) { holder.appendChild(renderExperiment(x)); });
    if ((r.problems || []).length) {  // SPEC-023 ERR-015
      var box = el("section", "card");
      box.appendChild(el("p", "eyebrow", "Problems"));
      box.appendChild(el("h2", null, "What went wrong, and what to try"));
      var t = table(["Runs", "Code", "What happened", "Try", "First seen"], [true, false, false, false, false]);
      r.problems.forEach(function (g) { t.row([g.count, g.code, g.what, g.fix, g.first]); });
      box.appendChild(t.node);
      holder.appendChild(box);
    }
  }

  // ---------- leaderboard page (SPEC-020 BEN-011, BEN-012) ----------
  function two(x) { return typeof x === "number" ? x.toFixed(2) : "—"; }
  function ivText(iv) { return iv ? two(iv.value) + " (" + two(iv.low) + " to " + two(iv.high) + ")" : "—"; }
  function normText(iv) {
    var t = ivText(iv);
    if (iv && iv.value < 0) t += " · below the baseline";
    if (iv && iv.value > 1) t += " · above the reference";
    return t;
  }
  function replayLink(p) {
    return typeof p === "string" && /^replays\/[A-Za-z0-9_-][A-Za-z0-9_.-]*\/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.html$/.test(p);
  }
  function openHash() {
    var n = location.hash.length > 1 ? document.getElementById(decodeURIComponent(location.hash.slice(1))) : null;
    for (var m = n; m; m = m.parentElement) { if (m.tagName === "DETAILS") m.open = true; }
    if (n) n.scrollIntoView();
  }
  function renderGroup(g, gi) {
    var box = el("section", "card");
    box.appendChild(el("p", "eyebrow", "Benchmark suite"));
    box.appendChild(el("h2", null, g.suite + " " + g.version));
    box.appendChild(el("p", "muted", "Suite hash " + g.sha256.slice(0, 12) + " · " + g.entries.length + " submissions · only submissions of this exact suite version are ranked together"));
    if (g.notes.length) {
      var notes = el("ul", "list notes");
      g.notes.forEach(function (n) { notes.appendChild(el("li", null, n)); });
      box.appendChild(notes);
    }
    var t = table(["#", "Agent", "Score (95%)", "Cost", "Tokens", "Models", "Date"], [1, 0, 0, 1, 1, 0, 0]);
    g.entries.forEach(function (e) {
      var s = e.score ? normText(e.score) + (e.close_to_next ? " ≈" : "") : "partial: " + e.skipped.length + " skipped, no combined score";
      t.row([e.rank === null ? "—" : e.rank, e.agent, s, money(e.cost_usd), e.tokens, e.model_revisions.join(", ") || "—", String(e.created).slice(0, 10)]);
    });
    box.appendChild(el("h3", null, "Ranking"));
    box.appendChild(t.node);
    if (g.entries.some(function (e) { return (e.serving || []).length; })) {  // SPEC-033 SRV-016
      var tsv = table(["Agent", "Engine", "Image", "Model", "GPUs"]);
      g.entries.forEach(function (e) {
        var s = e.serving || [];
        if (!s.length) { tsv.row([e.agent, "—", "—", "—", "—"]); return; }
        s.forEach(function (x) {
          var img = x.image + (x.digest ? " (" + String(x.digest).replace("sha256:", "").slice(0, 12) + ")" : "");
          tsv.row([e.agent, x.engine, img, x.model + (x.revision ? " (" + String(x.revision).slice(0, 12) + ")" : ""), (x.gpus || []).join(", ") || "CPU"]);
        });
      });
      box.appendChild(el("h3", null, "Served by AgentPlay"));
      box.appendChild(tsv.node);
    }
    if (g.tags && g.tags.length) {  // SPEC-032 WEB-012: a score per skill
      var tg = table(["Agent"].concat(g.tags));
      g.entries.forEach(function (e) {
        tg.row([e.agent].concat(g.tags.map(function (name) {
          var x = (e.tags || {})[name];
          return x ? normText(x) : "—";
        })));
      });
      box.appendChild(el("h3", null, "By tag (0 = baseline, 1 = reference)"));
      box.appendChild(tg.node);
    }
    if (g.entries.some(function (e) { return e.actions !== null || (e.browsers || []).length; })) {
      var ta = table(["Agent", "Actions", "Runs at a limit", "Browser"], [0, 1, 1, 0]);
      g.entries.forEach(function (e) {
        var b = (e.browsers || []).map(function (x) {
          return "Chromium " + (x.version || "?") + (x.digest ? " (" + String(x.digest).replace("sha256:", "").slice(0, 12) + ")" : "");
        }).join(", ");
        ta.row([e.agent, e.actions === null ? "—" : e.actions, e.limit_runs === null ? "—" : e.limit_runs, b || "—"]);
      });
      box.appendChild(el("h3", null, "Runs"));
      box.appendChild(ta.node);
    }
    var tt = table(["Agent"].concat(g.tasks));
    g.entries.forEach(function (e, ei) {
      tt.row([e.agent].concat(g.tasks.map(function (id) {
        var x = e.tasks[id];
        if (!x) return "—";
        var a = el("a", null, x.state === "scored" ? normText(x.normalised) : "skipped");
        a.setAttribute("href", "#runs-" + gi + "-" + ei + "-" + id);
        return a;
      })));
    });
    box.appendChild(el("h3", null, "Tasks (0 = baseline, 1 = reference)"));
    box.appendChild(tt.node);
    g.entries.forEach(function (e, ei) {
      var d = el("details");
      d.appendChild(el("summary", null, "Runs of " + e.agent));
      g.tasks.forEach(function (id) {
        var x = e.tasks[id];
        if (!x) return;
        var p = el("p");
        p.id = "runs-" + gi + "-" + ei + "-" + id;
        p.appendChild(el("strong", null, id + ": "));
        if (x.state === "scored") p.appendChild(document.createTextNode("raw " + ivText(x.raw) + " · "));
        else p.appendChild(document.createTextNode("skipped: " + (x.reason || "") + " "));
        x.runs.forEach(function (r) {
          if (!replayLink(r.page)) return;
          var a = el("a", null, "seed " + r.seed + " (" + r.value + ")");
          a.setAttribute("href", r.page);
          p.appendChild(a);
          p.appendChild(document.createTextNode(" "));
        });
        d.appendChild(p);
      });
      box.appendChild(d);
    });
    return box;
  }
  function renderLeaderboard(b) {
    show(byId("run"), false);
    show(byId("board-page"), true);
    var holder = byId("board-groups");
    (b.groups || []).forEach(function (g, gi) { holder.appendChild(renderGroup(g, gi)); });
    window.addEventListener("hashchange", openHash);
    openHash();
  }

  // ---------- start ----------
  var board = data("agentplay-board");
  if (board) { renderLeaderboard(board); return; }
  var report = data("agentplay-report");
  if (report) { renderReport(report); return; }
  var summary = data("agentplay-summary");
  if (summary) { renderSummary(summary, false); return; }
  wire();
  show(byId("run"), true);
  (data("agentplay-log") || []).forEach(function (e) { model.add(e); });
  renderHeader();
  renderFrame();
  if (mode.live) { renderLive(); startLive(); }
  else { openFromHash(); window.addEventListener("hashchange", openFromHash); }
})();
