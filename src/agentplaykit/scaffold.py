# SPDX-License-Identifier: MIT
"""`agentplaykit new world|agent|wrapper <name>`: working starters (SPEC-018 SCF-001..006).

Every starter is a folder with a code file, a scenario that runs it with no key, and a pytest
test. Templates use __NAME__ (the name as given), __IDENT__ (a Python-friendly name) and
__CLASS__ (the class name).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
KINDS = ("world", "agent", "wrapper", "workspace", "browser")
SPDX = "# SPDX-License-Identifier: MIT\n"


class ScaffoldError(ValueError):
    """A problem with the request, with the fix to show."""

    def __init__(self, what: str, fix: str) -> None:
        super().__init__(f"{what} -> {fix}")
        self.what, self.fix = what, fix


WORLD = '''"""__CLASS__: a starter world made by `agentplaykit new world __NAME__`.

Each player picks a number from 1 to 5 on its turn; after 3 rounds the highest total wins.
Change it into your own world: what each agent sees (observe), which moves are legal (legal),
and what a move does (play). Guide: https://agentplay.itejas.dev/guides/world-helpers/
"""

from typing import Any, Dict, List, Optional

from agentplaykit.worlds import ChoiceMoves, TurnBased


class __CLASS__(TurnBased, ChoiceMoves):
    name = "__NAME__"
    version = "1"
    players = ["a", "b"]  # the agents' ids; a scenario lists one agent per id
    rounds = 3  # moves per player; config `rounds` overrides it
    rules = "Pick a number from 1 to 5 on each turn. After 3 rounds, the highest total wins."

    def setup(self, seed: int) -> None:
        # Per-game state. self.rng is seeded from the run's seed, so games repeat exactly.
        self.totals = {a: 0 for a in self.agents()}

    def legal(self, agent: str) -> List[Any]:
        # The moves this agent may make now. "3" and 3.0 are accepted as 3.
        return [1, 2, 3, 4, 5]

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        # What a legal move does. Return a dict to add details to the log; call
        # self.finish([winners]) to end the game early.
        self.totals[agent] += move
        return None

    def observe(self, agent: str) -> Dict[str, Any]:
        # What this agent sees on its turn: plain data (numbers, text, lists, dicts).
        return {
            "your_total": self.totals[agent],
            "totals": dict(self.totals),
            "your_moves_left": self.moves_left(agent),
        }

    def outcome(self) -> Dict[str, Any]:
        best = max(self.totals.values())
        winners = [a for a, total in self.totals.items() if total == best]
        if len(winners) == len(self.agents()):
            winners = []  # everyone tied: a draw
        return {"winners": winners, "scores": {a: t / 15 for a, t in self.totals.items()}}
'''

WORLD_SCENARIO = """# Made by `agentplaykit new world __NAME__`.
# Run it:          agentplaykit play scenario.yaml
# Many games:      agentplaykit play scenario.yaml --runs 20
agentplay: 1
name: __NAME__
seed: 1
world: {use: __IDENT___world.py:__CLASS__}
agents:
  - {id: a, use: scripted/random}
  - {id: b, use: scripted/random}
  # Try a model instead, for example:
  # - {id: b, use: ollama, config: {model: "qwen2.5:3b"}, wrap: [format_hints]}
log: {path: runs/__NAME__.jsonl}
"""

WORLD_TEST = '''"""Tests for __IDENT___world.py. Run them with: pytest"""

from pathlib import Path

from __IDENT___world import __CLASS__

from agentplaykit.testkit import check_world, run_with_sloppy_models


def test_the_world_follows_the_rules():
    failed = [str(c) for c in check_world(__CLASS__, seeds=3) if not c.ok]
    assert failed == []


def test_small_model_mistakes_do_not_break_it():
    for result in run_with_sloppy_models(__CLASS__, seeds=3):
        assert result.failed == 0, result
        assert result.forfeits == 0, result
        assert result.unhelpful == [], result  # every error says what a valid move is


def test_the_scenario_is_valid():
    from agentplaykit.scenario import check_scenario

    assert check_scenario(Path(__file__).parent / "scenario.yaml") == []
'''

AGENT = '''"""__CLASS__: a starter agent made by `agentplaykit new agent __NAME__`.

It takes the centre in tic-tac-toe when it can, and otherwise plays a random legal move. Change
`act` into your own strategy, or call a model there. Guide:
https://agentplay.itejas.dev/tutorials/write-an-agent/
"""

import random
from typing import Any, Dict

from agentplaykit.core import Agent


class __CLASS__(Agent):
    kind = "__NAME__"

    def reset(self, seed: int, agent_id: str) -> None:
        # Called before every game. Use the seed for randomness, so games repeat exactly.
        self.rng = random.Random(seed)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        # `request` has: observation, actions (the legal moves, or a JSON Schema), rules,
        # inbox (messages to you), notes, limits and last_error.
        actions = request["actions"]
        if not isinstance(actions, list) or not actions:
            return {"action": "pass"}
        move = 4 if 4 in actions else self.rng.choice(actions)
        return {
            "action": move,
            "reasoning": "the centre is the strongest square",
            "say": [{"to": "*", "text": "Your move."}],
        }
'''

AGENT_SCENARIO = """# Made by `agentplaykit new agent __NAME__`.
# Run it:          agentplaykit play scenario.yaml --live
agentplay: 1
name: __NAME__
seed: 1
world: {use: tic-tac-toe}
agents:
  - {id: x, use: __IDENT___agent.py:__CLASS__}
  - {id: o, use: scripted/random}
log: {path: runs/__NAME__.jsonl}
"""

AGENT_TEST = '''"""Tests for __IDENT___agent.py. Run them with: pytest"""

from pathlib import Path

from __IDENT___agent import __CLASS__

from agentplaykit.agents.scripted import RandomAgent
from agentplaykit.core import run_episode
from agentplaykit.envs.tic_tac_toe import TicTacToe
from agentplaykit.testkit import check_agent


def test_the_agent_follows_the_rules():
    failed = [str(c) for c in check_agent(__CLASS__, TicTacToe, seeds=3) if not c.ok]
    assert failed == []


def test_it_finishes_a_game(tmp_path: Path):
    result = run_episode(
        TicTacToe(), {"x": __CLASS__(), "o": RandomAgent()}, seed=1, log_path=tmp_path / "r.jsonl"
    )
    assert result.reason == "finished"
'''

WRAPPER = '''"""__CLASS__: a starter wrapper made by `agentplaykit new wrapper __NAME__`.

A wrapper adds behaviour to any agent. This one adds a line of text to every turn. Change
`before` (what the agent sees) and `after` (what it sends back). Guide:
https://agentplay.itejas.dev/guides/wrappers/
"""

from typing import Any, Dict

from agentplaykit.core import Wrapper


class __CLASS__(Wrapper):
    name = "__NAME__"

    def before(self, request: Dict[str, Any]) -> Dict[str, Any]:
        # May change observation, rules, notes, inbox and last_error.
        text = self.config.get("text", "Think about your opponent's next move before you play.")
        request["notes"] = [*request["notes"], text]
        return request

    def after(self, request: Dict[str, Any], reply: Dict[str, Any]) -> Dict[str, Any]:
        # May change action, say and reasoning; keep reply["usage"].
        return reply
'''

WRAPPER_SCENARIO = """# Made by `agentplaykit new wrapper __NAME__`.
# Run it:          agentplaykit play scenario.yaml --live
agentplay: 1
name: __NAME__
seed: 1
world: {use: tic-tac-toe}
agents:
  - id: x
    use: scripted/random
    wrap: [{"__IDENT___wrapper.py:__CLASS__": {text: "Take the centre if you can."}}]
  - {id: o, use: scripted/minimax}
log: {path: runs/__NAME__.jsonl}
"""

WRAPPER_TEST = '''"""Tests for __IDENT___wrapper.py. Run them with: pytest"""

import dataclasses
from pathlib import Path

from agentplaykit.core import read_log
from agentplaykit.scenario import load_scenario, run_scenario

HERE = Path(__file__).parent


def test_the_agent_sees_the_wrapper_text(tmp_path: Path):
    scenario = load_scenario(HERE / "scenario.yaml")
    scenario = dataclasses.replace(scenario, log_path=str(tmp_path / "run.jsonl"))
    result = run_scenario(scenario)
    seen = [
        e["seen"]
        for e in read_log(result.log_path).events
        if e["type"] == "observation" and e["agent"] == "x"
    ]
    assert seen and all("Take the centre if you can." in s["notes"] for s in seen)
'''

FILES: Dict[str, Dict[str, str]] = {
    "world": {
        "__IDENT___world.py": WORLD,
        "scenario.yaml": WORLD_SCENARIO,
        "test___IDENT__.py": WORLD_TEST,
    },
    "agent": {
        "__IDENT___agent.py": AGENT,
        "scenario.yaml": AGENT_SCENARIO,
        "test___IDENT__.py": AGENT_TEST,
    },
    "wrapper": {
        "__IDENT___wrapper.py": WRAPPER,
        "scenario.yaml": WRAPPER_SCENARIO,
        "test___IDENT__.py": WRAPPER_TEST,
    },
}


# ---- world files: no code (SPEC-029 NCW-014) ----

FILE_KINDS = ("matrix", "quiz", "conversation")

MATRIX_FILE = """# __NAME__: a world without code.
# Made by `agentplaykit new world __NAME__ --kind matrix`.
# Every player picks a move at the same time; the payoff table says what each one gets.
# Guide: https://agentplay.itejas.dev/guides/worlds-without-code/
# Check it:  agentplaykit check __NAME__.yaml
agentplay_world: 1
name: __NAME__
kind: matrix
version: "1"                 # change it when you change the rules, so reports keep them apart
rules: >
  You and another player each choose to share or keep, at the same time, for 5 rounds.
  If you both share, you each get 3. If you both keep, you each get 1. If one shares and
  the other keeps, the one who keeps gets 5 and the other 0. Your score is your total.
players: [a, b]              # one agent per player in the scenario, with the same IDs
moves: [share, keep]         # or a map from player to its own list of moves
payoffs:                     # every combination, moves in player order joined by /
  share/share: [3, 3]        # [payoff of a, payoff of b]
  share/keep: [0, 5]
  keep/share: [5, 0]
  keep/keep: [1, 1]
rounds: 5                    # default 1
show_history: true           # players see past rounds (default true)
"""

QUIZ_FILE = """# __NAME__: a world without code.
# Made by `agentplaykit new world __NAME__ --kind quiz`.
# Every player answers every question; right answers score points.
# Guide: https://agentplay.itejas.dev/guides/worlds-without-code/
# Check it:  agentplaykit check __NAME__.yaml
agentplay_world: 1
name: __NAME__
kind: quiz
version: "1"
rules: Answer each question with the answer only, as short as possible.
players: 2                   # or a list of IDs, such as [model]
questions:                   # or questions_file: questions.csv (columns question, answer, ...)
  - question: What is the capital of France?
    answer: Paris
  - question: What is 12 times 12?
    answer: 144
    type: number             # matched as a number, within tolerance (default 0)
  - question: Which planet is known as the red planet?
    answer: Mars
    choices: [Venus, Mars, Jupiter]   # with choices, the player picks one
  - question: Name a primary colour.
    answer: red
    accept: [blue, yellow]   # more answers that count as right
    points: 2                # default 1
shuffle: true                # ask in a random order, from the seed (default true)
feedback: false              # tell players whether each past answer was right (default false)
"""

CONVERSATION_FILE = """# __NAME__: a world without code.
# Made by `agentplaykit new world __NAME__ --kind conversation`.
# Players take turns sending messages, then each makes a final choice at the same time.
# Guide: https://agentplay.itejas.dev/guides/worlds-without-code/
# Check it:  agentplaykit check __NAME__.yaml
agentplay_world: 1
name: __NAME__
kind: conversation
version: "1"
rules: >
  A seller and a buyer talk about a used bike for three turns each, then each decides at the
  same time whether to make the deal.
players: [seller, buyer]     # they speak in this order
roles:
  seller:
    public: You are selling a used bike.          # every player is told this
    brief: You would accept 150 or more. Ask for 200.   # only the seller sees this
  buyer:
    public: You want to buy a used bike.
    brief: You can pay up to 180. Try to pay less.
turns: 3                     # messages per player (default 4)
max_chars: 400               # longest message (default 600)
final:                       # leave out final to have a judge score the conversation
  moves: [deal, no deal]
  payoffs:
    deal/deal: [1, 1]
    deal/no deal: [0, 0]
    no deal/deal: [0, 0]
    no deal/no deal: [0, 0]
"""

FILE_SCENARIO = """# Made by `agentplaykit new world __NAME__ --kind __KIND__`.
# Plays __NAME__.yaml with scripted agents, free and with no key.
# Put a model in place of an agent, for example
#   - {id: __FIRST__, use: ollama, config: {model: "qwen2.5:7b"}}
# Run it:          agentplaykit play scenario.yaml --live
# Play it yourself: agentplaykit play scenario.yaml --human __FIRST__
agentplay: 1
name: __NAME__
seed: 1
world: {use: __NAME__.yaml}  # add config: {rounds: 10} to change a field for this scenario
agents:
__AGENTS__
log: {path: runs/__NAME__.jsonl}
"""

FILE_AGENTS = {
    "matrix": [
        "  - {id: a, use: scripted/random}",
        "  - {id: b, use: scripted/biased, config: {favourite: keep}}",
    ],
    "quiz": [
        '  - {id: p1, use: scripted/lines, config: {lines: [Paris, "144", Mars, red]}}',
        "  - {id: p2, use: scripted/lines, config: {lines: [I do not know]}}",
    ],
    "conversation": [
        '  - {id: seller, use: scripted/lines, config: {lines: ["200, and it is a bargain.",'
        ' "180 is my last offer.", "Deal at 170."]}}',
        '  - {id: buyer, use: scripted/lines, config: {lines: ["Would you take 140?",'
        ' "How about 160?", "170 works for me."]}}',
    ],
}

FILE_TEMPLATES = {"matrix": MATRIX_FILE, "quiz": QUIZ_FILE, "conversation": CONVERSATION_FILE}


WORKSPACE_SCENARIO = """# Made by `agentplaykit new workspace __NAME__` (SPEC-030).
# Agents share one isolated computer and work on a task; checks they never see decide the result.
# Check it:  agentplaykit check scenario.yaml
# Play it:   agentplaykit play scenario.yaml        (needs Docker or Podman)
# Watch it:  agentplaykit view runs/__NAME__-1.jsonl
agentplay: 1
name: __NAME__
seed: 1
world:
  use: workspace
  config:
    # What the members must achieve. Anything a computer can do: write code, analyse data,
    # write a report. Be as precise as you would be with a person.
    task: >
      Build a calculator web page in index.html: two number fields with ids a and b, a button
      with id go, and an element with id out that shows their sum when the button is pressed.
      Put the script in app.js.

    # One entry per agent of the scenario, with the same IDs. Everyone sees every role; each
    # member sees only its own brief. Leave out `members` to make every agent a plain member.
    members:
      builder: {role: writes the page, brief: Write index.html and app.js.}
      tester: {role: tests the page, brief: Read the files and fix what is wrong.}

    mode: together            # together: one shared /work, taking turns; apart: one copy each
    turns: {rounds: 4, actions: 5}

    # The computer. The defaults are the safest: no network, members are not root.
    image: python:3.12-slim   # any image with sh, tar, timeout and realpath
    network: off              # off, setup (online for the setup commands only) or on
    # setup: ["pip install pandas"]        # run as root before anyone starts (needs network: setup)
    # start: [{name: web, run: "python -m http.server 8000", ready: "test -f /tmp/up"}]
    # root: false             # true lets members install software themselves
    # ports: [8000]           # watch a server on http://127.0.0.1:8000/ (needs network: on)
    # keep: false             # true keeps the workspace after the run: agentplaykit workspace list

    # Decide the result after the work ends, in a fresh container the members never saw.
    checks:
      - name: the files exist                 # a command: passes when it exits 0
        run: test -f index.html && test -f app.js
      - name: it adds 2 and 3                 # a headless browser clicks through the page
        browser:                              # (the first one downloads a browser image)
          open: index.html
          steps: [{fill: "#a", text: "2"}, {fill: "#b", text: "3"}, {click: "#go"}]
          expect: {text: {selector: "#out", equals: "5"}, no_errors: true}
      - name: easy to use                     # a question for the judge evaluator below
        judge: Would a person find this calculator easy to use?

    # Files to keep next to the log, in runs/__NAME__-1-files/; the replay page previews them.
    outputs: ["*.html", "*.js", "*.css"]

agents:
  # Scripted stand-ins that do the task, so the starter runs with no key. Put models in their
  # place, for example {id: builder, use: ollama, config: {model: "qwen2.5:7b"}}.
  - id: builder
    use: scripted/shell
    config:
      actions:
        - tool: write_file
          path: index.html
          content: |
            <!doctype html>
            <title>Calculator</title>
            <input id="a" type="number"> + <input id="b" type="number">
            <button id="go">=</button> <span id="out"></span>
            <script src="app.js"></script>
        - tool: write_file
          path: app.js
          content: |
            document.getElementById("go").onclick = function () {
              var a = Number(document.getElementById("a").value);
              var b = Number(document.getElementById("b").value);
              document.getElementById("out").textContent = a + b;
            };
        - {tool: pass}
  - id: tester
    use: scripted/shell
    config:
      actions:
        - {tool: run, command: "ls -la && cat index.html app.js"}
        - {tool: done}

# evaluators:                 # answers the judge check above; needs a model
#   - use: judge
#     config: {agent: {use: ollama, config: {model: "qwen2.5:7b"}}}
"""


FILES["workspace"] = {"scenario.yaml": WORKSPACE_SCENARIO}  # SPEC-030 WSP-022

HTTP_SERVER = '"""__NAME__: a world server for AgentPlay (SPEC-034 protocol 1), standard library only.\n\nRace to the target: two players, a and b, take turns adding 1, 2 or 3 to a running total.\nWhoever brings the total to the target wins. The seed sets the target, so every game of a seed\nis the same. Change the rules in Game below; the HTTP part speaks the protocol for you.\n\n    python server.py                 serves on the port in AGENTPLAY_PORT (default 8765)\n    agentplaykit test scenario.yaml  checks it against the protocol\n"""\n\nimport json\nimport os\nimport socketserver\nimport threading\nimport uuid\nfrom http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\nfrom urllib.parse import parse_qs, urlparse\n\n\nclass Game:\n    """The rules. Everything here is plain data (numbers, strings, lists, dicts)."""\n\n    def __init__(self, seed, config):\n        self.target = int(config.get("target", 15 + seed % 7))\n        self.total = 0\n        self.players = ["a", "b"]\n        self.turn = 0  # grows by one for each accepted move\n\n    def describe(self):\n        return {\n            "name": "__NAME__",\n            "version": "1",\n            "rules": f"Take turns adding 1, 2 or 3. Whoever reaches {self.target} wins.",\n            "simultaneous": False,\n        }\n\n    def done(self):\n        return self.total >= self.target\n\n    def to_act(self):\n        return [] if self.done() else [self.players[self.turn % 2]]\n\n    def observe(self, agent):\n        return {"total": self.total, "target": self.target, "you": agent}\n\n    def actions(self, agent):\n        return [n for n in (1, 2, 3) if self.total + n <= self.target]\n\n    def step(self, agent, action):\n        if agent not in self.to_act():\n            return self.result(False, f"it is not {agent}\'s turn")\n        if action not in self.actions(agent):\n            return self.result(False, f"{action!r} is not legal; legal: {self.actions(agent)}")\n        self.total += action\n        self.turn += 1\n        return self.result(True, None)\n\n    def result(self, ok, error):\n        return {"ok": ok, "error": error, "done": self.done(), "rewards": {}, "info": {}}\n\n    def outcome(self, forfeit=None):\n        if forfeit is not None:\n            winners = [p for p in self.players if p != forfeit]\n        else:  # the player who made the last move reached the target\n            winners = [self.players[(self.turn - 1) % 2]]\n        return {"winners": winners, "scores": {p: float(p in winners) for p in self.players}}\n\n    def state(self, forfeit=None):\n        done = self.done() or forfeit is not None\n        return {\n            "turn": self.turn,\n            "done": done,\n            "to_act": [] if done else self.to_act(),\n            "outcome": self.outcome(forfeit) if done else None,\n        }\n\n\nSESSIONS = {}\nLOCK = threading.Lock()\n\n\nclass Handler(BaseHTTPRequestHandler):\n    def send(self, status, body):\n        data = json.dumps(body).encode()\n        self.send_response(status)\n        self.send_header("Content-Type", "application/json")\n        self.send_header("Content-Length", str(len(data)))\n        self.end_headers()\n        self.wfile.write(data)\n\n    def body(self):\n        length = int(self.headers.get("Content-Length") or 0)\n        return json.loads(self.rfile.read(length) or b"{}")\n\n    def session(self, parts):\n        entry = SESSIONS.get(parts[1]) if len(parts) > 1 else None\n        if entry is None:\n            self.send(404, {"error": "no such session"})\n        return entry\n\n    def do_GET(self):\n        url = urlparse(self.path)\n        parts = [p for p in url.path.split("/") if p]\n        if parts == ["agentplay"]:\n            return self.send(200, {"protocol": 1, "name": "__NAME__", "version": "1"})\n        if len(parts) == 3 and parts[0] == "sessions" and parts[2] == "observe":\n            entry = self.session(parts)\n            if entry is None:\n                return None\n            agent = (parse_qs(url.query).get("agent") or [""])[0]\n            game = entry["game"]\n            return self.send(\n                200,\n                {"turn": game.turn, "observation": game.observe(agent), "actions": game.actions(agent)},\n            )\n        return self.send(404, {"error": "unknown request"})\n\n    def do_POST(self):\n        parts = [p for p in urlparse(self.path).path.split("/") if p]\n        body = self.body()\n        if parts == ["sessions"]:\n            game = Game(int(body.get("seed", 0)), body.get("config") or {})\n            sid = uuid.uuid4().hex[:12]\n            with LOCK:\n                SESSIONS[sid] = {"game": game, "forfeit": None}\n            return self.send(\n                200,\n                {"session": sid, "describe": game.describe(), "agents": game.players,\n                 "state": game.state()},\n            )\n        entry = self.session(parts)\n        if entry is None:\n            return None\n        game = entry["game"]\n        if parts[2:] == ["step"]:\n            if body.get("turn") != game.turn:  # a stale or repeated request changes nothing\n                result = game.result(False, f"stale step: the turn is {game.turn}")\n            else:\n                result = game.step(body.get("agent"), body.get("action"))\n            return self.send(200, {"result": result, "state": game.state(entry["forfeit"])})\n        if parts[2:] == ["forfeit"]:\n            entry["forfeit"] = body.get("agent")\n            return self.send(200, {"outcome": game.outcome(entry["forfeit"])})\n        return self.send(404, {"error": "unknown request"})\n\n    def do_DELETE(self):\n        parts = [p for p in urlparse(self.path).path.split("/") if p]\n        with LOCK:\n            SESSIONS.pop(parts[1] if len(parts) > 1 else "", None)\n        self.send(200, {})\n\n    def log_message(self, *args):\n        pass\n\n\nclass Server(ThreadingHTTPServer):\n    daemon_threads = True\n\n    def server_bind(self):  # skip http.server\'s reverse DNS lookup, which can stall for long\n        socketserver.TCPServer.server_bind(self)\n        self.server_name, self.server_port = self.server_address[:2]\n\n\nif __name__ == "__main__":\n    port = int(os.environ.get("AGENTPLAY_PORT", "8765"))\n    Server(("127.0.0.1", port), Handler).serve_forever()\n'  # noqa: E501
HTTP_SCENARIO = "# A game whose rules run in server.py. AgentPlay starts the server, plays, and stops it.\n#   agentplaykit test scenario.yaml     checks the server against the protocol\n#   agentplaykit play scenario.yaml\nagentplay: 1\nname: __NAME__\nworld:\n  use: http\n  config:\n    start: [python, server.py]   # the server reads its port from AGENTPLAY_PORT\n    files: [server.py]           # recorded by SHA-256 in the run log\nagents:\n  - {id: a, use: scripted/random}\n  - {id: b, use: scripted/random}\nlog: {path: runs/__NAME__-1.jsonl}\n"  # noqa: E501


BROWSER_SCENARIO = """# Made by `agentplaykit new browser __NAME__` (SPEC-031).
# Agents use a real headless browser on a task; checks they never see decide the result.
# Check it:  agentplaykit check scenario.yaml
# Play it:   agentplaykit play scenario.yaml        (needs Docker or Podman)
# Watch it:  agentplaykit view runs/__NAME__-1.jsonl  (every action, with its screenshot)
agentplay: 1
name: __NAME__
seed: 1
world:
  use: browser
  config:
    # What the members must do. Anything a person does in a browser: test a site and report
    # bugs, fill in a form, find a fact.
    task: >
      The site at http://localhost:8000/ sells tea. Find the price of green tea and give it
      with answer. Report anything that looks broken with report. Then say done.

    # The site. `files` is served on http://localhost:8000/ inside the container, offline.
    # A site with its own server uses `start` instead (see the guide).
    site:
      files: site/
      # port: 8000
      # setup: ["pip install flask"]          # as root before anyone starts (network: setup)
      # start: [{name: app, run: "python3 app.py", ready: "python3 -c 'import urllib.request; urllib.request.urlopen(\\"http://127.0.0.1:8000/\\")'"}]

    # Which sites the browser can reach. The safest is the default: only the local site.
    network: off              # off, setup, allow (only the hosts in allow) or on (any site)
    # allow: [docs.python.org, "*.wikipedia.org"]
    # read_only: true         # real sites only take GET requests: no posting, buying, signing up

    mode: apart               # apart: each agent its own browser and site; together: one shared
    turns: {rounds: 10, actions: 5}

    # Decide the result after the work ends; the members never see these.
    checks:
      - name: right price                       # the member's answer
        answer: {contains: "4.50"}
      - name: found the broken link             # the problems the member reported
        findings:
          - {name: broken link, match: "link|404|not found|broken"}
      - name: the shop still opens              # what a page shows, in the member's browser
        page:
          open: http://localhost:8000/
          expect: {title: "Tea shop"}
      - name: the site is still there           # a command in the site's container
        run: test -f /work/index.html
      - name: clear answer                      # a question for the judge evaluator below
        judge: Did the member give the price clearly, with its currency?

    evidence: {screenshots: every}           # every, findings, end or none

agents:
  # A scripted stand-in that does the task, so the starter runs with no key. Put a model in
  # its place, for example {id: agent, use: ollama, config: {model: "qwen2.5:7b"}}.
  - id: agent
    use: scripted/shell
    config:
      actions:
        - {tool: click, target: "text=Our teas"}
        - {tool: answer, text: "Green tea costs $4.50"}
        - {tool: click, target: "text=Contact us"}
        - {tool: report, title: "The contact link is broken", details: "It leads to a 404 page."}
        - {tool: done}

# evaluators:                 # answers the judge check above; needs a model
#   - use: judge
#     config: {agent: {use: ollama, config: {model: "qwen2.5:7b"}}}
"""

BROWSER_INDEX = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Tea shop</title></head>
<body>
  <h1>Tea shop</h1>
  <p>Fresh tea, sent anywhere.</p>
  <p><a href="teas.html">Our teas</a> · <a href="contact.html">Contact us</a></p>
</body>
</html>
"""

BROWSER_TEAS = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Our teas</title></head>
<body>
  <h1>Our teas</h1>
  <table>
    <tr><th>Tea</th><th>Price</th></tr>
    <tr><td>Black tea</td><td>$3.90</td></tr>
    <tr><td>Green tea</td><td>$4.50</td></tr>
    <tr><td>Mint tea</td><td>$3.20</td></tr>
  </table>
  <p><a href="index.html">Back</a></p>
</body>
</html>
"""

FILES["browser"] = {  # SPEC-031 BRW-023; contact.html is missing on purpose: a broken link
    "scenario.yaml": BROWSER_SCENARIO,
    "site/index.html": BROWSER_INDEX,
    "site/teas.html": BROWSER_TEAS,
}


def in_this_repository(folder: Path) -> bool:
    """True inside the AgentPlay repository itself, where Python files need the SPDX line."""
    for parent in [folder, *folder.parents]:
        if (parent / "scripts" / "check_spdx.py").is_file() and (
            parent / "src" / "agentplaykit"
        ).is_dir():
            return True
    return False


def names(name: str) -> Dict[str, str]:
    if not NAME_RE.match(name):
        raise ScaffoldError(
            f'"{name}" is not a valid name',
            "use lowercase letters, digits, - and _, starting with a letter, such as auction",
        )
    ident = name.replace("-", "_")
    cls = "".join(part.capitalize() for part in re.split(r"[-_]", name) if part)
    return {"__NAME__": name, "__IDENT__": ident, "__CLASS__": cls}


def new(
    kind: str,
    name: str,
    folder: Optional[Path] = None,
    world_kind: Optional[str] = None,
    http: bool = False,
) -> List[Path]:
    """Write a starter and return the files written (SCF-001..005). With `world_kind`, a world
    file of that kind and its scenario, with no code (SCF-001, SPEC-029 NCW-014)."""
    if kind not in KINDS:
        raise ScaffoldError(f'unknown starter "{kind}"', f"use one of {', '.join(KINDS)}")
    if world_kind is not None and kind != "world":
        raise ScaffoldError(
            "--kind is only for worlds", f"agentplaykit new world {name} --kind ..."
        )
    if world_kind is not None and world_kind not in FILE_KINDS:
        raise ScaffoldError(
            f'unknown world kind "{world_kind}"', f"use one of {', '.join(FILE_KINDS)}"
        )
    if http and (kind != "world" or world_kind is not None):
        raise ScaffoldError("--http is only for worlds", f"agentplaykit new world {name} --http")
    values = names(name)
    target = Path(folder) if folder is not None else Path(name)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ScaffoldError(
            f"{target} already exists and is not empty", "choose another name or --dir"
        )
    files = FILES[kind]
    if http:  # SPEC-034 HTW-021: a world server and its scenario
        files = {"server.py": HTTP_SERVER, "scenario.yaml": HTTP_SCENARIO}
    if world_kind is not None:
        agents = FILE_AGENTS[world_kind]
        first = agents[0].split("id: ", 1)[1].split(",", 1)[0]
        scenario = FILE_SCENARIO.replace("__AGENTS__", "\n".join(agents))
        scenario = scenario.replace("__KIND__", world_kind).replace("__FIRST__", first)
        files = {"__NAME__.yaml": FILE_TEMPLATES[world_kind], "scenario.yaml": scenario}
    plan = []
    for template_name, template in files.items():
        filename = template_name
        text = template
        for key, value in values.items():
            filename = filename.replace(key, value)
            text = text.replace(key, value)
        plan.append((target / filename, text))
    spdx = in_this_repository(target.resolve())
    target.mkdir(parents=True, exist_ok=True)
    for path, text in plan:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".py" and spdx:
            text = SPDX + text
        path.write_text(text, encoding="utf-8")
    return [path for path, _ in plan]


__all__ = ["FILE_KINDS", "KINDS", "ScaffoldError", "new"]
