# SPDX-License-Identifier: MIT
"""OpenSpiel games as AgentPlay worlds (SPEC-028).

`world: {use: openspiel/kuhn_poker}` or `{use: openspiel, config: {game: ..., params: {...}}}`.
Needs the optional extra: pip install "agentplaykit[openspiel]".

Config:
    game: an OpenSpiel game name, such as "kuhn_poker"
    params: a map passed to OpenSpiel's load_game, such as {players: 3}
    players: the agent IDs in player order (filled in from the scenario)
"""

from __future__ import annotations

import contextlib
import difflib
import os
import random
import sys
from typing import Any, Dict, Iterator, List, Optional, Tuple

from agentplaykit.core import Environment

ADAPTER_VERSION = "1"
EXTRA_FIX = (
    'pip install "agentplaykit[openspiel]" (OpenSpiel needs Python 3.9 or newer on Linux and '
    "macOS, 3.11 or newer on Windows)"
)
CARDS_KUHN = ["Jack", "Queen", "King"]
CARDS_LEDUC = ["Jack", "Jack", "Queen", "Queen", "King", "King"]  # rank = card // 2


class OpenSpielError(Exception):
    """A config problem, with an error code and a fix (SPEC-023)."""

    def __init__(
        self, message: str, fix: str, code: str = "config.invalid", field: str = "config.game"
    ) -> None:
        super().__init__(message)
        self.fix = fix
        self.code = code
        self.field = field


def _pyspiel() -> Any:
    try:
        import pyspiel
    except ImportError as exc:  # OSP-002
        raise OpenSpielError(
            f"the openspiel world needs OpenSpiel, which is not installed ({exc})",
            EXTRA_FIX,
            "config.missing_extra",
            "use",
        ) from exc
    return pyspiel


def installed() -> bool:
    try:
        import pyspiel  # noqa: F401
    except ImportError:
        return False
    return True


def openspiel_version() -> str:
    try:
        from importlib import metadata

        return metadata.version("open_spiel")
    except Exception:
        return "unknown"


def game_names() -> List[str]:
    return sorted(g.short_name for g in _pyspiel().registered_games())


NO_MOVE_LIST = {"crossword"}  # games whose moves are structures, not a list of legal moves


def unplayable(game_type: Any) -> Optional[str]:
    """Why AgentPlay cannot play a game of this type (OSP-004), or None."""
    pyspiel = _pyspiel()
    if game_type.short_name in NO_MOVE_LIST:
        return "its moves are structures, not a list of legal moves"
    if game_type.dynamics == pyspiel.GameType.Dynamics.MEAN_FIELD:
        return "it is a mean-field game, with a population instead of players"
    if not (game_type.provides_observation_string or game_type.provides_information_state_string):
        return "it gives players no text to see (no observation or information-state string)"
    sampled = game_type.chance_mode == pyspiel.GameType.ChanceMode.SAMPLED_STOCHASTIC
    if sampled and "rng_seed" not in game_type.parameter_specification:
        return "its chance cannot be replayed from a seed (no rng_seed parameter)"
    return None


def load(game: Any, params: Any) -> Any:
    """The OpenSpiel game, or an OpenSpielError for an unknown name, bad params or a game
    AgentPlay cannot play (OSP-003, OSP-004)."""
    pyspiel = _pyspiel()
    if not isinstance(game, str) or not game:
        raise OpenSpielError(
            'the openspiel world needs "game", an OpenSpiel game name',
            'use "world: {use: openspiel/kuhn_poker}" or set config.game; '
            "`agentplaykit env list openspiel` lists the games",
        )
    names = game_names()
    if game not in names and game in FEATURED:  # left out of some platforms' packages
        raise OpenSpielError(
            f'"{game}" is not in this build of OpenSpiel ({openspiel_version()}): OpenSpiel\'s '
            "packages for some platforms leave out games that need extra libraries, such as "
            "hanabi on Windows",
            "play it on Linux or macOS, or build OpenSpiel with it",
        )
    if game not in names:
        match = difflib.get_close_matches(game, names, 1, 0.6)
        raise OpenSpielError(
            f'unknown OpenSpiel game "{game}"',
            (f'did you mean "{match[0]}"? ' if match else "")
            + "run `agentplaykit env list openspiel`",
        )
    if params is not None and not isinstance(params, dict):
        raise OpenSpielError(
            '"params" must be a map', "for example params: {players: 3}", field="config.params"
        )
    defaults = _defaults(game)
    known = ", ".join(f"{k}={v}" for k, v in sorted(defaults.items())) or "none"
    for name in params or {}:
        if defaults and name not in defaults:  # unknown when the game needs params to load
            match = difflib.get_close_matches(str(name), list(defaults), 1, 0.6)
            raise OpenSpielError(
                f'{game} has no parameter "{name}"',
                (f'did you mean "{match[0]}"? ' if match else "")
                + f"its parameters, with their defaults: {known}",
                field="config.params",
            )
    try:
        loaded = _load_game(pyspiel, game, dict(params or {}), names)
    except Exception as exc:  # pyspiel raises RuntimeError (or SpielError) for bad values
        raise OpenSpielError(
            f'OpenSpiel rejected the params for "{game}": {exc}',
            f"check the values; its parameters, with their defaults: {known}",
            field="config.params",
        ) from exc
    why = unplayable(loaded.get_type())
    if why:
        raise OpenSpielError(f'AgentPlay cannot play "{game}": {why}', "choose another game")
    return loaded


def _load_game(pyspiel: Any, game: str, params: Dict[str, Any], names: List[str]) -> Any:
    """load_game, taking a game parameter given as a plain name (`game: tic_tac_toe`) as
    OpenSpiel's nested form (`game: {name: tic_tac_toe}`)."""
    while True:
        try:
            with _quiet():
                return pyspiel.load_game(game, params)
        except Exception as exc:
            text = str(exc)
            fixed = False
            if "Expected type: kGame" in text:
                for key, value in params.items():
                    if isinstance(value, str) and value in names and f"parameter {key}." in text:
                        params[key], fixed = {"name": value}, True
            if not fixed:
                raise


def _defaults(game: str) -> Dict[str, Any]:
    try:
        with _quiet():
            return dict(_pyspiel().load_game(game).get_parameters())
    except Exception:
        return {}


@contextlib.contextmanager
def _quiet() -> Iterator[None]:
    """Silence what OpenSpiel's C++ code prints to stderr; its errors are raised as well."""
    try:
        sys.stderr.flush()
        saved = os.dup(2)
    except (OSError, ValueError):  # no real stderr (for example under pytest's capture)
        yield
        return
    read, write = os.pipe()  # a pipe, not a file (ENV-018); OpenSpiel's messages are short
    try:
        os.dup2(write, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(write)
        while os.read(read, 65536):  # discard what OpenSpiel printed
            pass
        os.close(read)


def config_problems(config: Dict[str, Any], agents: int) -> List[Tuple[str, str, str, str]]:
    """What `agentplaykit check` reports for an openspiel world: (field, message, fix, code)."""
    try:
        game = load(config.get("game"), config.get("params"))
    except OpenSpielError as exc:
        return [(exc.field, str(exc), exc.fix, exc.code)]
    problem = _count_problem(game, agents)
    return [("agents", problem[0], problem[1], "config.invalid")] if problem and agents else []


def _count_problem(game: Any, agents: int) -> Optional[Tuple[str, str]]:
    players = game.num_players()
    if agents == players:
        return None
    name = game.get_type().short_name
    fix = f"list {players} agents, one per player"
    if "players" in game.get_parameters():
        fix += f", or set params: {{players: {agents}}} if {name} allows {agents} players"
    return f"{name} has {players} players but the scenario lists {agents} agents", fix


# ---- featured games (OSP-009) ----


class Featured:
    """Written rules and a readable observation for one game."""

    rules = ""
    keep_view = True  # also show OpenSpiel's own text
    public_moves = False  # every player move is public: list them in the observation
    grid: Optional[Tuple[str, int, int]] = None

    def observe(self, world: OpenSpiel, player: int) -> Dict[str, Any]:
        return {}


class ConnectFour(Featured):
    rules = (
        "Connect Four on a board of 6 rows and 7 columns. Players take turns dropping a disc "
        "into a column; it falls to the lowest empty row. The first player (x) and the second "
        "(o) each try to get four of their discs in a row: across, up and down, or diagonally. "
        "A full board with no four in a row is a draw. A move is the column, such as x3 for "
        "player x in column 3 (columns 0 to 6, left to right). The board's top row is printed "
        "first."
    )
    keep_view = False
    grid = ("board", 6, 7)

    def observe(self, world: OpenSpiel, player: int) -> Dict[str, Any]:
        rows = [r for r in world.state.observation_string(player).splitlines() if r.strip()]
        cells = ["" if c == "." else c for row in rows for c in row.strip()]
        return {"you_play": "xo"[player], "board": cells}


class KuhnPoker(Featured):
    rules = (
        "Kuhn poker, a small poker game for two. The deck has three cards: Jack, Queen and King. "
        "Each player puts 1 chip in the pot and gets one card, which only they see. Then, "
        "starting with the first player, each may Pass or Bet 1 chip. If one bets, the other "
        "must Bet (call) or Pass (fold, and lose the pot). If both pass, or one bets and the "
        "other calls, the higher card wins the pot. You win what the other player put in. "
        "Bluffing with a Jack and catching bluffs are part of the game."
    )
    keep_view = False
    public_moves = True

    def observe(self, world: OpenSpiel, player: int) -> Dict[str, Any]:
        history = world.state.history()
        pot = 2 + sum(1 for m in world.moves if m["move"] == "Bet")
        return {"your_card": CARDS_KUHN[history[player]], "pot": pot}


class LeducPoker(Featured):
    rules = (
        "Leduc poker for two. The deck has six cards: two Jacks, two Queens and two Kings. Each "
        "player puts 1 chip in the pot and gets one private card. There are two betting rounds: "
        "Fold, Call (match the bet, or check when there is none) or Raise (2 chips in the first "
        "round, 4 in the second; at most two raises a round). After the first round, one public "
        "card is shown to both. At the showdown, a player whose card pairs the public card wins; "
        "otherwise the higher card wins; equal ranks split the pot. Folding loses the pot."
    )
    public_moves = True

    def observe(self, world: OpenSpiel, player: int) -> Dict[str, Any]:
        fields = _brackets(world.state.observation_string(player))
        out: Dict[str, Any] = {}
        if fields.get("Private", "").lstrip("-").isdigit() and int(fields["Private"]) >= 0:
            out["your_card"] = CARDS_LEDUC[int(fields["Private"])]
        if fields.get("Public", "").lstrip("-").isdigit() and int(fields["Public"]) >= 0:
            out["public_card"] = CARDS_LEDUC[int(fields["Public"])]
        if "Round" in fields:
            out["round"] = int(fields["Round"])
        if "Pot" in fields:
            out["pot"] = int(fields["Pot"])
        return out


class LiarsDice(Featured):
    rules = (
        "Liar's Dice. Each player rolls their dice in secret (faces 1 to 6). Players take turns "
        "bidding on all the dice in play, their own and the others': a bid such as 2-5 means "
        "'there are at least two dice showing 5'. Each bid must be higher than the last: more "
        "dice, or the same number of dice with a higher face. Instead of bidding, a player may "
        "call Liar on the last bid. Then all dice are shown: if the bid was true the caller "
        "loses, otherwise the bidder loses. A 6 counts as any face (it is wild)."
    )
    keep_view = False
    public_moves = True

    def observe(self, world: OpenSpiel, player: int) -> Dict[str, Any]:
        text = world.state.information_state_string(player).split()
        dice = int(world.game.get_parameters().get("numdice", 1))
        return {"your_dice": [int(d) for d in "".join(text[:1])[:dice]]}


class Goofspiel(Featured):
    rules = (
        "Goofspiel, a bidding game. Each player has the cards 1 to N. Each turn a point card is "
        "turned up, and every player bids one of their cards for it at the same time. The "
        "highest bid wins the point card's value; on a tie nobody does. Bid cards are used up. "
        "The player with the most points at the end wins. A move is a bid such as "
        "[P0]Bid: 5 (P0 is the first player)."
    )


class Battleship(Featured):
    rules = (
        "Battleship for two. First each player places their ships on their own 10x10 board, one "
        "at a time, horizontally or vertically, without overlapping. Then the players take turns "
        "shooting at a cell of the other's board, and learn whether it hit. A ship is sunk when "
        "all its cells are hit. Sinking the other's ships wins; after the last shot, the player "
        "who sank more wins. You see your own ships and where your shots hit or missed, never "
        "the other's ships."
    )


class Hanabi(Featured):
    rules = (
        "Hanabi, a cooperative card game: all players win or lose together. Cards have a colour "
        "(R, Y, G, W, B) and a rank (1 to 5). You see everyone's cards except your own (XX). "
        "On your turn: play a card (it must be the next rank of its colour's firework, or you "
        "lose a life token), discard a card (regaining an info token), or spend an info token "
        "to tell another player all their cards of one colour or one rank (Reveal). The score "
        "is the sum of the fireworks' heights when the deck runs out or all lives are lost. "
        "Chat would break the game: give hints only with Reveal moves."
    )


class Matrix(Featured):
    """One-shot matrix games (`matrix_*`): both choose at once; the payoff table is public."""

    keep_view = False

    def observe(self, world: OpenSpiel, player: int) -> Dict[str, Any]:
        return {"payoffs": world.payoffs()}


class PrisonersDilemma(Matrix):
    rules = (
        "The Prisoner's Dilemma, played once. Both players choose Cooperate or Defect at the "
        "same time. Both cooperating pays each more than both defecting, but whatever the other "
        "does, defecting pays you more. Your observation has the payoff table: "
        "'Cooperate/Defect': [0, 10]' means the first player cooperated and the second "
        "defected, and they got 0 and 10."
    )


FEATURED: Dict[str, Featured] = {
    "connect_four": ConnectFour(),
    "kuhn_poker": KuhnPoker(),
    "leduc_poker": LeducPoker(),
    "liars_dice": LiarsDice(),
    "goofspiel": Goofspiel(),
    "battleship": Battleship(),
    "hanabi": Hanabi(),
    "matrix_pd": PrisonersDilemma(),
}


def featured(game: str) -> Optional[Featured]:
    if game in FEATURED:
        return FEATURED[game]
    return Matrix() if game.startswith("matrix_") else None


def _brackets(text: str) -> Dict[str, str]:
    """'[Round 1][Pot: 2]' -> {"Round": "1", "Pot": "2"}."""
    out: Dict[str, str] = {}
    for part in text.replace("]", "").split("["):
        name, sep, value = part.partition(":")
        if sep:
            out[name.strip()] = value.strip()
        elif part.strip():
            words = part.split()
            out[words[0]] = " ".join(words[1:])
    return out


def generic_rules(game: Any) -> str:
    """Rules built from the game type (OSP-010)."""
    pyspiel = _pyspiel()
    t = game.get_type()
    sim = t.dynamics == pyspiel.GameType.Dynamics.SIMULTANEOUS
    parts = [
        f"{t.long_name} (OpenSpiel game {t.short_name}) for {game.num_players()} players.",
        "All players choose at the same time each turn." if sim else "Players take turns.",
    ]
    if t.chance_mode != pyspiel.GameType.ChanceMode.DETERMINISTIC:
        parts.append("Chance plays a part (cards are dealt or dice rolled).")
    if t.information != pyspiel.GameType.Information.PERFECT_INFORMATION:
        parts.append("Some information is hidden: you see only your own view.")
    if t.utility == pyspiel.GameType.Utility.IDENTICAL:
        parts.append("All players share the same score: it is a cooperative game.")
    parts.append(
        "Your view is the game's own text for your seat, and your legal moves are listed every "
        "turn: reply with one of them exactly. AgentPlay has no written rules for this game."
    )
    if game.max_game_length() > 0:
        parts.append(f"A game lasts at most {game.max_game_length()} moves.")
    return " ".join(parts)


class OpenSpiel(Environment):
    """Any OpenSpiel game: its players see only what OpenSpiel says they may see (SPEC-028)."""

    name = "openspiel"
    version = ADAPTER_VERSION
    seats_from_scenario = True  # the scenario fills in config.players (OSP-005)

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        self.game = load(self.config.get("game"), self.config.get("params"))
        pyspiel = _pyspiel()
        self.pyspiel = pyspiel
        self.game_name: str = self.game.get_type().short_name
        n = self.game.num_players()
        ids = self.config.get("players")
        if ids is None:
            ids = [f"p{i}" for i in range(n)]
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise OpenSpielError('"players" must be a list of agent IDs', "list one ID per player")
        problem = _count_problem(self.game, len(ids))
        if problem:
            raise OpenSpielError(*problem)
        self.ids: List[str] = list(ids)
        t = self.game.get_type()
        self.simultaneous = t.dynamics == pyspiel.GameType.Dynamics.SIMULTANEOUS
        self.featured = featured(self.game_name)
        self.rules = (self.featured.rules if self.featured else "") or generic_rules(self.game)
        # params in the name keep reports from mixing, say, 6- and 13-card goofspiel (OSP-014)
        given = self.config.get("params")
        self.name = f"openspiel/{self.game}" if given else f"openspiel/{self.game_name}"
        self.version = f"{ADAPTER_VERSION}+openspiel-{openspiel_version()}"
        if self.featured and self.featured.grid:
            key, rows, cols = self.featured.grid
            self.view = {"type": "grid", "key": key, "rows": rows, "cols": cols}
        elif not self.featured or self.featured.keep_view:
            self.view = {"type": "text", "key": "view"}  # OSP-012
        if self.game_name == "hanabi":
            self.chat = False  # chat would let players tell each other their cards

    # ---- state ----
    def reset(self, seed: int) -> None:
        self.rng = random.Random(seed)
        if self._sampled():  # chance inside OpenSpiel: seed it from the run's seed (OSP-007)
            params = dict(self.game.get_parameters())
            params["rng_seed"] = seed % (2**31 - 1)
            with _quiet():
                self.game = self.pyspiel.load_game(self.game_name, params)
        self.state = self.game.new_initial_state()
        self.choices: Dict[int, int] = {}
        self.moves: List[Dict[str, Any]] = []
        self.decisions = 0
        self._chance()

    def _chance(self) -> None:
        """Resolve chance nodes from the run's seed (OSP-007)."""
        while self.state.is_chance_node():
            outcomes = self.state.chance_outcomes()
            pick, total = self.rng.random(), 0.0
            action = outcomes[-1][0]
            for a, p in outcomes:
                total += p
                if pick < total:
                    action = a
                    break
            self.state.apply_action(action)

    def _sampled(self) -> bool:
        t = self.game.get_type()
        return bool(
            t.chance_mode == self.pyspiel.GameType.ChanceMode.SAMPLED_STOCHASTIC
            and "rng_seed" not in (self.config.get("params") or {})
        )

    def agents(self) -> List[str]:
        return list(self.ids)

    def done(self) -> bool:
        return bool(self.state.is_terminal())

    def _players(self) -> List[int]:
        if self.state.is_terminal():
            return []
        if self.state.is_simultaneous_node():
            return [
                p
                for p in range(len(self.ids))
                if self.state.legal_actions(p) and p not in self.choices
            ]
        return [self.state.current_player()]

    def to_act(self) -> List[str]:
        return [self.ids[p] for p in self._players()]

    # ---- what a player sees (OSP-008) ----
    def _view(self, player: int) -> str:
        t = self.game.get_type()
        if t.provides_observation_string:
            return str(self.state.observation_string(player))
        return str(self.state.information_state_string(player))

    def observe(self, agent: str) -> Dict[str, Any]:
        player = self.ids.index(agent)
        obs: Dict[str, Any] = {"game": self.game_name, "you_are": f"{agent} (player {player})"}
        if not self.featured or self.featured.keep_view:
            obs["view"] = self._view(player)
        if self.featured:
            obs.update(self.featured.observe(self, player))
            if self.featured.public_moves:
                obs["moves_so_far"] = [dict(m) for m in self.moves]
        if self.game.max_game_length() > 0:
            obs["moves_left"] = max(self.game.max_game_length() - self.decisions, 0)
        return obs

    def _labels(self, player: int) -> List[Tuple[str, int]]:
        """(label, action id) for each legal move: OpenSpiel's text, made unique (OSP-011)."""
        legal = self.state.legal_actions(player)
        texts = [str(self.state.action_to_string(player, a)) for a in legal]
        counts: Dict[str, int] = {}
        for t in texts:
            counts[t] = counts.get(t, 0) + 1
        return [(t if counts[t] == 1 else f"{a}: {t}", a) for t, a in zip(texts, legal)]

    def actions(self, agent: str) -> List[str]:
        if agent not in self.to_act():
            return []
        return [label for label, _ in self._labels(self.ids.index(agent))]

    def check(self, agent: str, action: Any) -> Optional[str]:
        labels = [label for label, _ in self._labels(self.ids.index(agent))]
        if action in labels:
            return None
        shown = " ".join(labels[:30]) + (f" ... ({len(labels)} in all)" if len(labels) > 30 else "")
        return f"{action!r} is not a legal move; legal moves: {shown}"

    def apply(self, agent: str, action: Any) -> Optional[Dict[str, Any]]:
        player = self.ids.index(agent)
        chosen = dict(self._labels(player))[action]
        if self.state.is_simultaneous_node():
            self.choices[player] = chosen
            if self._players():
                return None
            joint = [self.choices.get(p, self._default(p)) for p in range(len(self.ids))]
            self.choices = {}
            self.state.apply_actions(joint)
        else:
            self.moves.append({"by": agent, "move": action})
            self.state.apply_action(chosen)
        self.decisions += 1
        self._chance()
        rewards = self.state.rewards()
        if any(rewards):
            return {"rewards": {self.ids[p]: float(r) for p, r in enumerate(rewards)}}
        return None

    def _default(self, player: int) -> int:
        legal = self.state.legal_actions(player)
        return int(legal[0]) if legal else int(self.pyspiel.INVALID_ACTION)

    # ---- results (OSP-013, OSP-014) ----
    def outcome(self) -> Dict[str, Any]:
        returns = [float(r) for r in self.state.returns()]
        scores = {self.ids[p]: r for p, r in enumerate(returns)}
        best = max(returns)
        winners = [] if len(set(returns)) == 1 else [i for i, r in scores.items() if r == best]
        out: Dict[str, Any] = {"winners": winners, "scores": scores}
        t = self.game.get_type()
        if t.information != self.pyspiel.GameType.Information.PERFECT_INFORMATION:
            out["revealed"] = str(self.state)  # the game is over: show what was hidden
        return out

    def describe(self) -> Dict[str, Any]:
        d = super().describe()
        d["params"] = dict(self.game.get_parameters())
        d["utility"] = {
            "ZERO_SUM": "zero_sum",
            "CONSTANT_SUM": "constant_sum",
            "GENERAL_SUM": "general_sum",
            "IDENTICAL": "identical",
        }.get(self.game.get_type().utility.name, "general_sum")
        return d

    def payoffs(self) -> Dict[str, List[float]]:
        """A one-shot matrix game's table: "first's move/second's move" -> [their payoffs]."""
        table: Dict[str, List[float]] = {}
        state = self.game.new_initial_state()
        a0, a1 = state.legal_actions(0), state.legal_actions(1)
        for x in a0:
            for y in a1:
                s = self.game.new_initial_state()
                s.apply_actions([x, y])
                key = f"{state.action_to_string(0, x)}/{state.action_to_string(1, y)}"
                table[key] = [float(v) for v in s.returns()]
        return table


def catalogue() -> List[Dict[str, Any]]:
    """Every OpenSpiel game, for `env list openspiel` (OSP-016)."""
    pyspiel = _pyspiel()
    rows = []
    for t in sorted(pyspiel.registered_games(), key=lambda t: t.short_name):
        why = unplayable(t)
        needs = None
        if why is None:
            try:
                with _quiet():
                    pyspiel.load_game(t.short_name)
            except Exception as exc:  # a wrapper game, or one with a required parameter
                needs = str(exc).strip().splitlines()[-1][:80]
        rows.append(
            {
                "name": t.short_name,
                "long_name": t.long_name,
                "featured": t.short_name in FEATURED,
                "playable": why is None,
                "why": why,
                "needs_params": needs,
            }
        )
    return rows
