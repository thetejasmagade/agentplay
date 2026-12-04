# SPDX-License-Identifier: MIT
"""Chess for two agents (SPEC-024), with a small rules engine of its own (ADR-0013).

The engine covers every rule: castling, en passant, promotion, check, checkmate, stalemate,
threefold repetition, the fifty-move rule and insufficient material, plus SAN and FEN. It is
checked against the published perft counts. Its analyst (SPEC-022 STR-013) values moves
with a short search, for the `strategy` evaluator; agents never see it during a game.

Config (all optional):
    players     the two agent ids, white first (default [white, black])
    max_moves   moves per side before the game stops (default 60; null for no limit)
    at_limit    what a stopped game counts as: "draw" (default) or "material"
    fen         a starting position (default: the normal start)
    talk        true: ask each player to send its opponent one short message every move
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from agentplaykit.core import Analyst
from agentplaykit.worlds import ChoiceMoves, TurnBased

FILES = "abcdefgh"
START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
KNIGHT = ((1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2))
KING = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))
DIAGONAL = ((1, 1), (1, -1), (-1, 1), (-1, -1))
STRAIGHT = ((1, 0), (-1, 0), (0, 1), (0, -1))
VALUE = {"P": 1, "N": 3, "B": 3, "R": 5, "Q": 9, "K": 0}
PROMOTIONS = ("q", "r", "b", "n")
SYMBOLS = dict(zip("KQRBNPkqrbnp", "♔♕♖♗♘♙♚♛♜♝♞♟"))  # for the viewer's board
Move = Tuple[int, int, Optional[str]]  # from square, to square, promotion (q, r, b or n)


def square(name: str) -> int:
    """`e4` -> 28 (a1 is 0, h8 is 63)."""
    return FILES.index(name[0]) + 8 * (int(name[1]) - 1)


def square_name(i: int) -> str:
    return FILES[i % 8] + str(i // 8 + 1)


def colour(piece: Optional[str]) -> Optional[str]:
    return None if piece is None else ("w" if piece.isupper() else "b")


def other(side: str) -> str:
    return "b" if side == "w" else "w"


def uci(move: Move) -> str:
    return square_name(move[0]) + square_name(move[1]) + (move[2] or "")


class Position:
    """A chess position: the board, whose turn, castling rights, en passant and the clocks."""

    def __init__(self, fen: str = START) -> None:
        parts = fen.split()
        if len(parts) == 4:  # the clocks are optional
            parts += ["0", "1"]
        if len(parts) != 6:
            raise ValueError("a FEN has 6 fields: pieces, turn, castling, en passant, clocks")
        rows, turn, castling, ep, half, full = parts
        ranks = rows.split("/")
        if len(ranks) != 8:
            raise ValueError("a FEN board has 8 ranks separated by /")
        self.board: List[Optional[str]] = [None] * 64
        for r, row in enumerate(ranks):
            f = 0
            for ch in row:
                if ch.isdigit():
                    f += int(ch)
                elif ch.upper() in VALUE and f < 8:
                    self.board[(7 - r) * 8 + f] = ch
                    f += 1
                else:
                    raise ValueError(f"unexpected {ch!r} in rank {8 - r} of the FEN")
            if f != 8:
                raise ValueError(f"rank {8 - r} of the FEN does not have 8 squares")
        if self.board.count("K") != 1 or self.board.count("k") != 1:
            raise ValueError("a FEN needs exactly one white king (K) and one black king (k)")
        if turn not in ("w", "b"):
            raise ValueError('the FEN turn must be "w" or "b"')
        if castling != "-" and (not set(castling) <= set("KQkq") or not castling):
            raise ValueError('the FEN castling field must be "-" or letters from KQkq')
        if ep != "-" and not re.fullmatch(r"[a-h][36]", ep):
            raise ValueError('the FEN en passant field must be "-" or a square on rank 3 or 6')
        if not (half.isdigit() and full.isdigit()):
            raise ValueError("the FEN move clocks must be whole numbers")
        self.turn = turn
        self.castling = "" if castling == "-" else castling
        self.ep: Optional[int] = None if ep == "-" else square(ep)
        self.halfmove, self.fullmove = int(half), int(full)
        self._legal: Optional[List[Move]] = None
        self._san: Dict[Move, str] = {}

    def copy(self) -> Position:
        new = Position.__new__(Position)
        new.board = list(self.board)
        new.turn, new.castling, new.ep = self.turn, self.castling, self.ep
        new.halfmove, new.fullmove = self.halfmove, self.fullmove
        new._legal, new._san = None, {}
        return new

    # ---- FEN ----
    def fen(self) -> str:
        rows = []
        for r in range(7, -1, -1):
            row, empty = "", 0
            for f in range(8):
                piece = self.board[r * 8 + f]
                if piece is None:
                    empty += 1
                else:
                    row += (str(empty) if empty else "") + piece
                    empty = 0
            rows.append(row + (str(empty) if empty else ""))
        ep = square_name(self.ep) if self.ep is not None else "-"
        castling = self.castling or "-"
        return f"{'/'.join(rows)} {self.turn} {castling} {ep} {self.halfmove} {self.fullmove}"

    def key(self) -> str:
        """The position for repetition: pieces, turn, castling, and en passant when it can be
        taken."""
        ep = "-"
        if self.ep is not None and any(
            m[1] == self.ep and self._is_pawn(m[0]) for m in self.legal()
        ):
            ep = square_name(self.ep)
        return " ".join(self.fen().split()[:3] + [ep])

    def _is_pawn(self, sq: int) -> bool:
        return (self.board[sq] or "").upper() == "P"

    # ---- attacks ----
    def attacked(self, sq: int, by: str) -> bool:
        """Whether side `by` attacks square `sq`."""
        f, r = sq % 8, sq // 8
        pawn, dr = ("P", -1) if by == "w" else ("p", 1)
        white = by == "w"
        for df in (-1, 1):
            ff, rr = f + df, r + dr
            if 0 <= ff < 8 and 0 <= rr < 8 and self.board[rr * 8 + ff] == pawn:
                return True
        for steps, kind in ((KNIGHT, "N"), (KING, "K")):
            for df, dr2 in steps:
                ff, rr = f + df, r + dr2
                if 0 <= ff < 8 and 0 <= rr < 8:
                    p = self.board[rr * 8 + ff]
                    if p is not None and p.isupper() == white and p.upper() == kind:
                        return True
        for lines, kinds in ((STRAIGHT, "RQ"), (DIAGONAL, "BQ")):
            for df, dr2 in lines:
                ff, rr = f + df, r + dr2
                while 0 <= ff < 8 and 0 <= rr < 8:
                    p = self.board[rr * 8 + ff]
                    if p is not None:
                        if p.isupper() == white and p.upper() in kinds:
                            return True
                        break
                    ff, rr = ff + df, rr + dr2
        return False

    def king(self, side: str) -> int:
        return self.board.index("K" if side == "w" else "k")

    def in_check(self) -> bool:
        return self.attacked(self.king(self.turn), other(self.turn))

    # ---- moves ----
    def _pseudo(self, noisy_only: bool = False) -> List[Move]:
        """Moves that follow the pieces' patterns, before checking the king is safe.

        `noisy_only`: only captures of a piece and promotions, in the same order."""
        moves: List[Move] = []
        side = self.turn
        white = side == "w"
        for s, p in enumerate(self.board):
            if p is None or p.isupper() != white:
                continue
            f, r = s % 8, s // 8
            kind = p.upper()
            if kind == "P":
                step, start, last = (8, 1, 7) if side == "w" else (-8, 6, 0)
                one = s + step
                if self.board[one] is None:
                    if one // 8 == last:
                        moves += [(s, one, x) for x in PROMOTIONS]
                    elif noisy_only:
                        pass
                    else:
                        moves.append((s, one, None))
                        if r == start and self.board[one + step] is None:
                            moves.append((s, one + step, None))
                for df in (-1, 1):
                    if not 0 <= f + df < 8:
                        continue
                    t = one + df
                    target = self.board[t]
                    if (target is not None and target.isupper() != white) or (
                        t == self.ep and not noisy_only
                    ):
                        if t // 8 == last:
                            moves += [(s, t, x) for x in PROMOTIONS]
                        else:
                            moves.append((s, t, None))
            elif kind in "NK":
                for df, dr in KNIGHT if kind == "N" else KING:
                    ff, rr = f + df, r + dr
                    if 0 <= ff < 8 and 0 <= rr < 8:
                        target = self.board[rr * 8 + ff]
                        if target is None:
                            if not noisy_only:
                                moves.append((s, rr * 8 + ff, None))
                        elif target.isupper() != white:
                            moves.append((s, rr * 8 + ff, None))
            else:
                lines = {"B": DIAGONAL, "R": STRAIGHT, "Q": DIAGONAL + STRAIGHT}[kind]
                for df, dr in lines:
                    ff, rr = f + df, r + dr
                    while 0 <= ff < 8 and 0 <= rr < 8:
                        t = rr * 8 + ff
                        target = self.board[t]
                        if target is None:
                            if not noisy_only:
                                moves.append((s, t, None))
                        else:
                            if target.isupper() != white:
                                moves.append((s, t, None))
                            break
                        ff, rr = ff + df, rr + dr
        return moves

    def _castles(self) -> List[Move]:
        side = self.turn
        rank, rights, king, rook = (0, "KQ", "K", "R") if side == "w" else (56, "kq", "k", "r")
        if self.board[rank + 4] != king or self.in_check():
            return []
        enemy = other(side)
        out: List[Move] = []
        if rights[0] in self.castling and self.board[rank + 7] == rook:
            path = (rank + 5, rank + 6)
            if all(self.board[i] is None for i in path) and not any(
                self.attacked(i, enemy) for i in path
            ):
                out.append((rank + 4, rank + 6, None))
        if rights[1] in self.castling and self.board[rank] == rook:
            between = (rank + 1, rank + 2, rank + 3)
            if all(self.board[i] is None for i in between) and not any(
                self.attacked(i, enemy) for i in (rank + 2, rank + 3)
            ):
                out.append((rank + 4, rank + 2, None))
        return out

    def play(self, move: Move) -> Position:
        """The position after `move`, which must be legal."""
        f, t, promo = move
        new = self.copy()
        b = new.board
        piece = b[f]
        assert piece is not None
        kind, side = piece.upper(), self.turn
        capture = b[t] is not None
        if kind == "P" and t == self.ep and b[t] is None:  # en passant
            b[t - 8 if side == "w" else t + 8] = None
            capture = True
        b[t], b[f] = piece, None
        if promo:
            b[t] = promo.upper() if side == "w" else promo
        if kind == "K" and abs(t - f) == 2:  # castling moves the rook too
            rook_from, rook_to = (t + 1, t - 1) if t > f else (t - 2, t + 1)
            b[rook_to], b[rook_from] = b[rook_from], None
        rights = new.castling
        if kind == "K":
            for letter in "KQ" if side == "w" else "kq":
                rights = rights.replace(letter, "")
        for corner, letter in ((0, "Q"), (7, "K"), (56, "q"), (63, "k")):
            if corner in (f, t):
                rights = rights.replace(letter, "")
        new.castling = rights
        new.ep = (f + t) // 2 if kind == "P" and abs(t - f) == 16 else None
        new.halfmove = 0 if kind == "P" or capture else self.halfmove + 1
        new.fullmove = self.fullmove + (1 if side == "b" else 0)
        new.turn = other(side)
        return new

    def _safe(self, move: Move) -> bool:
        after = self.play(move)
        return not after.attacked(after.king(self.turn), after.turn)

    def legal(self) -> List[Move]:
        if self._legal is None:
            self._legal = [m for m in self._pseudo() if self._safe(m)] + self._castles()
        return self._legal

    def noisy(self) -> List[Move]:
        """The legal captures and promotions, in the order `legal()` lists them."""
        if self._legal is not None:
            return [m for m in self._legal if self.board[m[1]] is not None or m[2]]
        return [m for m in self._pseudo(noisy_only=True) if self._safe(m)]

    def any_legal(self) -> bool:
        if self._legal is not None:
            return bool(self._legal)
        return any(self._safe(m) for m in self._pseudo()) or bool(self._castles())

    def checkmate(self) -> bool:
        return self.in_check() and not self.any_legal()

    # ---- notation ----
    def san(self, move: Move) -> str:
        if move in self._san:
            return self._san[move]
        f, t, promo = move
        piece = self.board[f]
        assert piece is not None
        kind = piece.upper()
        if kind == "K" and abs(t - f) == 2:
            text = "O-O" if t > f else "O-O-O"
        else:
            capture = self.board[t] is not None or (kind == "P" and t == self.ep)
            if kind == "P":
                text = (FILES[f % 8] + "x" if capture else "") + square_name(t)
                text += "=" + promo.upper() if promo else ""
            else:
                rivals = [
                    m[0]
                    for m in self.legal()
                    if m[1] == t and m[0] != f and (self.board[m[0]] or "").upper() == kind
                ]
                hint = ""
                if rivals:
                    if all(r % 8 != f % 8 for r in rivals):
                        hint = FILES[f % 8]
                    elif all(r // 8 != f // 8 for r in rivals):
                        hint = str(f // 8 + 1)
                    else:
                        hint = square_name(f)
                text = kind + hint + ("x" if capture else "") + square_name(t)
        after = self.play(move)
        if after.in_check():
            text += "#" if not after.any_legal() else "+"
        self._san[move] = text
        return text

    def parse(self, text: str) -> Optional[Move]:
        """A legal move from SAN or UCI, forgiving common variations (CHS-004)."""
        raw = text.strip()
        flat = re.sub(r"[\s\-]", "", raw).lower()
        for m in self.legal():
            if uci(m) == flat:
                return m
        plain = _plain(raw)
        exact = [m for m in self.legal() if _plain(self.san(m)) == plain]
        if len(exact) == 1:
            return exact[0]
        loose = [m for m in self.legal() if _plain(self.san(m)).lower() == plain.lower()]
        return loose[0] if len(loose) == 1 else None

    # ---- the end of a game ----
    def insufficient(self) -> bool:
        """Kings only, or a king and one bishop or knight against a bare king."""
        rest = [p.upper() for p in self.board if p is not None and p.upper() != "K"]
        return not rest or (len(rest) == 1 and rest[0] in "BN")

    def material(self, side: str) -> int:
        return sum(VALUE[p.upper()] for p in self.board if p is not None and colour(p) == side)

    # ---- pictures ----
    def rows(self) -> List[str]:
        out = []
        for r in range(7, -1, -1):
            out.append(f"{r + 1} " + " ".join(self.board[r * 8 + f] or "." for f in range(8)))
        out.append("  " + " ".join(FILES))
        return out

    def squares(self) -> List[Optional[str]]:
        """The 64 squares from a8 to h1, row by row, with chess symbols, for the viewer."""
        out: List[Optional[str]] = []
        for r in range(7, -1, -1):
            for f in range(8):
                piece = self.board[r * 8 + f]
                out.append(SYMBOLS[piece] if piece else None)
        return out


def _plain(text: str) -> str:
    """SAN without check marks, annotations or `=`, with 0-0 read as O-O."""
    text = text.strip().replace("0-0-0", "O-O-O").replace("0-0", "O-O")
    return re.sub(r"[+#!?=\s]", "", text)


def perft(position: Position, depth: int) -> int:
    """The number of move sequences of `depth` from `position` (CHS-002)."""
    if depth == 0:
        return 1
    moves = position.legal()
    if depth == 1:
        return len(moves)
    return sum(perft(position.play(m), depth - 1) for m in moves)


# ---------------- the analyst (SPEC-022 STR-013 to STR-015) ----------------

MATE = 100.0
INFINITY = 1e9
CAPTURE_LIMIT = 4  # captures and promotions followed after the fixed depth
BONUS_CAP = 0.5  # positional bonuses per side, in pawns
CENTRE = {square(n) for n in ("d4", "e4", "d5", "e5")}
NEAR_CENTRE = {square(f + r) for f in "cdef" for r in "3456"} - CENTRE


def _bonus(board: List[Optional[str]], side: str) -> float:
    """Small bonuses for central and advanced pieces, at most BONUS_CAP for a side."""
    total = 0.0
    for i, piece in enumerate(board):
        if piece is None or colour(piece) != side or piece.upper() == "K":
            continue
        total += 0.05 if i in CENTRE else 0.02 if i in NEAR_CENTRE else 0.0
        if piece.upper() == "P":
            rank = i // 8 if side == "w" else 7 - i // 8
            total += 0.02 * max(0, rank - 1)
    return min(total, BONUS_CAP)


def evaluate(pos: Position) -> float:
    """The position for the side to move: material plus small bonuses, in pawns.

    One pass over the board; the same sums, in the same order, as `material` and `_bonus`."""
    material = {"w": 0, "b": 0}
    bonus = {"w": 0.0, "b": 0.0}
    for i, piece in enumerate(pos.board):
        if piece is None:
            continue
        side = "w" if piece.isupper() else "b"
        kind = piece.upper()
        material[side] += VALUE[kind]
        if kind == "K":
            continue
        bonus[side] += 0.05 if i in CENTRE else 0.02 if i in NEAR_CENTRE else 0.0
        if kind == "P":
            rank = i // 8 if side == "w" else 7 - i // 8
            bonus[side] += 0.02 * max(0, rank - 1)
    me, them = pos.turn, other(pos.turn)
    return material[me] - material[them] + min(bonus[me], BONUS_CAP) - min(bonus[them], BONUS_CAP)


def _ordered(pos: Position, moves: List[Move]) -> List[Move]:
    """A fixed order: the biggest captures first, then promotions, then the rest as generated."""

    def key(m: Move) -> int:
        victim = pos.board[m[1]]
        return -(VALUE[victim.upper()] * 10 if victim else 0) - (9 if m[2] else 0)

    return sorted(moves, key=key)


def _captures(pos: Position, alpha: float, beta: float, left: int) -> float:
    stand = evaluate(pos)
    if left == 0 or stand >= beta:
        return stand
    alpha = max(alpha, stand)
    noisy = pos.noisy()
    for m in _ordered(pos, noisy):
        value = -_captures(pos.play(m), -beta, -alpha, left - 1)
        if value >= beta:
            return value
        alpha = max(alpha, value)
    return alpha


def search(pos: Position, depth: int, alpha: float, beta: float, ply: int) -> float:
    """Alpha-beta to a fixed depth, then captures only (STR-013). No clock: depth and the
    capture limit bound the work, so every machine gets the same values (STR-014)."""
    # At a leaf, only whether any move is legal matters: listing them all costs far more.
    moves = pos.legal() if depth > 0 else []
    if not (moves or (depth == 0 and pos.any_legal())):
        return -(MATE - ply) if pos.in_check() else 0.0
    if pos.halfmove >= 100 or pos.insufficient():
        return 0.0
    if depth == 0:
        return _captures(pos, alpha, beta, CAPTURE_LIMIT)
    best = -INFINITY
    for m in _ordered(pos, moves):
        value = -search(pos.play(m), depth - 1, -beta, -alpha, ply + 1)
        best = max(best, value)
        alpha = max(alpha, value)
        if alpha >= beta:
            break
    return best


def near_best(fen: str, depth: int, margin: float) -> Dict[str, float]:
    """The legal moves (in SAN) whose value at `depth` is within `margin` of the best, with
    their values rounded as the analyst rounds them (SPEC-026 OPP-002).

    The same values as `ChessAnalyst`, found faster: moves are tried best first (by a one
    half-move search), and a move that cannot come within `margin` of the best so far is cut
    off early instead of valued exactly. A cut-off move is at least `margin + 0.1` worse than
    the best, so after rounding it would not be within `margin` either.
    """
    pos = Position(fen)
    moves = pos.legal()
    if depth > 1:
        quick = {m: -search(pos.play(m), 0, -INFINITY, INFINITY, 1) for m in moves}
        moves = sorted(moves, key=lambda m: -quick[m])
    best = -INFINITY
    exact: Dict[Move, float] = {}
    for m in moves:
        floor = best - margin - 0.1 if best > -INFINITY else -INFINITY
        value = -search(pos.play(m), depth - 1, -INFINITY, -floor, 1)
        if value > floor:
            exact[m] = value
            best = max(best, value)
    top = round(best + 0.0, 1)
    return {
        pos.san(m): round(v + 0.0, 1) or 0.0
        for m, v in exact.items()
        if round(v + 0.0, 1) >= top - margin - 1e-9
    }


def to_cell(sq: int) -> int:
    """A square's index in `squares` (a8 first, h1 last)."""
    return (7 - sq // 8) * 8 + sq % 8


class ChessAnalyst(Analyst):
    """Values each legal move in pawns with a `depth` half-move search (default 2)."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        depth = self.config.get("depth", 2)
        if not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= 4:
            raise ValueError('chess analyst "depth" must be a whole number from 1 to 4')
        self.depth = depth

    def legal(self, observation: Dict[str, Any]) -> List[Any]:
        pos = Position(str(observation["fen"]))
        return [pos.san(m) for m in pos.legal()]

    def values(self, observation: Dict[str, Any], legal_actions: List[Any]) -> Dict[Any, float]:
        pos = Position(str(observation["fen"]))
        out: Dict[Any, float] = {}
        for san in legal_actions:
            move = pos.parse(str(san))
            if move is None:
                continue
            value = -search(pos.play(move), self.depth - 1, -INFINITY, INFINITY, 1)
            out[san] = round(value + 0.0, 1) or 0.0
        return out

    def cells(self, observation: Dict[str, Any], action: Any) -> List[int]:
        move = Position(str(observation["fen"])).parse(str(action))
        return [] if move is None else [to_cell(move[0]), to_cell(move[1])]


class Chess(TurnBased, ChoiceMoves):
    """Chess for two agents (SPEC-024)."""

    name = "chess"
    version = "1"
    rounds = 60
    view = {"type": "grid", "key": "squares", "rows": 8, "cols": 8}  # CHS-007
    analyst = ChessAnalyst  # SPEC-022 STR-013
    analysis = {  # STR-015
        "kind": "approximate",
        "depth": 2,
        "values": "pawns for the moving player; ±100 is a forced mate the search found",
        "blunder_threshold": 3,
        "best_margin": 0.3,
    }
    rules = (
        "Standard chess. White moves first. On your turn send exactly one move from "
        'legal_moves, for example {"action": "e4"} or {"action": "Nf3"}; UCI such as "e2e4" '
        "works too. On the board, capital letters are white and small letters black: K king, "
        "Q queen, R rook, B bishop, N knight, P pawn, and . is an empty square. Checkmate "
        "wins; stalemate, the same position three times, 50 moves without a capture or pawn "
        "move, and too little material to mate are draws."
    )

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(config)
        players = self.config.get("players", ["white", "black"])
        if not isinstance(players, list) or len(players) != 2 or len(set(map(str, players))) != 2:
            raise ValueError('chess "players" must be two different agent ids, white first')
        if self.config.get("at_limit", "draw") not in ("draw", "material"):
            raise ValueError('chess "at_limit" must be "draw" or "material"')
        limit = self.config.get("max_moves", self.rounds)
        if limit is not None and (
            not isinstance(limit, int) or isinstance(limit, bool) or limit < 1
        ):
            raise ValueError('chess "max_moves" must be a whole number of at least 1, or null')
        try:
            Position(str(self.config.get("fen", START)))
        except ValueError as exc:
            raise ValueError(f'chess "fen" is not valid: {exc}') from exc

    # ---- players, turns and the move limit ----
    def agents(self) -> List[str]:
        return [str(p) for p in self.config.get("players", ["white", "black"])]

    def max_rounds(self) -> Optional[int]:
        value = self.config.get("max_moves", self.rounds)
        return None if value is None else int(value)

    def setup(self, seed: int) -> None:
        self.pos = Position(str(self.config.get("fen", START)))
        white, black = self.agents()
        self.side = {white: "w", black: "b"}
        self.first = self.pos.turn  # a FEN may start with black to move
        self.seen: Dict[str, int] = {self.pos.key(): 1}
        self.sans: List[str] = []
        self.ending = ""

    def to_act(self) -> List[str]:
        if self.done():
            return []
        return [a for a, s in self.side.items() if s == self.pos.turn]

    def mine(self, agent: str) -> bool:
        return self.side.get(agent) == self.pos.turn

    # ---- moves ----
    def legal(self, agent: str) -> List[Any]:
        if not self.mine(agent) or self.done():
            return []
        return [self.pos.san(m) for m in self.pos.legal()]

    def match(self, agent: str, action: Any) -> Tuple[bool, Any]:
        if self.mine(agent) and not self.done() and isinstance(action, str) and action.strip():
            move = self.pos.parse(action)
            if move is not None:
                return True, self.pos.san(move)
        return super().match(agent, action)

    def play(self, agent: str, move: Any) -> Optional[Dict[str, Any]]:
        chosen = next(m for m in self.pos.legal() if self.pos.san(m) == move)
        info: Dict[str, Any] = {"uci": uci(chosen)}
        self.sans.append(str(move))
        self.pos = self.pos.play(chosen)
        key = self.pos.key()
        self.seen[key] = self.seen.get(key, 0) + 1
        if not self.pos.any_legal():
            if self.pos.in_check():
                self._end(f"checkmate: {agent} wins", [agent])
            else:
                self._end("stalemate: a draw", [])
        elif self.seen[key] >= 3:
            self._end("the same position three times: a draw", [])
        elif self.pos.halfmove >= 100:
            self._end("50 moves without a capture or pawn move: a draw", [])
        elif self.pos.insufficient():
            self._end("not enough material to checkmate: a draw", [])
        elif self._at_limit():
            white, black = self.agents()
            mw, mb = self.pos.material("w"), self.pos.material("b")
            if self.config.get("at_limit", "draw") == "material" and mw != mb:
                winner = white if mw > mb else black
                self._end(f"move limit: {winner} wins on material ({mw} to {mb})", [winner])
            else:
                self._end(f"move limit: a draw (material {mw} to {mb})", [])
        info["fen"] = self.pos.fen()
        if self.ending:
            info["ending"] = self.ending
        return info

    def _at_limit(self) -> bool:
        limit = self.max_rounds()
        return limit is not None and all(self.moves_left(a) == 0 for a in self.agents())

    def _end(self, text: str, winners: List[str]) -> None:
        self.ending = text
        self.finish(winners)

    def done(self) -> bool:
        return self.over

    def moves_left(self, agent: str) -> Optional[int]:
        limit = self.max_rounds()
        made = sum(1 for h in self.history if h["by"] == agent)
        return None if limit is None else limit - made

    # ---- what each agent sees (CHS-006) ----
    def observe(self, agent: str) -> Dict[str, Any]:
        me = self.side.get(agent, "w")
        rival = next((a for a in self.agents() if a != agent), "")
        turn = self.mine(agent) and not self.done()
        seen: Dict[str, Any] = {
            "you_play": "white (capital letters)" if me == "w" else "black (small letters)",
            "opponent": rival,
            "board": self.pos.rows(),
            "squares": self.pos.squares(),
            "fen": self.pos.fen(),
            "your_turn": turn,
            "in_check": turn and self.pos.in_check(),
            "last_moves": self.sans[-6:],
            "legal_moves": self.legal(agent),
            "material": {"you": self.pos.material(me), "opponent": self.pos.material(other(me))},
            "your_moves_left": self.moves_left(agent),
        }
        if self.config.get("talk"):
            seen["talk"] = (
                f'With your move, send {rival} one short message in "say", addressed to '
                f'"{rival}" exactly: {{"action": "<your move>", "say": [{{"to": "{rival}", '
                '"text": "..."}]}. Answer what they said, and never let talking change '
                "your move."
            )
        return seen

    # ---- the result (CHS-008) ----
    def outcome(self) -> Dict[str, Any]:
        players = self.agents()
        if self.winners:
            scores = {a: 1.0 if a in self.winners else 0.0 for a in players}
        else:
            scores = {a: 0.5 for a in players}
        return {"winners": list(self.winners), "scores": scores, "ending": self.ending}


__all__ = ["Chess", "Position", "perft", "square", "square_name", "uci"]
