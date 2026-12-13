// SPDX-License-Identifier: MIT
// A world server for AgentPlay in Node.js, with no dependencies (SPEC-034 protocol 1).
//
// Race to the target: players a and b take turns adding 1, 2 or 3 to a running total, and
// whoever brings it to the target wins. The seed sets the target, so a seed always plays the
// same game.
//
//   node server.js                         serves on AGENTPLAY_PORT (default 8765)
//   agentplaykit test scenario.yaml        checks it against the protocol
//   agentplaykit play scenario.yaml

"use strict";
const http = require("http");
const crypto = require("crypto");

class Game {
  constructor(seed, config) {
    this.target = Number.isInteger(config.target) ? config.target : 15 + (seed % 7);
    this.total = 0;
    this.players = ["a", "b"];
    this.turn = 0; // grows by one for each accepted move
    this.forfeited = null;
  }
  describe() {
    return {
      name: "race-to-target",
      version: "1",
      rules: `Take turns adding 1, 2 or 3. Whoever reaches ${this.target} wins.`,
      simultaneous: false,
    };
  }
  done() { return this.forfeited !== null || this.total >= this.target; }
  toAct() { return this.done() ? [] : [this.players[this.turn % 2]]; }
  observe(agent) { return { total: this.total, target: this.target, you: agent }; }
  actions() { return [1, 2, 3].filter((n) => this.total + n <= this.target); }
  result(ok, error) { return { ok, error, done: this.done(), rewards: {}, info: {} }; }
  step(agent, action, turn) {
    if (turn !== this.turn) return this.result(false, `stale step: the turn is ${this.turn}`);
    if (!this.toAct().includes(agent)) return this.result(false, `it is not ${agent}'s turn`);
    if (!this.actions().includes(action)) {
      return this.result(false, `${JSON.stringify(action)} is not legal; legal: ${this.actions()}`);
    }
    this.total += action;
    this.turn += 1;
    return this.result(true, null);
  }
  outcome() {
    const winners = this.forfeited !== null
      ? this.players.filter((p) => p !== this.forfeited)
      : [this.players[(this.turn - 1) % 2]];
    const scores = {};
    for (const p of this.players) scores[p] = winners.includes(p) ? 1 : 0;
    return { winners, scores };
  }
  state() {
    return { turn: this.turn, done: this.done(), to_act: this.toAct(),
             outcome: this.done() ? this.outcome() : null };
  }
}

const sessions = new Map();

function send(res, status, body) {
  const data = Buffer.from(JSON.stringify(body));
  res.writeHead(status, { "Content-Type": "application/json", "Content-Length": data.length });
  res.end(data);
}

const server = http.createServer((req, res) => {
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    let body = {};
    try { body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : {}; }
    catch (e) { return send(res, 400, { error: "the body is not JSON" }); }
    const url = new URL(req.url, "http://localhost");
    const parts = url.pathname.split("/").filter(Boolean);
    if (req.method === "GET" && parts.join("/") === "agentplay") {
      return send(res, 200, { protocol: 1, name: "race-to-target", version: "1" });
    }
    if (req.method === "POST" && parts.join("/") === "sessions") {
      const game = new Game(Number(body.seed) || 0, body.config || {});
      const id = crypto.randomBytes(6).toString("hex");
      sessions.set(id, game);
      return send(res, 200, { session: id, describe: game.describe(), agents: game.players,
                              state: game.state() });
    }
    const game = parts[0] === "sessions" ? sessions.get(parts[1]) : undefined;
    if (!game) return send(res, 404, { error: "no such session" });
    const rest = parts.slice(2).join("/");
    if (req.method === "DELETE" && rest === "") { sessions.delete(parts[1]); return send(res, 200, {}); }
    if (req.method === "GET" && rest === "observe") {
      const agent = url.searchParams.get("agent") || "";
      return send(res, 200, { turn: game.turn, observation: game.observe(agent),
                              actions: game.actions() });
    }
    if (req.method === "POST" && rest === "step") {
      const result = game.step(body.agent, body.action, body.turn);
      return send(res, 200, { result, state: game.state() });
    }
    if (req.method === "POST" && rest === "forfeit") {
      game.forfeited = body.agent;
      game.turn += 1;
      return send(res, 200, { outcome: game.outcome() });
    }
    return send(res, 404, { error: "unknown request" });
  });
});

server.listen(Number(process.env.AGENTPLAY_PORT || 8765), "127.0.0.1");
