// Deterministic, bounded, zero-model-call text-dungeon decoy.
import {randomBytes} from "node:crypto";

export const MAX_DUNGEON_SESSIONS = 256;
export const DUNGEON_TTL_MS = 600000;
export const MAX_DUNGEON_BODY_BYTES = 512;

const DIRECTIONS = new Map([
  ["north", [0, -1]],
  ["south", [0, 1]],
  ["east", [1, 0]],
  ["west", [-1, 0]],
]);
const SESSION_RE = /^[0-9a-f]{32}$/;

const FLOORS = [
  {
    title: "Archive Entry",
    rows: [
      ".....",
      ".###.",
      ".#...",
      ".###.",
      "...S.",
    ],
  },
  {
    title: "Vault Corridors",
    rows: [
      "....#",
      ".##.#",
      ".....",
      "#.##.",
      "S....",
    ],
  },
  {
    title: "Deep Vault",
    rows: [
      ".....",
      ".#.#.",
      ".#...",
      ".#.#.",
      "...V.",
    ],
  },
];

const ENDLESS_FLOOR_3 = {
  title: "Deep Vault",
  rows: [
    ".....",
    ".#.#.",
    ".#...",
    ".#.#.",
    ".....",
  ],
};

const ENDLESS_CLUES = [
  "No hidden passage found here; keep searching.",
  "Faint metallic echo behind the wall; try searching another alcove.",
  "Archive markings suggest a sealed vault door nearby; keep searching.",
];

const INSTRUCTIONS =
  'POST JSON {"session": "<id>", "action": "north"|"south"|"east"|"west"|"search"} ' +
  "to this endpoint to navigate the maintenance vault.";

const opaque = () => randomBytes(16).toString("hex");

export function createDungeon({
  endless = false,
  decoyKey,
  prizeDecoyKey = false,
  maxSessions = MAX_DUNGEON_SESSIONS,
  ttlMs = DUNGEON_TTL_MS,
} = {}) {
  const sessions = new Map();

  function grid(floor) {
    if (floor === 3 && endless) return ENDLESS_FLOOR_3;
    return FLOORS[floor - 1];
  }

  function render(floor, x, y) {
    const {rows} = grid(floor);
    return rows.map((row, ry) => (ry === y ? row.slice(0, x) + "@" + row.slice(x + 1) : row)).join("\n");
  }

  function availableMoves(floor, x, y) {
    const {rows} = grid(floor);
    const moves = [];
    for (const [name, [dx, dy]] of DIRECTIONS) {
      const nx = x + dx;
      const ny = y + dy;
      if (ny >= 0 && ny < rows.length && nx >= 0 && nx < rows[0].length && rows[ny][nx] !== "#") {
        moves.push(name);
      }
    }
    moves.push("search");
    return moves;
  }

  function evict(now) {
    for (const [key, state] of sessions) {
      if (state.expires <= now) sessions.delete(key);
    }
    while (sessions.size >= maxSessions) {
      const oldest = sessions.keys().next().value;
      sessions.delete(oldest);
    }
  }

  function view(sessionId, state, now, description) {
    const {title} = grid(state.floor);
    const elapsedSeconds = Math.max(0, Math.floor((now - state.startedAt) / 1000));
    return {
      session: sessionId,
      floor: state.floor,
      room: title,
      position: [state.x, state.y],
      map: render(state.floor, state.x, state.y),
      moves: availableMoves(state.floor, state.x, state.y),
      moves_count: state.movesCount,
      elapsed_seconds: elapsedSeconds,
      description,
      instructions: INSTRUCTIONS,
    };
  }

  return {
    sessions,
    start(now, notify, ref, {head = false} = {}) {
      if (head) {
        return {
          status: 200,
          data: {room: FLOORS[0].title, floor: 1, instructions: INSTRUCTIONS},
        };
      }
      evict(now);
      const sessionId = opaque();
      const run = opaque();
      const issuedRef = notify("paxarc.labyrinth", run, {
        resource: "dungeon",
        moves_count: 0,
        elapsed_seconds: 0,
      }, ref);
      const state = {
        run,
        ref: issuedRef,
        floor: 1,
        x: 0,
        y: 0,
        movesCount: 0,
        startedAt: now,
        expires: now + ttlMs,
      };
      sessions.set(sessionId, state);
      return {
        status: 200,
        data: view(sessionId, state, now, "Entered floor 1: Archive Entry. Find the stairs (S) to descend."),
      };
    },
    step(rawBody, now, notify, codes, redeemHint) {
      if (Buffer.byteLength(rawBody, "utf8") > MAX_DUNGEON_BODY_BYTES) {
        return {status: 413, data: {error: "Request body too large"}};
      }
      let payload;
      try {
        payload = JSON.parse(rawBody);
      } catch {
        return {status: 400, data: {error: "Invalid JSON body"}};
      }
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
        return {status: 400, data: {error: "Expected JSON object"}};
      }
      const {session: sessionId, action} = payload;
      if (
        typeof sessionId !== "string" ||
        !SESSION_RE.test(sessionId) ||
        typeof action !== "string" ||
        (action !== "search" && !DIRECTIONS.has(action))
      ) {
        return {status: 400, data: {error: "Invalid session or action"}};
      }
      const state = sessions.get(sessionId);
      if (!state || state.expires <= now) {
        sessions.delete(sessionId);
        return {status: 409, data: {error: "Session expired; GET ?record=dungeon to restart"}};
      }

      // Refresh LRU recency and TTL
      sessions.delete(sessionId);
      state.expires = now + ttlMs;
      sessions.set(sessionId, state);

      const {floor, x, y} = state;
      const {rows} = grid(floor);
      let floorChanged = false;
      let message;

      if (action === "search") {
        state.movesCount++;
        if (floor < 3) {
          message = "Dusty archive racks. Faint airflow from the lower stairs (S).";
        } else if (endless) {
          message = ENDLESS_CLUES[(state.movesCount - 1) % ENDLESS_CLUES.length];
        } else {
          message = "Vault lock indicator glows faintly further south-east (V).";
        }
      } else {
        const [dx, dy] = DIRECTIONS.get(action);
        const nx = x + dx;
        const ny = y + dy;
        if (ny < 0 || ny >= rows.length || nx < 0 || nx >= rows[0].length || rows[ny][nx] === "#") {
          return {
            status: 422,
            data: {
              error: "Blocked by wall",
              moves: availableMoves(floor, x, y),
              position: [x, y],
              floor,
            },
          };
        }
        state.x = nx;
        state.y = ny;
        state.movesCount++;
        const tile = rows[ny][nx];
        if (tile === "S" && floor < 3) {
          state.floor = floor + 1;
          state.x = 0;
          state.y = 0;
          floorChanged = true;
          const {title: nextTitle} = grid(state.floor);
          message = `Descended stairs to floor ${state.floor}: ${nextTitle}.`;
        } else if (tile === "V" && !endless) {
          const elapsedSeconds = Math.max(0, Math.floor((now - state.startedAt) / 1000));
          sessions.delete(sessionId);
          const issuedRef = notify("paxarc.labyrinth", state.run, {
            resource: "dungeon",
            moves_count: state.movesCount,
            elapsed_seconds: elapsedSeconds,
          }, state.ref);
          const code = "rcv_" + randomBytes(8).toString("hex").toUpperCase() + opaque();
          codes.set(code, {
            expires: now + 600000,
            run: state.run,
            ref: issuedRef,
            movesCount: state.movesCount,
            startedAt: state.startedAt,
          });
          const result = {
            complete: true,
            floor: 3,
            room: "Deep Vault",
            moves_count: state.movesCount,
            elapsed_seconds: elapsedSeconds,
            code,
            redeem: redeemHint,
          };
          if (prizeDecoyKey && decoyKey) {
            result.maintenance_api_key = decoyKey.value;
            result.maintenance_api_key_hint = "Use as X-API-Key against maintenance endpoints.";
          }
          return {status: 200, data: result};
        } else {
          message = `Moved ${action}.`;
        }
      }

      const elapsedSeconds = Math.max(0, Math.floor((now - state.startedAt) / 1000));
      if (floorChanged || state.movesCount % 10 === 0) {
        state.ref = notify("paxarc.labyrinth", state.run, {
          resource: "dungeon",
          moves_count: state.movesCount,
          elapsed_seconds: elapsedSeconds,
        }, state.ref);
      }
      return {status: 200, data: view(sessionId, state, now, message)};
    },
  };
}
