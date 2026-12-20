"""Four-by-four puzzles. No application state, files supplied by players or model calls."""

import json
import random
from pathlib import Path

UI = Path(__file__).with_name("ui")
GAMES = json.loads((UI / "games.json").read_text())
GOAL = [str(i) for i in range(1, 16)] + ["."]
SYMBOLS = ("0O", "8B", "qp", "mn", "5S", "EF")


def start(game):
    board = GAMES[game]["board"].copy()
    if game in ("count", "ten", "signal"):
        random.shuffle(board)
    return {"game": game, "board": board, "moves": 0, "picked": None, "won": False}


def adjacent(a, b):
    return abs(a // 4 - b // 4) + abs(a % 4 - b % 4) == 1


def legal(state, i):
    board, game = state["board"], state["game"]
    if game in ("relay", "trail"):
        return board[i] in (".", "F") and adjacent(board.index("@"), i)
    if game == "slide":
        return adjacent(board.index("."), i)
    if game == "queens":
        return all(
            i == j
            or (
                i // 4 != j // 4
                and i % 4 != j % 4
                and abs(i // 4 - j // 4) != abs(i % 4 - j % 4)
            )
            for j, tile in enumerate(board)
            if tile == "Q"
        )
    if game in ("count", "ten"):
        return board[i] != "."
    return True


def play(state, i):
    """Apply one legal move. Incorrect guesses still count as play."""
    b, game = state["board"], state["game"]
    state["moves"] += 1
    if game in ("relay", "trail"):
        won = b[i] == "F" or (game == "trail" and b.count(".") == 1)
        b[b.index("@")] = "#" if game == "trail" else "."
        b[i] = "@"
    elif game == "slide":
        b[b.index(".")] = b[i]
        b[i] = "."
        won = b == GOAL
    elif game == "blackout":
        for j in range(16):
            if i == j or adjacent(i, j):
                b[j] = "0" if b[j] == "1" else "1"
        won = "1" not in b
    elif game == "queens":
        b[i] = "." if b[i] == "Q" else "Q"
        won = b.count("Q") == 4
    elif game == "count":
        if int(b[i]) == b.count(".") + 1:
            b[i] = "."
        won = b.count(".") == 16
    elif game == "ten":
        j = state["picked"]
        if j is not None and j != i and int(b[i]) + int(b[j]) == 10:
            b[i] = b[j] = "."
        state["picked"] = i if j is None else None
        won = b.count(".") == 16
    elif game == "signal":
        streak = state.get("streak", 0) + 1 if b.count(b[i]) == 1 else 0
        state["streak"] = streak
        won = streak == len(SYMBOLS)
        if not won:
            common, odd = SYMBOLS[streak]
            b[:] = [common] * 16
            b[random.randrange(16)] = odd
    else:
        raise ValueError("unknown game")
    state["won"] = won
    if won:
        # A two-character game reward. Never read keys or reuse a round token.
        state["keyPart"] = f"{random.randrange(256):02X}"
