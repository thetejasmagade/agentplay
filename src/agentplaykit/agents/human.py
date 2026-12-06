# SPDX-License-Identifier: MIT
"""The `human` agent (SPEC-027): a person takes a seat in any world.

In the terminal it draws the observation, lists the legal moves and reads a move from the
keyboard. In the browser (`play --human --live`) it hands its pending turn to the live server
through the `DESK` below and waits for the page to send a move. Either way the person sees only
what the request holds (HUM-002), and input that is not a legal move never reaches the world
(HUM-003).
"""

from __future__ import annotations

import json
import re
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from agentplaykit.agents.config import ConfigError
from agentplaykit.agents.prompting import parse_text_reply
from agentplaykit.core import Agent, AgentError
from agentplaykit.core.agent import Resigned

SHOWN = 40  # HUM-006: at most this many legal moves listed at once
WHITE = "♔♕♖♗♘♙"  # king, queen, rook, bishop, knight, pawn
BLACK = "♚♛♜♝♞♟"
LETTERS = dict(zip(WHITE + BLACK, "KQRBNP" + "kqrbnp"))
COMMANDS = "type a move, ? to list the legal moves, rules, > text to send a message, or resign"


class HumanError(ConfigError):
    """A human seat that cannot play here (SPEC-027 HUM-007, HUM-014)."""

    def __init__(self, message: str, code: str, fix: str) -> None:
        super().__init__(message, fix, code)


def is_terminal() -> bool:
    """Whether a person can type moves on standard input (HUM-007)."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def no_terminal() -> HumanError:
    return HumanError(
        "a human player needs a terminal to type moves, and standard input is not one",
        "human.no_terminal",
        "run it in a terminal, or add --live to play in the browser",
    )


def not_here(where: str) -> HumanError:
    return HumanError(
        f"{where} cannot seat a human player: it plays many games, often in parallel, and "
        "measures agents, not people",
        "human.not_here",
        "use `agentplaykit play <scenario> --human` to play a game yourself",
    )


def human_problem(source: str, field: str, where: str) -> Any:
    """The HUM-014 refusal as a user-facing problem."""
    from agentplaykit.scenario import Problem

    err = not_here(where)
    return Problem(source, field, str(err), err.fix, err.code)


def seats_human(agents: Any) -> bool:
    """Whether a list of agent mappings (or a single one) seats a person."""
    items = agents if isinstance(agents, list) else [agents]
    return any(isinstance(a, dict) and a.get("use") == "human" for a in items)


def shown(action: Any) -> str:
    """One legal move as the person types it."""
    return action if isinstance(action, str) else json.dumps(action, ensure_ascii=False)


def legal_line(actions: Any) -> str:
    tools = tool_names(actions)
    if "run" in tools:  # a sandbox or workspace: its short commands (HUM-003)
        typed = ["run <command>"]
        typed += ["read <path>"] if "read_file" in tools else []
        typed += ["write <path> (then the text, and a line with only .)"] * ("write_file" in tools)
        typed += [t for t in ("pass", "done") if t in tools]
        return "commands: " + ", ".join(typed) + "; or a tool action as JSON"
    if "goto" in tools:  # a browser world (SPEC-031 BRW-021)
        return "commands: " + ", ".join(BROWSER_TYPED) + "; or a tool action as JSON"
    if not isinstance(actions, list):
        return "your move is checked against this schema: " + json.dumps(actions)
    if len(actions) <= SHOWN:
        return "legal moves: " + " ".join(shown(a) for a in actions)
    return f"{len(actions)} legal moves; type ? to list them"


def check_schema(action: Any, schema: Dict[str, Any]) -> Optional[str]:
    """Why `action` does not fit a world's JSON Schema of legal moves, or None (HUM-003)."""
    try:
        import jsonschema
    except ImportError:  # pragma: no cover - jsonschema is a dependency
        return None
    try:
        jsonschema.validate(action, schema)
    except jsonschema.ValidationError as exc:
        return exc.message
    return None


def read_move(text: str, actions: Any) -> Any:
    """The legal move a person typed, or AgentError with the reason (HUM-003).

    The same parser as model replies (SPEC-025 REL-006), so `4`, `e4` and `I play e4` work.
    """
    if isinstance(actions, list):
        exact = [a for a in actions if shown(a) == text.strip() or str(a) == text.strip()]
        if exact:
            return exact[0]
    if isinstance(actions, dict) and actions.get("type") == "string":
        # free text (an answer, a message): what the person typed is the move, even "144"
        problem = check_schema(text.strip(), actions)
        if problem:
            raise AgentError(f"{shown(text.strip())} is not a legal move: {problem}")
        return text.strip()
    try:
        action = parse_text_reply(text, actions)["action"]
    except AgentError as exc:
        if isinstance(actions, dict):  # a schema: the input is the move itself, as JSON or text
            try:
                action = json.loads(text)
            except ValueError:
                action = text.strip()
        else:
            reason = str(exc)
            if reason.startswith("could not find a JSON reply"):
                reason = f"{text.strip()} is not a legal move"
            raise AgentError(reason) from exc
    if isinstance(actions, list):
        if not any(a == action or shown(a) == shown(action) for a in actions):
            raise AgentError(f"{shown(action)} is not a legal move")
        return next(a for a in actions if a == action or shown(a) == shown(action))
    if isinstance(actions, dict):
        problem = check_schema(action, actions)
        if problem:
            raise AgentError(f"{shown(action)} is not a legal move: {problem}")
    return action


def tool_names(actions: Any) -> List[str]:
    """The tools of a sandbox or workspace action schema, or [] for any other world."""
    if not isinstance(actions, dict) or not isinstance(actions.get("oneOf"), list):
        return []
    names = []
    for option in actions["oneOf"]:
        const = ((option.get("properties") or {}).get("tool") or {}).get("const")
        if isinstance(const, str):
            names.append(const)
    return names


BROWSER_TYPED = (
    "goto <url>",
    "click <n>",
    "type <n> <text>",
    "select <n> <option>",
    "press <key>",
    "scroll up|down",
    "back",
    "forward",
    "tab open|switch <i>|close <i>",
    "accept [text]",
    "dismiss",
    "wait <seconds>",
    "report <title>",
    "answer <text>",
    "pass",
    "done",
)


def _target(word: str) -> Any:
    return int(word) if word.isdigit() else word


def browser_command(text: str, tools: List[str]) -> Optional[Dict[str, Any]]:
    """A browser tool typed as a short command (HUM-003, SPEC-031 BRW-021), or None.
    A target is an element number from the page text, or a CSS selector without spaces."""
    word, _, rest = text.strip().partition(" ")
    rest = rest.strip()
    first, _, tail = rest.partition(" ")
    tail = tail.strip()
    if word == "goto" and rest:
        return {"tool": "goto", "url": rest}
    if word == "click" and rest:
        return {"tool": "click", "target": _target(rest)}
    if word == "type" and first:
        submit = tail.endswith(" +enter") or tail == "+enter"
        typed = tail[: -len("+enter")].rstrip() if submit else tail
        return {"tool": "type", "target": _target(first), "text": typed, "submit": submit}
    if word == "select" and first and tail:
        return {"tool": "select", "target": _target(first), "option": tail}
    if word == "press" and rest:
        return {"tool": "press", "key": rest}
    if word == "scroll" and rest in ("", "up", "down"):
        return {"tool": "scroll", "direction": rest or "down"}
    if word in ("back", "forward", "pass", "done") and not rest:
        return {"tool": word}
    if word == "tab" and first == "open":
        return {"tool": "tab", "action": "open", **({"url": tail} if tail else {})}
    if word == "tab" and first in ("switch", "close") and tail.isdigit():
        return {"tool": "tab", "action": first, "index": int(tail)}
    if word == "accept":
        return {"tool": "dialog", "accept": True, **({"text": rest} if rest else {})}
    if word == "dismiss" and not rest:
        return {"tool": "dialog", "accept": False}
    if word == "wait":
        try:
            return {"tool": "wait", "seconds": float(rest or 1)}
        except ValueError:
            return None
    if word == "report" and rest:
        title, _, details = rest.partition(" -- ")
        return {"tool": "report", "title": title.strip(), "details": details.strip()}
    if word == "answer" and rest:
        return {"tool": "answer", "text": rest}
    return None


ELEMENT_LINE = re.compile(r'^\[(\d+)\] (\S+) ("(?:[^"\\]|\\.)*")(.*)$')
TYPED_ROLES = ("textbox", "searchbox", "combobox", "spinbutton")


def page_elements(page: Any, limit: int = 300) -> List[Dict[str, Any]]:
    """The numbered elements of a browser snapshot (SPEC-031 BRW-014), for the live page to
    offer as buttons (BRW-021): [{n, role, name, state}]."""
    found: List[Dict[str, Any]] = []
    for line in str(page or "").splitlines():
        m = ELEMENT_LINE.match(line.strip())
        if not m:
            continue
        try:
            name = json.loads(m.group(3))
        except ValueError:
            continue
        found.append(
            {
                "n": int(m.group(1)),
                "role": m.group(2),
                "name": str(name),
                "state": m.group(4).strip(),
            }
        )
        if len(found) >= limit:
            break
    return found


def short_command(text: str, actions: Any, more: Callable[[str], str]) -> Optional[Dict[str, Any]]:
    """A workspace tool typed as a short command (HUM-003, SPEC-030 WSP-020): `run <command>`,
    `read <path>`, `write <path>` then the text and a line with only `.`, `pass` and `done`.
    None when the text is not one; `more` asks for the next line of a file."""
    tools = tool_names(actions)
    if "goto" in tools:
        return browser_command(text, tools)
    if "run" not in tools:
        return None
    word, _, rest = text.strip().partition(" ")
    rest = rest.strip()
    if word == "run" and rest:
        return {"tool": "run", "command": rest}
    if word == "read" and rest and "read_file" in tools:
        return {"tool": "read_file", "path": rest}
    if word == "write" and rest and "write_file" in tools:
        lines = []
        while True:
            line = more("  | ")
            if line.rstrip("\r\n") == ".":
                break
            lines.append(line.rstrip("\r\n"))
        return {"tool": "write_file", "path": rest, "content": "\n".join(lines) + "\n"}
    if word in ("pass", "done") and not rest and word in tools:
        return {"tool": word}
    return None


def message(line: str) -> Dict[str, Any]:
    """`> text` to everyone, `>@id text` to one agent (HUM-004)."""
    body = line[1:].strip()
    if body.startswith("@") and " " in body:
        to, text = body[1:].split(" ", 1)
        return {"to": to, "text": text.strip()}
    return {"to": "*", "text": body}


# ---- drawing the observation (HUM-006) ----


def _cell(value: Any) -> str:
    if value is None or value == "":
        return "."
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return "".join(LETTERS.get(ch, ch) for ch in text)


def draw_grid(cells: List[Any], rows: int, cols: int, actions: Any) -> List[str]:
    """A grid; an empty cell shows its index when the moves are indices into the grid."""
    indexed = (
        isinstance(actions, list)
        and bool(actions)
        and all(isinstance(a, int) and not isinstance(a, bool) for a in actions)
        and all(0 <= a < rows * cols for a in actions)
    )
    texts = []
    for i, value in enumerate(cells[: rows * cols]):
        empty = value is None or value == ""
        texts.append(str(i) if empty and indexed else _cell(value))
    width = max((len(t) for t in texts), default=1)
    lines = []
    for r in range(rows):
        row = texts[r * cols : (r + 1) * cols]
        if indexed:
            lines.append("   " + " | ".join(t.center(width) for t in row))
        else:
            lines.append("   " + " ".join(t.ljust(width) for t in row))
    return lines


def draw_chess(squares: List[Any], black: bool) -> List[str]:
    """The chess board in letters, files a to h and ranks 1 to 8, the person's side at the
    bottom (HUM-006). `squares` runs from a8 to h1."""
    files = "abcdefgh"
    order_r = range(7, -1, -1) if black else range(8)
    order_c = range(7, -1, -1) if black else range(8)
    lines = []
    for r in order_r:
        row = [_cell(squares[r * 8 + c]) for c in order_c]
        lines.append(f"  {8 - r}  " + " ".join(row))
    lines.append("     " + " ".join(files[c] for c in order_c))
    return lines


def draw(observation: Any, actions: Any, world: Dict[str, Any]) -> List[str]:
    """The observation as the person sees it: a grid when the world declares one, then the
    other fields; otherwise indented JSON."""
    view = world.get("view") if isinstance(world.get("view"), dict) else None
    if isinstance(observation, dict) and view and view.get("type") == "text":  # VWR-012
        text = observation.get(view.get("key"))
        if isinstance(text, str):
            lines = [line.rstrip() for line in text.rstrip().splitlines()] + [""]
            for name, value in observation.items():
                if name != view.get("key") and value != actions:
                    shown = (
                        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                    )
                    lines.append(f"{name}: {shown}")
            return lines
    if not isinstance(observation, dict) or not view or view.get("type") != "grid":
        return json.dumps(observation, indent=2, ensure_ascii=False).splitlines()
    key, rows, cols = view.get("key"), view.get("rows"), view.get("cols")
    cells = observation.get(key)
    if not isinstance(cells, list) or not isinstance(rows, int) or not isinstance(cols, int):
        return json.dumps(observation, indent=2, ensure_ascii=False).splitlines()
    if world.get("name") == "chess" and rows == 8 and cols == 8:
        black = str(observation.get("you_play", "")).startswith("black")
        lines = draw_chess(cells, black)
        skip = {key, "board", "fen", "legal_moves", "talk"}
    else:
        lines = draw_grid(cells, rows, cols, actions)
        skip = {key}
    lines.append("")
    for name, value in observation.items():
        if name in skip or value == actions:
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        lines.append(f"{name}: {text}")
    return lines


# ---- the browser: one pending turn at a time (HUM-010) ----


class Desk:
    """Where a browser human's pending turn waits for the page's move (HUM-010).

    The human agent `post`s its request and blocks; the live server reads `pending` for
    `GET /<token>/turn` and calls `submit` for `POST /<token>/move`.
    """

    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.turn: Optional[Dict[str, Any]] = None
        self.answer: Optional[Dict[str, Any]] = None
        self.seats: List[str] = []
        self.closed = False

    def seat(self, agent_id: str) -> None:
        with self.lock:
            if agent_id not in self.seats:
                self.seats.append(agent_id)

    def pending(self) -> Dict[str, Any]:
        """What the page may know: the human seats and the pending turn, if any."""
        with self.lock:
            return {"human": list(self.seats), "turn": self.turn}

    def post(
        self, request: Dict[str, Any], extra: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Wait for the page's answer to this request."""
        turn = {
            **(extra or {}),
            "agent": request.get("agent_id"),
            "step": request.get("step"),
            "observation": request.get("observation"),
            "actions": request.get("actions"),
            "rules": request.get("rules", ""),
            "inbox": request.get("inbox", []),
            "notes": request.get("notes", []),
            "last_error": request.get("last_error"),
        }
        with self.lock:
            self.turn, self.answer = turn, None
            self.lock.notify_all()
            while self.answer is None and not self.closed:
                self.lock.wait(0.5)  # wakes on submit or close; the timeout lets Ctrl+C in
            answer, self.turn = self.answer, None
        if answer is None:
            raise KeyboardInterrupt  # the page or the server went away; stop like Ctrl+C
        return answer

    def submit(self, body: Any) -> Tuple[int, str]:
        """A move from the page: (HTTP status, reason). Changes nothing when refused."""
        if not isinstance(body, dict):
            return 400, "the body must be a JSON object"
        with self.lock:
            turn = self.turn
            if turn is None or self.answer is not None:
                return 409, "no move is awaited now"
            if body.get("agent") != turn["agent"] or body.get("agent") not in self.seats:
                return 409, "it is not this player's turn"
            if body.get("step") != turn["step"]:
                return 409, f"the move is for step {body.get('step')}, not {turn['step']}"
            if body.get("resign") is True:
                self.answer, self.turn = {"resign": True}, None  # answered: no longer pending
                self.lock.notify_all()
                return 200, "resigned"
            if "action" not in body:
                return 400, 'the body needs an "action"'
            actions = turn["actions"]
            action = body["action"]
            if isinstance(action, str) and "goto" in tool_names(actions):
                typed = browser_command(action, tool_names(actions))  # BRW-021: a typed command
                if typed is None:
                    return 422, f"{action!r} is not a command: {legal_line(actions)}"
                action = typed
            if isinstance(actions, list):
                if action not in actions:
                    return 422, f"{shown(action)} is not a legal move"
            elif isinstance(actions, dict):
                problem = check_schema(action, actions)
                if problem:
                    return 422, f"{shown(action)} is not a legal move: {problem}"
            say = body.get("say")
            if say is not None and not (
                isinstance(say, list)
                and all(isinstance(m, dict) and isinstance(m.get("text"), str) for m in say)
            ):
                return 400, '"say" must be a list of {"to", "text"} messages'
            self.answer = {"action": action, **({"say": say} if say else {})}
            self.turn = None  # answered: the page must not see this turn again
            self.lock.notify_all()
            return 200, "ok"

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.lock.notify_all()

    def reset(self) -> None:
        with self.lock:
            self.turn = self.answer = None
            self.seats = []
            self.closed = False


DESK = Desk()  # the one desk of this process: play runs one game at a time (HUM-013)


class HumanAgent(Agent):
    """A person at the keyboard or in the browser (SPEC-027)."""

    kind = "human"

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        *,
        ask: Optional[Callable[[str], str]] = None,
        show: Optional[Callable[[str], None]] = None,
        desk: Optional[Desk] = None,
    ) -> None:
        super().__init__(config)
        name = self.config.get("name", "you")
        if not isinstance(name, str) or not name.strip() or len(name) > 40:
            raise ConfigError(f'human "name" must be a short text, got {name!r}', 'name: "you"')
        interface = self.config.get("interface", "terminal")
        if interface not in ("terminal", "browser"):
            raise ConfigError(
                f'human "interface" must be "terminal" or "browser", got {interface!r}',
                "leave it out; play --live sets it",
            )
        self.model = name.strip()  # HUM-001: reports show human:<name>
        self.interface = str(interface)
        self.desk = desk or DESK
        if self.interface == "terminal" and ask is None and not is_terminal():
            raise no_terminal()  # HUM-007, before the first turn
        self.ask = ask or input
        self._show = show or _print
        self.world: Dict[str, Any] = {}
        self.final: Optional[Callable[[], Any]] = None
        self.look: Optional[Callable[[], Any]] = None
        self.agent_id = ""
        self.greeted = False

    def capabilities(self) -> Dict[str, bool]:
        return {**super().capabilities(), "human": True}

    def see_world(
        self,
        description: Dict[str, Any],
        final: Optional[Callable[[], Any]] = None,
        look: Optional[Callable[[], Any]] = None,
    ) -> None:
        """The world's name and view, to draw the board, a way to see this seat's own
        position when the game is over, and, for a browser, a way to see its page now as a
        screenshot (set by `prepare`)."""
        self.world = dict(description)
        self.final = final
        self.look = look

    def close(self) -> None:
        """Show the final position once the game is over (terminal only)."""
        if self.interface != "terminal" or not self.greeted or self.final is None:
            return
        try:
            observation = self.final()
        except Exception:  # a world that cannot observe after the end: nothing to show
            return
        self.show("")
        self.show("the game is over:")
        for line in draw(observation, None, self.world):
            self.show(line)

    def reset(self, seed: int, agent_id: str) -> None:
        self.agent_id = agent_id
        self.greeted = False
        if self.interface == "browser":
            self.desk.seat(agent_id)

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        if self.interface == "browser":
            answer = self.desk.post(request, self._clicks(request))
            if answer.get("resign"):
                raise Resigned(f"{request.get('agent_id', self.agent_id)} resigned")
            return {**answer, "usage": {"cost_usd": 0.0}}
        return self._terminal(request)

    def _clicks(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """For chess, each legal move by its squares (`e2e4` -> `e4`), so the page can play a
        move from two clicks (HUM-008)."""
        observation = request.get("observation")
        actions = request.get("actions")
        if self.world.get("name") == "browser" and isinstance(observation, dict):
            return self._browser_extra(observation)
        fen = observation.get("fen") if isinstance(observation, dict) else None
        if self.world.get("name") != "chess" or not isinstance(fen, str):
            return {}
        if not isinstance(actions, list):
            return {}
        from agentplaykit.envs.chess import Position, uci

        try:
            position = Position(fen)
            moves = {uci(m): position.san(m) for m in position.legal()}
        except Exception:  # not a position this engine reads: buttons still work
            return {}
        return {"squares": {k: v for k, v in moves.items() if v in actions}}

    def _browser_extra(self, observation: Dict[str, Any]) -> Dict[str, Any]:
        """For the browser world (BRW-021): the page's elements to choose from and a
        screenshot of the page now, shown only to this person."""
        extra: Dict[str, Any] = {"elements": page_elements(observation.get("page"))}
        if self.look is not None:
            try:
                shot = self.look()
            except Exception:  # no screenshot: the elements and the text still work
                shot = None
            if isinstance(shot, str) and shot.startswith("iVBORw0KGgo"):  # a PNG, base64
                extra["screenshot"] = "data:image/png;base64," + shot
        return extra

    # ---- the terminal (HUM-006) ----

    def show(self, line: str = "") -> None:
        self._show(line)

    def _more(self, prompt: str) -> str:
        try:
            return str(self.ask(prompt) or "")
        except EOFError:
            raise KeyboardInterrupt from None

    def _terminal(self, request: Dict[str, Any]) -> Dict[str, Any]:
        aid = request.get("agent_id") or self.agent_id
        actions = request.get("actions")
        if not self.greeted:
            self.greeted = True
            world = self.world.get("name") or "this world"
            self.show(f"{world}: you are {aid}.")
            rules = str(request.get("rules") or "").strip()
            if rules:
                self.show(rules)
            self.show(COMMANDS)
        self.show("")
        for line in draw(request.get("observation"), actions, self.world):
            self.show(line)
        for m in request.get("inbox") or []:  # each message comes once (MSG-002)
            to = m.get("to")
            private = to not in ("*", None) and to != ["*"]
            self.show(f"  {m.get('from')}{' (to you)' if private else ''}: {m.get('text')}")
        for note in request.get("notes") or []:
            self.show(f"  note: {note}")
        if request.get("last_error"):
            self.show(f"  rejected: {request['last_error']}")
        self.show(legal_line(actions))
        say: List[Dict[str, Any]] = []
        while True:
            try:
                text = self.ask(f"your move ({aid}): ")
            except EOFError:
                raise KeyboardInterrupt from None  # Ctrl+D stops the run, as Ctrl+C does
            text = (text or "").strip()
            if not text:
                continue
            if text == "?":
                if isinstance(actions, list):
                    self.show("legal moves: " + " ".join(shown(a) for a in actions))
                else:
                    self.show(legal_line(actions))
                continue
            if text.lower() == "rules":
                self.show(str(request.get("rules") or "this world has no rules text"))
                continue
            if text.lower() == "resign":
                raise Resigned(f"{aid} resigned")  # HUM-005
            if text.startswith(">"):
                m = message(text)
                if m["text"]:
                    say.append(m)
                    self.show("  (sent with your move)")
                continue
            typed = short_command(text, actions, self._more)
            if typed is not None:
                return {
                    "action": typed,
                    **({"say": say} if say else {}),
                    "usage": {"cost_usd": 0.0},
                }
            try:
                action = read_move(text, actions)
            except AgentError as exc:
                hint = legal_line(actions) if isinstance(actions, list) else ""
                self.show(f"  {exc}" + (f"; {hint}" if hint else ""))
                continue
            return {"action": action, **({"say": say} if say else {}), "usage": {"cost_usd": 0.0}}


def _print(line: str) -> None:
    """Print, replacing characters the console cannot show (a Windows code page)."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(line.encode(encoding, "replace").decode(encoding), flush=True)
