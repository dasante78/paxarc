// Rules are also used by the offline site demo. Keep parity with paxarc/games.py.
const goal = Array.from({length: 16}, (_, i) => i === 15 ? "." : String(i + 1));
const symbols = ["0O", "8B", "qp", "mn", "5S", "EF"];

export function start(game, games) {
  const board = [...games[game].board];
  if (["count", "ten", "signal"].includes(game)) {
    for (let i = board.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [board[i], board[j]] = [board[j], board[i]];
    }
  }
  return {game, board, moves: 0, picked: null, won: false};
}

const row = i => Math.floor(i / 4);
const adjacent = (a, b) => Math.abs(row(a) - row(b)) + Math.abs(a % 4 - b % 4) === 1;

export function legal({game, board: b}, i) {
  switch (game) {
    case "relay":
    case "trail": return [".", "F"].includes(b[i]) && adjacent(b.indexOf("@"), i);
    case "slide": return adjacent(b.indexOf("."), i);
    case "queens": return b.every((tile, j) => tile !== "Q" || i === j ||
      (row(i) !== row(j) && i % 4 !== j % 4 && Math.abs(row(i) - row(j)) !== Math.abs(i % 4 - j % 4)));
    case "count":
    case "ten": return b[i] !== ".";
    default: return true;
  }
}

export function play(state, i) {
  const {game, board: b, picked: j} = state;
  state.moves++;
  switch (game) {
    case "relay":
    case "trail":
      state.won = b[i] === "F" || (game === "trail" && b.filter(x => x === ".").length === 1);
      b[b.indexOf("@")] = game === "trail" ? "#" : ".";
      b[i] = "@";
      break;
    case "slide":
      b[b.indexOf(".")] = b[i];
      b[i] = ".";
      state.won = b.every((x, k) => x === goal[k]);
      break;
    case "blackout":
      b.forEach((x, k) => {
        if (i === k || adjacent(i, k)) b[k] = x === "1" ? "0" : "1";
      });
      state.won = !b.includes("1");
      break;
    case "queens":
      b[i] = b[i] === "Q" ? "." : "Q";
      state.won = b.filter(x => x === "Q").length === 4;
      break;
    case "count":
      if (+b[i] === b.filter(x => x === ".").length + 1) b[i] = ".";
      state.won = b.every(x => x === ".");
      break;
    case "ten":
      if (j !== null && j !== i && +b[i] + +b[j] === 10) b[i] = b[j] = ".";
      state.picked = j === null ? i : null;
      state.won = b.every(x => x === ".");
      break;
    case "signal":
      state.streak = b.filter(x => x === b[i]).length === 1 ? (state.streak || 0) + 1 : 0;
      state.won = state.streak === symbols.length;
      if (!state.won) {
        const [common, odd] = symbols[state.streak];
        b.fill(common);
        b[Math.floor(Math.random() * 16)] = odd;
      }
      break;
    default: throw new Error("unknown game");
  }
  // Cosmetic reward only. Keep it independent of the server's round token.
  if (state.won) state.keyPart = Math.floor(Math.random() * 256).toString(16).padStart(2, "0").toUpperCase();
}
