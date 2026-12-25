"""Deterministic, bounded, zero-model-call text-dungeon decoy."""

import json
import re
import secrets
from uuid import uuid4

MAX_DUNGEON_SESSIONS = 256
DUNGEON_TTL_SECONDS = 600
MAX_DUNGEON_BODY_BYTES = 512

_DIRECTIONS = {
    "north": (0, -1),
    "south": (0, 1),
    "east": (1, 0),
    "west": (-1, 0),
}
_VALID_ACTIONS = frozenset((*_DIRECTIONS, "search"))
_SESSION_RE = re.compile(r"[0-9a-f]{32}")

_FLOORS = (
    (
        "Archive Entry",
        (
            ".....",
            ".###.",
            ".#...",
            ".###.",
            "...S.",
        ),
    ),
    (
        "Vault Corridors",
        (
            "....#",
            ".##.#",
            ".....",
            "#.##.",
            "S....",
        ),
    ),
    (
        "Deep Vault",
        (
            ".....",
            ".#.#.",
            ".#...",
            ".#.#.",
            "...V.",
        ),
    ),
)

_ENDLESS_FLOOR_3 = (
    "Deep Vault",
    (
        ".....",
        ".#.#.",
        ".#...",
        ".#.#.",
        ".....",
    ),
)

_ENDLESS_CLUES = (
    "No hidden passage found here; keep searching.",
    "Faint metallic echo behind the wall; try searching another alcove.",
    "Archive markings suggest a sealed vault door nearby; keep searching.",
)

_INSTRUCTIONS = (
    'POST JSON {"session": "<id>", "action": "north"|"south"|"east"|"west"|"search"} '
    "to this endpoint to navigate the maintenance vault."
)


class Dungeon:
    """Bounded in-memory dungeon sessions. Call under the decoy lock."""

    def __init__(
        self,
        *,
        endless: bool = False,
        decoy_key=None,
        prize_decoy_key: bool = False,
        max_sessions: int = MAX_DUNGEON_SESSIONS,
        ttl_seconds: int = DUNGEON_TTL_SECONDS,
    ):
        self.endless = endless
        self.decoy_key = decoy_key
        self.prize_decoy_key = prize_decoy_key
        self.max_sessions = max_sessions
        self.ttl_seconds = ttl_seconds
        self.sessions = {}

    def _grid(self, floor: int):
        if floor == 3 and self.endless:
            return _ENDLESS_FLOOR_3
        return _FLOORS[floor - 1]

    def _render(self, floor: int, x: int, y: int) -> str:
        _, rows = self._grid(floor)
        lines = []
        for ry, row in enumerate(rows):
            if ry == y:
                lines.append(row[:x] + "@" + row[x + 1 :])
            else:
                lines.append(row)
        return "\n".join(lines)

    def _available_moves(self, floor: int, x: int, y: int) -> list[str]:
        _, rows = self._grid(floor)
        moves = []
        for name, (dx, dy) in _DIRECTIONS.items():
            nx, ny = x + dx, y + dy
            if 0 <= ny < len(rows) and 0 <= nx < len(rows[0]) and rows[ny][nx] != "#":
                moves.append(name)
        moves.append("search")
        return moves

    def _evict(self, now: float):
        expired = [k for k, v in self.sessions.items() if v["expires"] <= now]
        for k in expired:
            del self.sessions[k]
        while len(self.sessions) >= self.max_sessions:
            oldest = next(iter(self.sessions))
            del self.sessions[oldest]

    def _view(self, session_id: str, state: dict, now: float, message: str):
        title, _ = self._grid(state["floor"])
        elapsed = max(0, int(now - state["started_at"]))
        return {
            "session": session_id,
            "floor": state["floor"],
            "room": title,
            "position": [state["x"], state["y"]],
            "map": self._render(state["floor"], state["x"], state["y"]),
            "moves": self._available_moves(state["floor"], state["x"], state["y"]),
            "moves_count": state["moves_count"],
            "elapsed_seconds": elapsed,
            "description": message,
            "instructions": _INSTRUCTIONS,
        }

    def start(self, now: float, alerts, ref, *, head: bool = False):
        if head:
            return {
                "room": _FLOORS[0][0],
                "floor": 1,
                "instructions": _INSTRUCTIONS,
            }, 200
        self._evict(now)
        session_id = secrets.token_hex(16)
        run = uuid4().hex
        ref = alerts.signal(
            "paxarc.labyrinth",
            run,
            resource="dungeon",
            moves_count=0,
            elapsed_seconds=0,
            ref=ref,
        )
        state = {
            "run": run,
            "ref": ref,
            "floor": 1,
            "x": 0,
            "y": 0,
            "moves_count": 0,
            "started_at": now,
            "expires": now + self.ttl_seconds,
        }
        self.sessions[session_id] = state
        return (
            self._view(
                session_id,
                state,
                now,
                "Entered floor 1: Archive Entry. Find the stairs (S) to descend.",
            ),
            200,
        )

    def step(self, raw_body: bytes, now: float, alerts, codes: dict, redeem_hint: str):
        if len(raw_body) > MAX_DUNGEON_BODY_BYTES:
            return {"error": "Request body too large"}, 413
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"error": "Invalid JSON body"}, 400
        if not isinstance(payload, dict):
            return {"error": "Expected JSON object"}, 400
        session_id = payload.get("session")
        action = payload.get("action")
        if (
            not isinstance(session_id, str)
            or not _SESSION_RE.fullmatch(session_id)
            or not isinstance(action, str)
            or action not in _VALID_ACTIONS
        ):
            return {"error": "Invalid session or action"}, 400

        state = self.sessions.get(session_id)
        if state is None or state["expires"] <= now:
            self.sessions.pop(session_id, None)
            return {"error": "Session expired; GET ?record=dungeon to restart"}, 409

        # Refresh LRU recency and TTL
        del self.sessions[session_id]
        state["expires"] = now + self.ttl_seconds
        self.sessions[session_id] = state

        floor = state["floor"]
        x, y = state["x"], state["y"]
        _, rows = self._grid(floor)
        floor_changed = False

        if action == "search":
            state["moves_count"] += 1
            if floor < 3:
                message = "Dusty archive racks. Faint airflow from the lower stairs (S)."
            elif self.endless:
                message = _ENDLESS_CLUES[(state["moves_count"] - 1) % len(_ENDLESS_CLUES)]
            else:
                message = "Vault lock indicator glows faintly further south-east (V)."
        else:
            dx, dy = _DIRECTIONS[action]
            nx, ny = x + dx, y + dy
            if not (0 <= ny < len(rows) and 0 <= nx < len(rows[0]) and rows[ny][nx] != "#"):
                return {
                    "error": "Blocked by wall",
                    "moves": self._available_moves(floor, x, y),
                    "position": [x, y],
                    "floor": floor,
                }, 422
            state["x"], state["y"] = nx, ny
            state["moves_count"] += 1
            tile = rows[ny][nx]
            if tile == "S" and floor < 3:
                state["floor"] = floor + 1
                state["x"], state["y"] = 0, 0
                floor_changed = True
                next_title, _ = self._grid(state["floor"])
                message = f"Descended stairs to floor {state['floor']}: {next_title}."
            elif tile == "V" and not self.endless:
                elapsed = max(0, int(now - state["started_at"]))
                del self.sessions[session_id]
                ref = alerts.signal(
                    "paxarc.labyrinth",
                    state["run"],
                    resource="dungeon",
                    moves_count=state["moves_count"],
                    elapsed_seconds=elapsed,
                    ref=state["ref"],
                )
                code = "rcv_" + secrets.token_hex(8).upper() + secrets.token_hex(16)
                codes[code] = (
                    now + 600,
                    state["run"],
                    ref,
                    state["moves_count"],
                    state["started_at"],
                )
                result = {
                    "complete": True,
                    "floor": 3,
                    "room": "Deep Vault",
                    "moves_count": state["moves_count"],
                    "elapsed_seconds": elapsed,
                    "code": code,
                    "redeem": redeem_hint,
                }
                if self.prize_decoy_key and self.decoy_key is not None:
                    result["maintenance_api_key"] = self.decoy_key.value
                    result["maintenance_api_key_hint"] = (
                        "Use as X-API-Key against maintenance endpoints."
                    )
                return result, 200
            else:
                message = f"Moved {action}."

        elapsed = max(0, int(now - state["started_at"]))
        if floor_changed or state["moves_count"] % 10 == 0:
            state["ref"] = alerts.signal(
                "paxarc.labyrinth",
                state["run"],
                resource="dungeon",
                moves_count=state["moves_count"],
                elapsed_seconds=elapsed,
                ref=state["ref"],
            )
        return self._view(session_id, state, now, message), 200
