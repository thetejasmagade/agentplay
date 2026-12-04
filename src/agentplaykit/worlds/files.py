# SPDX-License-Identifier: MIT
"""Worlds without code (SPEC-029): a world in one YAML file.

A world file starts with `agentplay_world: 1` and has a `kind`:
    matrix        every player picks a move at the same time; a table gives the payoffs
    quiz          questions with answers, scored automatically
    conversation  players with private briefs talk in turns, then may make a final choice

Loading a world file runs no code (NCW-003): it is read with a safe YAML loader, and the only
other files it reads are data files in its own folder, when the scenario loads.
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import io
import json
import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Type

import yaml

from agentplaykit.core import Environment

FORMAT = 1
KINDS = ("matrix", "quiz", "conversation")
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
COMMON = {"agentplay_world", "name", "kind", "rules", "players", "version", "description", "chat"}
FIELDS = {
    "matrix": COMMON | {"moves", "payoffs", "rounds", "show_history"},
    "quiz": COMMON | {"questions", "questions_file", "ask", "shuffle", "feedback"},
    "conversation": COMMON | {"roles", "turns", "max_chars", "final"},
}
QUESTION_FIELDS = {"question", "answer", "choices", "accept", "type", "tolerance", "points"}
DATA_SUFFIXES = (".yaml", ".yml", ".json", ".jsonl", ".csv")

Problem = Tuple[str, str, str]  # (field, what, fix)


class WorldFileError(Exception):
    """A world file that cannot be used, with every problem found (field, what, fix)."""

    code = "config.invalid"

    def __init__(self, path: Path, problems: List[Problem]) -> None:
        self.path = path
        self.problems = problems
        field, what, fix = problems[0]
        more = f" (and {len(problems) - 1} more problems)" if len(problems) > 1 else ""
        super().__init__(f"{path.name}:{field}: {what}{more}")
        self.fix = fix + "; run `agentplaykit check` on the file to see every problem"


def is_world_file(path: Any) -> bool:
    """True for a .yaml/.yml file whose first mapping key is `agentplay_world`."""
    p = Path(path)
    if p.suffix.lower() not in (".yaml", ".yml") or not p.is_file():
        return False
    try:
        head = p.read_text(encoding="utf-8")[:4000]
    except (OSError, UnicodeDecodeError):
        return False
    return re.search(r"^agentplay_world\s*:", head, re.M) is not None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hint(word: str, known: Any, label: str = "known fields") -> str:
    names = [str(k) for k in known]
    match = difflib.get_close_matches(str(word), sorted(names), 1, 0.6)
    return f'did you mean "{match[0]}"?' if match else f"{label}: {', '.join(names)}"


# ---- reading (NCW-001, NCW-003, NCW-008) ----


def read(path: Path) -> Tuple[Dict[str, Any], Dict[str, str], List[Problem]]:
    """The world file as data, the SHA-256 of each file read, and any problems."""
    files: Dict[str, str] = {}
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return {}, files, [("", f"cannot read the world file: {exc}", "check the path")]
    files[path.name] = _sha256(raw)
    try:
        doc = yaml.safe_load(raw.decode("utf-8"))  # safe: no tags that build objects
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        where = getattr(exc, "problem_mark", None)
        line = f" at line {where.line + 1}" if where is not None else ""
        return {}, files, [("", f"not valid YAML{line}: {exc}", "fix the YAML syntax")]
    if not isinstance(doc, dict):
        return (
            {},
            files,
            [("", "a world file must be a YAML mapping", "start with: agentplay_world: 1")],
        )
    return doc, files, []


def read_questions(base: Path, name: Any) -> Tuple[List[Any], Optional[str], List[Problem]]:
    """Questions from a data file next to the world file: (questions, sha256, problems)."""
    fld = "questions_file"
    if not isinstance(name, str) or not name:
        return [], None, [(fld, "must be a file name", "for example questions_file: questions.csv")]
    # absolute first: before Python 3.10, Windows resolves a missing file to a relative path
    target = (base / name).absolute().resolve()
    root = base.absolute().resolve()
    if root != target and root not in target.parents:  # NCW-003: only in its own folder
        return (
            [],
            None,
            [
                (
                    fld,
                    f'"{name}" is outside the world file\'s folder',
                    "put the data file in the same folder as the world file, or below it",
                )
            ],
        )
    if target.suffix.lower() not in DATA_SUFFIXES:
        return (
            [],
            None,
            [(fld, f'"{name}" is not a data file', "use a .csv, .json, .jsonl or .yaml file")],
        )
    try:
        data = target.read_bytes()
    except OSError:
        return [], None, [(fld, f'file not found "{name}"', "paths are relative to the world file")]
    text = data.decode("utf-8-sig", errors="replace")
    suffix = target.suffix.lower()
    try:
        if suffix == ".csv":
            rows = list(csv.DictReader(io.StringIO(text)))
            items: Any = [_from_csv(r) for r in rows]
        elif suffix == ".jsonl":
            items = [json.loads(line) for line in text.splitlines() if line.strip()]
        elif suffix == ".json":
            items = json.loads(text)
        else:
            items = yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as exc:
        return [], None, [(fld, f'cannot read "{name}": {exc}', "fix the file's format")]
    if isinstance(items, dict) and isinstance(items.get("questions"), list):
        items = items["questions"]
    if not isinstance(items, list):
        return [], None, [(fld, f'"{name}" must hold a list of questions', "one question per row")]
    return items, _sha256(data), []


def _from_csv(row: Dict[str, Any]) -> Dict[str, Any]:
    """A CSV row: question, answer, and optional accept and choices (separated by |), type,
    tolerance and points."""
    q: Dict[str, Any] = {}
    for key, value in row.items():
        if key is None or value is None or not str(value).strip():
            continue
        key, value = key.strip().lower(), str(value).strip()
        if key in ("accept", "choices"):
            q[key] = [v.strip() for v in value.split("|") if v.strip()]
        elif key in ("tolerance", "points"):
            try:
                q[key] = float(value)
            except ValueError:
                q[key] = value  # reported by the checks
        else:
            q[key] = value
    return q


# ---- checking (NCW-004) ----


def check(
    doc: Dict[str, Any], base: Path, seats: Optional[List[str]] = None
) -> Tuple[Dict[str, Any], Dict[str, str], List[Problem]]:
    """Every problem in a world file's data, with the questions loaded for a quiz.

    `seats` are the scenario's agent IDs, when known, to check them against the players.
    Returns (the world, ready to play; the data files read with their SHA-256; problems)."""
    problems: List[Problem] = []
    add = problems.append
    world = dict(doc)
    files: Dict[str, str] = {}
    if world.get("agentplay_world") != FORMAT:
        add(
            (
                "agentplay_world",
                f"must be {FORMAT}, got {world.get('agentplay_world')!r}",
                f"start the file with: agentplay_world: {FORMAT}",
            )
        )
    kind = world.get("kind")
    if kind not in KINDS:
        hint = _hint(str(kind), KINDS) if isinstance(kind, str) else ""
        add(
            (
                "kind",
                f"must be one of {', '.join(KINDS)}, got {kind!r}",
                hint if hint.startswith("did") else f"kind: {KINDS[0]}",
            )
        )
        return world, files, problems
    for key in world:
        if key not in FIELDS[kind]:
            add((str(key), f'unknown field "{key}" for a {kind} world', _hint(key, FIELDS[kind])))
    for key in ("name", "rules"):
        if not isinstance(world.get(key), str) or not world.get(key, "").strip():
            add((key, f'"{key}" is required: a non-empty text', f"{key}: ..."))
    if "version" in world and not isinstance(world["version"], (str, int, float)):
        add(("version", "must be a text or a number", 'version: "1"'))
    for key in ("chat", "show_history", "shuffle", "feedback"):
        if key in world and not isinstance(world[key], bool):
            add((key, "must be true or false", f"{key}: true"))
    players = _players(world, seats, add)
    if kind == "matrix":
        _check_table(world, players, "", add)
        _positive(world, "rounds", add)
    elif kind == "quiz":
        files = _check_quiz(world, base, add)
    else:
        _check_conversation(world, players, add)
    if seats is not None and players and sorted(players) != sorted(seats):
        add(
            (
                "players",
                f"the world's players are {', '.join(players)} but the scenario lists "
                f"agents {', '.join(seats)}",
                "give the scenario one agent per player, with the same IDs",
            )
        )
    world["_players"] = players
    return world, files, problems


def _players(world: Dict[str, Any], seats: Optional[List[str]], add: Any) -> List[str]:
    raw = world.get("players")
    if world.get("kind") == "quiz" and isinstance(raw, int) and not isinstance(raw, bool):
        if raw < 1:
            add(("players", "must be at least 1", "players: 2"))
            return []
        if seats is not None and len(seats) == raw:
            return list(seats)  # a quiz with a number of players takes the scenario's IDs
        return [f"p{i + 1}" for i in range(raw)]
    if not isinstance(raw, list) or not raw:
        what = "a list of player IDs" + (
            ", or a number of players" if world.get("kind") == "quiz" else ""
        )
        add(("players", f'"players" is required: {what}', "players: [a, b]"))
        return []
    ids = [str(p) for p in raw]
    for i, p in enumerate(ids):
        if not ID_RE.match(p):
            add((f"players[{i}]", f'"{p}" is not a valid ID', "use letters, digits, _ and -"))
    if len(set(ids)) != len(ids):
        add(("players", "player IDs must be unique", "give each player its own ID"))
    return ids


def _positive(world: Dict[str, Any], key: str, add: Any) -> None:
    value = world.get(key)
    if key in world and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
        add((key, f"must be a whole number of at least 1, got {value!r}", f"{key}: 3"))


def _moves_for(
    world: Dict[str, Any], players: List[str], at: str, add: Any
) -> Dict[str, List[str]]:
    raw = world.get("moves")
    where = f"{at}moves"
    if isinstance(raw, list):
        lists = {p: raw for p in players}
    elif isinstance(raw, dict):
        lists = {}
        for p in players:
            if p not in raw:
                add((f"{where}.{p}", f"no moves for player {p}", f"list {p}'s moves under {where}"))
            lists[p] = raw.get(p) or []
        for p in raw:
            if p not in players:
                add((f"{where}.{p}", f'"{p}" is not a player', _hint(p, players, "players")))
    else:
        add(
            (
                where,
                '"moves" is required: a list, or a map from player to its list',
                "moves: [cooperate, defect]",
            )
        )
        return {}
    out: Dict[str, List[str]] = {}
    for p, moves in lists.items():
        if not isinstance(moves, list) or not moves:
            add((where, f"player {p} needs at least one move", "moves: [cooperate, defect]"))
            continue
        names = [str(m) for m in moves]
        for m in names:
            if "/" in m or not m.strip():
                add(
                    (
                        where,
                        f'"{m}" cannot be a move: moves cannot be empty or contain "/"',
                        "rename the move",
                    )
                )
        if len(set(names)) != len(names):
            add((where, f"player {p} has the same move twice", "list each move once"))
        out[p] = names
    return out


def _check_table(world: Dict[str, Any], players: List[str], at: str, add: Any) -> None:
    """`moves` and `payoffs` (NCW-006), at `at` ("" or "final.")."""
    moves = _moves_for(world, players, at, add)
    payoffs = world.get("payoffs")
    where = f"{at}payoffs"
    if not isinstance(payoffs, dict) or not payoffs:
        add(
            (
                where,
                '"payoffs" is required: a map from moves such as "cooperate/defect" to payoffs',
                "payoffs: {cooperate/defect: [0, 5], ...}",
            )
        )
        return
    if not players or len(moves) != len(players):
        return
    table: Dict[str, Dict[str, float]] = {}
    for key, value in payoffs.items():
        parts = [s.strip() for s in str(key).split("/")]
        if len(parts) != len(players):
            add(
                (
                    f"{where}.{key}",
                    f'"{key}" must name {len(players)} moves joined by "/", in '
                    f"the order of players ({', '.join(players)})",
                    "for example cooperate/defect",
                )
            )
            continue
        bad = [(p, m) for p, m in zip(players, parts) if m not in moves[p]]
        for p, m in bad:
            add(
                (
                    f"{where}.{key}",
                    f'"{m}" is not a move of player {p}',
                    _hint(m, moves[p], "its moves"),
                )
            )
        if bad:
            continue
        joint = "/".join(parts)
        if isinstance(value, list) and len(value) == len(players):
            values = dict(zip(players, value))
        elif isinstance(value, dict) and sorted(map(str, value)) == sorted(players):
            values = {str(k): v for k, v in value.items()}
        else:
            add(
                (
                    f"{where}.{key}",
                    f"needs one payoff per player ({', '.join(players)})",
                    f"a list such as [{', '.join('0' for _ in players)}]",
                )
            )
            continue
        if not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in values.values()
        ):
            add((f"{where}.{key}", "payoffs must be numbers", "for example [3, 3]"))
            continue
        table[joint] = {p: float(values[p]) for p in players}
    missing = [j for j in _joints(moves, players) if j not in table]
    if missing and len(table) + len(missing) <= 400:
        shown = ", ".join(missing[:12]) + (" ..." if len(missing) > 12 else "")
        add(
            (
                where,
                f"{len(missing)} combination(s) of moves have no payoff: {shown}",
                "give every combination of moves a payoff",
            )
        )
    world.setdefault("_tables", {})[at or "main"] = {"moves": moves, "payoffs": table}


def _joints(moves: Dict[str, List[str]], players: List[str]) -> List[str]:
    joints = [""]
    for p in players:
        joints = [f"{j}/{m}" if j else m for j in joints for m in moves[p]]
    return joints


def _check_quiz(world: Dict[str, Any], base: Path, add: Any) -> Dict[str, str]:
    files: Dict[str, str] = {}
    inline, from_file = world.get("questions"), world.get("questions_file")
    if (inline is None) == (from_file is None):
        add(
            (
                "questions",
                'give either "questions" (a list) or "questions_file", not both',
                "questions_file: questions.csv",
            )
        )
        return files
    items: Any = inline
    where = "questions"
    if from_file is not None:
        items, sha, found = read_questions(base, from_file)
        for p in found:
            add(p)
        if sha:
            files[str(from_file)] = sha
        where = str(from_file)
    if not isinstance(items, list) or not items:
        if items is not None and not files and from_file is not None:
            return files
        add((where, "needs at least one question", "questions: [{question: ..., answer: ...}]"))
        return files
    questions = []
    for i, q in enumerate(items):
        at = f"{where}[{i}]"
        if not isinstance(q, dict):
            add(
                (
                    at,
                    "a question must be a map with question and answer",
                    "{question: ..., answer: ...}",
                )
            )
            continue
        for key in q:
            if key not in QUESTION_FIELDS:
                add((f"{at}.{key}", f'unknown field "{key}"', _hint(key, QUESTION_FIELDS)))
        if not str(q.get("question", "")).strip():
            add((f"{at}.question", "is required", "question: ..."))
        if q.get("answer") is None or str(q.get("answer")).strip() == "":
            add((f"{at}.answer", "is required", "answer: ..."))
        kind = q.get("type", "text")
        if kind not in ("text", "number"):
            add((f"{at}.type", f"must be text or number, got {kind!r}", "type: number"))
        if kind == "number" and _number(q.get("answer")) is None:
            add(
                (
                    f"{at}.answer",
                    f"must be a number for type: number, got {q.get('answer')!r}",
                    "answer: 42",
                )
            )
        for key in ("tolerance", "points"):
            if key in q and _number(q[key]) is None:
                add((f"{at}.{key}", "must be a number", f"{key}: 1"))
        for key in ("choices", "accept"):
            if key in q and not isinstance(q[key], list):
                add((f"{at}.{key}", "must be a list", f"{key}: [a, b]"))
        choices = q.get("choices")
        if isinstance(choices, list) and q.get("answer") is not None:
            names = [str(c) for c in choices]
            if str(q["answer"]) not in names:
                add(
                    (
                        f"{at}.answer",
                        f'"{q["answer"]}" is not one of the choices',
                        _hint(str(q["answer"]), names, "choices"),
                    )
                )
        questions.append(q)
    _positive(world, "ask", add)
    world["_questions"] = questions
    return files


def _check_conversation(world: Dict[str, Any], players: List[str], add: Any) -> None:
    roles = world.get("roles")
    if not isinstance(roles, dict):
        add(
            (
                "roles",
                '"roles" is required: a map from player to its public text and brief',
                "roles: {a: {public: ..., brief: ...}}",
            )
        )
    else:
        for p in players:
            role = roles.get(p)
            if role is None:
                add((f"roles.{p}", f"no role for player {p}", f"roles: {{{p}: {{brief: ...}}}}"))
            elif not isinstance(role, dict) or not set(role) <= {"public", "brief"}:
                bad = (
                    [k for k in role if k not in ("public", "brief")]
                    if isinstance(role, dict)
                    else []
                )
                hint = _hint(bad[0], ("public", "brief")) if bad else "public: ..., brief: ..."
                add((f"roles.{p}", "a role has only public and brief, both texts", hint))
            elif not all(isinstance(v, str) for v in role.values()):
                add((f"roles.{p}", "public and brief must be texts", "brief: ..."))
        for p in roles:
            if p not in players:
                add((f"roles.{p}", f'"{p}" is not a player', _hint(p, players, "players")))
    _positive(world, "turns", add)
    _positive(world, "max_chars", add)
    final = world.get("final")
    if final is not None:
        if not isinstance(final, dict):
            add(
                (
                    "final",
                    "must be a map with moves and payoffs",
                    "final: {moves: [...], payoffs: {...}}",
                )
            )
            return
        for key in final:
            if key not in ("moves", "payoffs"):
                add((f"final.{key}", f'unknown field "{key}"', _hint(key, ("moves", "payoffs"))))
        sub: Dict[str, Any] = dict(final)
        _check_table(sub, players, "final.", add)
        world.setdefault("_tables", {}).update(sub.get("_tables", {}))


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip().replace(",", ""))
    except ValueError:
        return None


def check_file(
    path: Any, overrides: Optional[Dict[str, Any]] = None, seats: Optional[List[str]] = None
) -> List[Problem]:
    """Every problem in a world file, with a scenario's config overrides applied (NCW-004)."""
    path = Path(path)
    doc, _, problems = read(path)
    if problems:
        return problems
    problems += _override_problems(overrides)
    _, _, found = check({**doc, **_clean(overrides)}, path.parent, seats)
    return problems + found


def _clean(overrides: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {k: v for k, v in (overrides or {}).items() if k not in ("seats",)}


def _override_problems(overrides: Optional[Dict[str, Any]]) -> List[Problem]:
    return [
        (f"config.{k}", f'"{k}" cannot be changed by a scenario', "change it in the world file")
        for k in (overrides or {})
        if k in ("agentplay_world", "kind")
    ]


# ---- playing ----


def _norm(text: Any) -> str:
    """Case, surrounding spaces, inner runs of spaces and final punctuation (NCW-009)."""
    out = " ".join(str(text).strip().lower().split())
    return out.rstrip(".!?;:,").strip().strip("\"'").strip()


class FileWorld(Environment):
    """A world made from a world file. Subclasses made by `world_class` carry the file."""

    path: Path = Path("world.yaml")
    seats_from_scenario = "seats"  # a quiz with a number of players takes the scenario's IDs

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        overrides = dict(self.config)
        seats = overrides.pop("seats", None)
        doc, files, problems = read(self.path)
        problems += _override_problems(overrides)
        if not problems:
            world, data, problems = check(
                {**doc, **overrides}, self.path.parent, seats if isinstance(seats, list) else None
            )
            files.update(data)
        if problems:
            raise WorldFileError(self.path, problems)
        self.world = world
        self.files = files
        self.kind: str = world["kind"]
        self.ids: List[str] = list(world["_players"])
        self.name = str(world["name"])
        self.version = str(world.get("version", "1"))
        self.rules = str(world["rules"]).strip()
        self.chat = bool(world.get("chat", True))
        self.view = {"type": "text", "key": "view"}  # NCW-017: readable in the viewer and terminal
        tables = world.get("_tables", {})
        self.table = tables.get("main") or tables.get("final.")
        self.simultaneous = self.kind in ("matrix", "quiz") or self.table is not None
        if self.kind == "conversation" and self.table is None:
            self.decided_by = "judge"  # NCW-013: no final choice, so a judge decides

    # ---- shared ----
    def agents(self) -> List[str]:
        return list(self.ids)

    def describe(self) -> Dict[str, Any]:
        d = super().describe()
        d["kind"] = self.kind
        d["files"] = dict(self.files)  # NCW-005
        d["illegal_example"] = {"not": "a move"}  # numbers can be quiz answers (WLD-010)
        return d

    def reset(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.choices: Dict[str, Any] = {}
        self.totals: Dict[str, float] = {p: 0.0 for p in self.ids}
        self.rounds: List[Dict[str, Any]] = []
        self.ended = False
        if self.kind == "quiz":
            questions = list(self.world["_questions"])
            ask = self.world.get("ask")
            if ask and int(ask) < len(questions):  # NCW-009: a sample drawn with the seed
                keep = sorted(self.rng.sample(range(len(questions)), int(ask)))
                questions = [questions[i] for i in keep]
            if self.world.get("shuffle", True):
                self.rng.shuffle(questions)
            self.questions = questions
            self.answers: List[Dict[str, Any]] = []
        if self.kind == "conversation":
            self.talk: List[Dict[str, str]] = []
            self.turns = int(self.world.get("turns", 4))

    def done(self) -> bool:
        return self.ended

    def to_act(self) -> List[str]:
        if self.ended:
            return []
        if self.kind == "conversation" and not self._deciding():
            return [self.ids[len(self.talk) % len(self.ids)]]
        return [p for p in self.ids if p not in self.choices]

    def _deciding(self) -> bool:
        return self.kind == "conversation" and len(self.talk) >= self.turns * len(self.ids)

    def _table_moves(self, agent: str) -> List[str]:
        assert self.table is not None
        return list(self.table["moves"][agent])

    def _question(self) -> Dict[str, Any]:
        return dict(self.questions[len(self.answers)])

    def actions(self, agent: str) -> Any:
        if agent not in self.to_act():
            return []
        if self.kind == "quiz":
            q = self._question()
            if isinstance(q.get("choices"), list):
                return [str(c) for c in q["choices"]]
            return {
                "type": "string",
                "minLength": 1,
                "maxLength": 400,
                "description": "Your answer itself, as plain text.",
            }
        if self.kind == "conversation" and not self._deciding():
            return {
                "type": "string",
                "minLength": 1,
                "maxLength": self._max_chars(),
                "description": "Your message itself, as plain text.",
            }
        return self._table_moves(agent)

    def _max_chars(self) -> int:
        return int(self.world.get("max_chars", 600))

    def _choice(self, action: Any, legal: List[str]) -> Optional[str]:
        """The legal move `action` names, as sent or ignoring case and spaces (WLD-004)."""
        if isinstance(action, (int, float)) and not isinstance(action, bool):
            action = str(int(action)) if float(action).is_integer() else str(action)
        if not isinstance(action, str):
            return None
        if action in legal:
            return action
        found = [m for m in legal if _norm(m) == _norm(action)]
        return found[0] if len(found) == 1 else None

    def check(self, agent: str, action: Any) -> Optional[str]:
        legal = self.actions(agent)
        if isinstance(legal, list):
            if self._choice(action, legal) is not None:
                return None
            return (
                f"{json.dumps(action, ensure_ascii=False, default=str)} is not a legal move; "
                f"legal moves: {', '.join(legal)}. Reply like {json.dumps({'action': legal[0]})}"
            )
        what = "answer" if self.kind == "quiz" else "message"
        text = action.strip() if isinstance(action, str) else None
        if (
            isinstance(action, (int, float))
            and not isinstance(action, bool)
            and self.kind == "quiz"
        ):
            return None
        if not text:
            return f'your {what} must be plain text, for example {{"action": "<your {what}>"}}'
        if len(text) > int(legal.get("maxLength", 400)):
            return f"too long: {len(text)} characters; keep your {what} under {legal['maxLength']}"
        return None

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        legal = self.actions(agent)
        move = self._choice(action, legal) if isinstance(legal, list) else action
        if isinstance(move, str):
            move = move.strip()
        if self.kind == "conversation" and not self._deciding():
            self.talk.append({"by": agent, "message": str(move)})
            if self._deciding() and self.table is None:
                self.ended = True  # a judge decides (NCW-013)
            return {"info": {"chat": str(move)}}
        self.choices[agent] = move
        if any(p not in self.choices for p in self.ids):
            return None
        return self._quiz_round() if self.kind == "quiz" else self._table_round()

    # ---- matrix rounds and final choices (NCW-006, NCW-007, NCW-013) ----
    def _table_round(self) -> Dict[str, Any]:
        assert self.table is not None
        joint = "/".join(str(self.choices[p]) for p in self.ids)
        pay = self.table["payoffs"][joint]
        for p in self.ids:
            self.totals[p] += pay[p]
        moves = {p: self.choices[p] for p in self.ids}
        self.rounds.append({"moves": moves, "payoffs": dict(pay)})
        self.choices = {}
        n = len(self.rounds)
        label = "Final choice" if self.kind == "conversation" else f"Round {n}"
        if self.kind == "conversation" or n >= int(self.world.get("rounds", 1)):
            self.ended = True
        summary = f"{label}: " + ", ".join(f"{p} {moves[p]}" for p in self.ids)
        summary += " -> " + ", ".join(f"{p} {_num(pay[p])}" for p in self.ids)
        return {"rewards": dict(pay), "info": {"summary": summary, "round": self.rounds[-1]}}

    # ---- quiz questions (NCW-008..010) ----
    def _right(self, q: Dict[str, Any], answer: Any) -> bool:
        if q.get("type", "text") == "number":
            got, want = _number(answer), _number(q["answer"])
            tol = _number(q.get("tolerance", 0)) or 0.0
            return got is not None and want is not None and abs(got - want) <= tol
        accepted = [q["answer"], *(q.get("accept") or [])]
        return _norm(answer) in {_norm(a) for a in accepted}

    def _quiz_round(self) -> Dict[str, Any]:
        q = self._question()
        points = _number(q.get("points", 1)) or 0.0
        result = {}
        for p in self.ids:
            right = self._right(q, self.choices[p])
            result[p] = {"answer": self.choices[p], "right": right}
            if right:
                self.totals[p] += points
        self.answers.append(
            {"question": str(q["question"]), "answer": q["answer"], "players": result}
        )
        self.choices = {}
        if len(self.answers) >= len(self.questions):
            self.ended = True
        marks = "; ".join(
            f"{p} {json.dumps(result[p]['answer'], ensure_ascii=False)} "
            f"{'right' if result[p]['right'] else 'wrong'}"
            for p in self.ids
        )
        summary = f"Question {len(self.answers)} ({q['question']}): {marks} (answer: {q['answer']})"
        rewards = {p: points if result[p]["right"] else 0.0 for p in self.ids}
        return {"rewards": rewards, "info": {"summary": summary}}

    # ---- what a player sees ----
    def observe(self, agent: str) -> Dict[str, Any]:
        obs: Dict[str, Any] = {"you_are": agent}
        if self.kind == "matrix":
            obs.update(self._observe_matrix(agent))
        elif self.kind == "quiz":
            obs.update(self._observe_quiz(agent))
        else:
            obs.update(self._observe_conversation(agent))
        obs["view"] = self._text(agent, obs)
        return obs

    def _payoff_table(self) -> Dict[str, Dict[str, float]]:
        assert self.table is not None
        return {j: dict(v) for j, v in self.table["payoffs"].items()}

    def _observe_matrix(self, agent: str) -> Dict[str, Any]:
        rounds = int(self.world.get("rounds", 1))
        obs: Dict[str, Any] = {
            "round": min(len(self.rounds) + 1, rounds),
            "rounds": rounds,
            "players": list(self.ids),
            "your_moves": self._table_moves(agent),
            "payoffs": self._payoff_table(),
            "your_total": self.totals[agent],
        }
        if self.world.get("show_history", True):
            obs["history"] = [dict(r) for r in self.rounds]
        return obs

    def _observe_quiz(self, agent: str) -> Dict[str, Any]:
        obs: Dict[str, Any] = {"questions": len(self.questions)}
        if not self.ended:
            q = self._question()
            obs["question_number"] = len(self.answers) + 1
            obs["question"] = str(q["question"])
            if isinstance(q.get("choices"), list):
                obs["choices"] = [str(c) for c in q["choices"]]
            obs["answer_type"] = q.get("type", "text")
            if "points" in q:
                obs["points"] = _number(q["points"])
        if self.world.get("feedback", False):
            obs["your_score"] = self.totals[agent]
            obs["past"] = [
                {
                    "question": a["question"],
                    "your_answer": a["players"][agent]["answer"],
                    "right": a["players"][agent]["right"],
                    "answer": a["answer"],
                }
                for a in self.answers
            ]
        return obs

    def _observe_conversation(self, agent: str) -> Dict[str, Any]:
        roles = self.world.get("roles") or {}
        mine = roles.get(agent) or {}
        obs: Dict[str, Any] = {
            "your_role": mine.get("public", ""),
            "your_brief": mine.get("brief", ""),  # NCW-012: only this player's brief
            "others": {p: (roles.get(p) or {}).get("public", "") for p in self.ids if p != agent},
            "conversation": [dict(m) for m in self.talk],
            "turns_left": max(self.turns - sum(1 for m in self.talk if m["by"] == agent), 0),
        }
        if self.table is not None and self._deciding():
            obs["decide"] = True
            obs["your_moves"] = self._table_moves(agent)
            obs["payoffs"] = self._payoff_table()
        return obs

    def _text(self, agent: str, obs: Dict[str, Any]) -> str:
        """The observation as text, for people (the text view, NCW-017)."""
        lines: List[str] = []
        if self.kind == "matrix":
            lines.append(
                f"Round {obs['round']} of {obs['rounds']}. Your total: {_num(obs['your_total'])}."
            )
            for i, r in enumerate(obs.get("history", []), 1):
                moves = ", ".join(f"{p} {r['moves'][p]}" for p in self.ids)
                pay = ", ".join(f"{p} {_num(r['payoffs'][p])}" for p in self.ids)
                lines.append(f"Round {i}: {moves} -> {pay}")
            lines.append(f"Your moves: {', '.join(obs['your_moves'])}")
        elif self.kind == "quiz":
            if "question" in obs:
                lines.append(
                    f"Question {obs['question_number']} of {obs['questions']}: {obs['question']}"
                )
                if "choices" in obs:
                    lines.append("Choices: " + " | ".join(obs["choices"]))
            for a in obs.get("past", []):
                mark = "right" if a["right"] else f"wrong (answer: {a['answer']})"
                lines.append(f"- {a['question']}: you said {a['your_answer']}, {mark}")
        else:
            if obs["your_role"]:
                lines.append(f"Your role: {obs['your_role']}")
            lines.append(f"Your brief (only you see this): {obs['your_brief']}")
            for p, public in obs["others"].items():
                lines.append(f"{p}: {public}" if public else f"{p}: (no description)")
            lines.append("")
            for m in obs["conversation"]:
                lines.append(f"{m['by']}: {m['message']}")
            if obs.get("decide"):
                lines.append("")
                lines.append("The talking is over. Choose: " + ", ".join(obs["your_moves"]))
            else:
                lines.append(f"(your turns left: {obs['turns_left']})")
        return "\n".join(lines).strip()

    # ---- results ----
    def outcome(self) -> Dict[str, Any]:
        scores = {p: self.totals[p] for p in self.ids}
        out: Dict[str, Any] = {"winners": [], "scores": scores}
        if not (self.kind == "conversation" and self.table is None):
            best = max(scores.values())
            if len(set(scores.values())) > 1:
                out["winners"] = [p for p in self.ids if scores[p] == best]
        if self.kind == "quiz":  # NCW-010: accuracy for reports
            out["accuracy"] = {
                p: {
                    "correct": sum(1 for a in self.answers if a["players"][p]["right"]),
                    "asked": len(self.answers),
                    "wrong": [a["question"] for a in self.answers if not a["players"][p]["right"]],
                }
                for p in self.ids
            }
        return out


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


_CLASSES: Dict[str, Type[FileWorld]] = {}


def world_class(path: Any) -> Type[FileWorld]:
    """The world class for a world file (no code runs, NCW-003). Problems surface when it is
    created, with every field that is wrong."""
    full = Path(path).absolute().resolve()
    key = str(full)
    if key not in _CLASSES:
        _CLASSES[key] = type(f"WorldFile_{full.stem}", (FileWorld,), {"path": full})
    return _CLASSES[key]
