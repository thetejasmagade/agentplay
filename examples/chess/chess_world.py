# SPDX-License-Identifier: MIT
"""Chess for two agents, using the python-chess package for the rules.

First:  pip install chess

Built with the world helpers (SPEC-017): `TurnBased` for turns, `ChoiceMoves` for picking one
legal move. Each turn an agent sees the board, its legal moves and the last few moves, and
replies with one move in SAN ("e4", "Nf3", "O-O", "exd5", "e8=Q") or UCI ("e2e4", "e7e8q").

Config (all optional):
    players     the two agent ids, white first (default: [white, black])
    max_moves   moves per side before the game stops (default 60)
    at_limit    what a stopped game counts as: "draw" (default) or "material" (more wins)
    fen         a starting position (default: the normal start)

A win scores 1, a draw 0.5 each, a loss 0.
"""

from typing import Any, Dict, List, Optional, Tuple

import chess

from agentplaykit.worlds import ChoiceMoves, TurnBased

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
ENDINGS = {
    "CHECKMATE": "checkmate",
    "STALEMATE": "stalemate: a draw",
    "INSUFFICIENT_MATERIAL": "not enough material to checkmate: a draw",
    "SEVENTYFIVE_MOVES": "75 moves without a capture or pawn move: a draw",
    "FIVEFOLD_REPETITION": "the same position five times: a draw",
    "FIFTY_MOVES": "50 moves without a capture or pawn move: a draw",
    "THREEFOLD_REPETITION": "the same position three times: a draw",
}


class Chess(TurnBased, ChoiceMoves):
    name = "chess"
    version = "1"
    rounds = 60
    rules = (
        "Standard chess. White moves first. On your turn send exactly one move from "
        'legal_moves, for example {"action": "e4"} or {"action": "Nf3"}. On the board, '
        "capital letters are white, small letters black: K king, Q queen, R rook, B bishop, "
        "N knight, P pawn, and . is an empty square. Checkmate wins; stalemate, repetition, "
        "the 50-move rule and too little material are draws."
    )

    # ---- players and the move limit ----
    def agents(self) -> List[str]:
        return [str(n) for n in self.config.get("players") or ["white", "black"]]

    def max_rounds(self) -> Optional[int]:
        value = self.config.get("max_moves", self.rounds)
        return None if value is None else int(value)

    def setup(self, seed: int) -> None:
        self.board = chess.Board(self.config.get("fen", chess.STARTING_FEN))
        white, black = self.agents()
        self.colour = {white: chess.WHITE, black: chess.BLACK}
        self.ending = ""

    def my_turn(self, agent: str) -> bool:
        return self.colour.get(agent) == self.board.turn

    # ---- moves ----
    def legal(self, agent: str) -> List[Any]:
        if not self.my_turn(agent):
            return []
        return [self.board.san(m) for m in self.board.legal_moves]

    def match(self, agent: str, action: Any) -> Tuple[bool, Any]:
        """Accepts SAN ("Nf3", "0-0", "e8Q") and UCI in any case ("E2-E4"), read as SAN."""
        if self.my_turn(agent) and isinstance(action, str) and action.strip():
            text = action.strip().replace("0-0-0", "O-O-O").replace("0-0", "O-O")
            try:
                move = self.board.parse_san(text)
            except ValueError:
                try:
                    move = chess.Move.from_uci(text.replace("-", "").replace(" ", "").lower())
                except ValueError:
                    move = None
            if move is not None and move in self.board.legal_moves:
                return True, self.board.san(move)
        return super().match(agent, action)

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        self.board.push_san(move)
        outcome = self.board.outcome(claim_draw=True)
        if outcome is not None:
            why = ENDINGS.get(outcome.termination.name, outcome.termination.name.lower())
            if outcome.winner is None:
                self.ending = why
                self.finish([])
            else:
                self.ending = f"{why}: {agent} wins"
                self.finish([agent])
        elif self.done():  # the move limit
            self._at_limit()
        info: Dict[str, Any] = {"fen": self.board.fen()}
        if self.ending:
            info["ending"] = self.ending
        return info

    def material(self, colour: bool) -> int:
        return sum(len(self.board.pieces(p, colour)) * v for p, v in VALUE.items())

    def _at_limit(self) -> None:
        white, black = self.agents()
        mw, mb = self.material(chess.WHITE), self.material(chess.BLACK)
        if self.config.get("at_limit", "draw") == "material" and mw != mb:
            winner = white if mw > mb else black
            self.ending = f"move limit: {winner} wins on material ({mw} to {mb})"
            self.finish([winner])
        else:
            self.ending = f"move limit: a draw (material {mw} to {mb})"
            self.finish([])

    # ---- what each agent sees ----
    def observe(self, agent: str) -> Dict[str, Any]:
        me = self.colour.get(agent, chess.WHITE)
        rows = str(self.board).splitlines()
        picture = [f"{8 - i} {row}" for i, row in enumerate(rows)] + ["  a b c d e f g h"]
        last = []
        replay = chess.Board(self.config.get("fen", chess.STARTING_FEN))
        for m in self.board.move_stack:
            last.append(replay.san(m))
            replay.push(m)
        mine = self.my_turn(agent)
        return {
            "you_play": "white (capital letters)" if me == chess.WHITE else "black (small letters)",
            "board": picture,
            "fen": self.board.fen(),
            "your_turn": mine,
            "in_check": mine and self.board.is_check(),
            "last_moves": last[-6:],
            "legal_moves": self.legal(agent),
            "material": {"you": self.material(me), "opponent": self.material(not me)},
            "your_moves_left": self.moves_left(agent),
        }

    def outcome(self) -> Dict[str, Any]:
        players = self.agents()
        if self.winners:
            scores = {a: 1.0 if a in self.winners else 0.0 for a in players}
        else:
            scores = {a: 0.5 for a in players}
        return {"winners": list(self.winners), "scores": scores, "ending": self.ending}
