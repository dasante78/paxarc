const runner = `<svg viewBox="0 0 16 16" aria-hidden="true" shape-rendering="crispEdges">
  <path fill="#ffac53" d="M4 1h8v2h2v3h1v6h-2v2h-2v-2H5v2H3v-2H1V6h1V3h2z"/>
  <path fill="#ff6f37" d="M1 8h2v2h10V8h2v4h-2v2h-2v-2H5v2H3v-2H1z"/>
  <path fill="#ffe8a7" d="M4 2h6v1H4zm-1 1h1v2H3z"/>
  <path fill="#131e41" d="M5 5h8v4H5z"/><path fill="#e6ffff" d="M7 5h1v3H7zm4 0h1v3h-1z"/>
  <path fill="#ff9d50" d="M2 14h3v1H2zm9 0h3v1h-3z"/></svg>`;
const flag = `<svg viewBox="0 0 16 16" aria-hidden="true" shape-rendering="crispEdges">
  <path fill="#adc3ed" d="M3 1h1v12H3zM1 13h6v2H1z"/><path fill="#64f8ac" d="M4 2h5v1h5v6H9V8H4z"/>
  <path fill="#22bd8a" d="M8 3h2v5H8zm2 5h4v1h-4z"/><path fill="white" d="M2 1h3v2H2z"/></svg>`;
const icon = d => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + d + '"/></svg>';
const pad = n => String(n).padStart(2, "0");

// One slot per game, scoped to this page. A replay keeps the first part.
export function createKeyChallenge(ids) {
  const parts = new Map();
  return state => {
    const added = state.won && !parts.has(state.game);
    if (added) parts.set(state.game, state.keyPart);
    const slots = ids.map(id => parts.get(id));
    const current = ids.indexOf(state.game);
    const next = ids.slice(current + 1).concat(ids.slice(0, current)).find(id => !parts.has(id));
    const key = parts.size === ids.length ? "DEMO-" + slots.join("") : null;
    return {added, slots, next, key, count: parts.size};
  };
}

function tile(button, state, i) {
  const value = state.board[i];
  let type = "number", name = value;
  button.textContent = "";
  if (state.game === "blackout") {
    type = value === "1" ? "lit" : "unlit";
    name = type;
  } else if (value === "@") {
    type = name = "runner";
    button.innerHTML = runner;
  } else if (value === "F") {
    type = name = "flag";
    button.innerHTML = flag;
  } else if (value === "#") {
    type = name = "wall";
  } else if (value === ".") {
    name = "open";
    type = ["relay", "trail"].includes(state.game) ? "path" : "empty";
  } else {
    button.textContent = value === "Q" ? "♛" : value;
  }
  button.className = "tile " + type + (state.picked === i ? " picked" : "");
  button.disabled = !state.legal.includes(i);
  button.setAttribute("aria-label", "Tile " + i + ", " + name + (state.picked === i ? ", selected" : ""));
}

export function mount(root, games, request, onState = () => {}) {
  const ids = Object.keys(games);
  const collect = createKeyChallenge(ids);
  root.innerHTML = `
    <div class="game-bar">
      <div><span class="counter"></span><strong class="game-name"></strong></div>
      <div class="actions">
        <button aria-label="Previous game">${icon("M15 5l-7 7 7 7")}</button>
        <button aria-label="Next game">${icon("M9 5l7 7-7 7")}</button>
        <button aria-label="Restart game">${icon("M3 10a9 9 0 1 1 2 8M3 4v6h6")}</button>
      </div>
    </div>
    <div class="playfield"><div class="board" role="group" aria-label="Game board"></div></div>
    <div class="game-footer">
      <p role="status"></p><span class="moves"></span>
      <button class="continue" hidden></button>
    </div>
    <div class="vault">
      <svg viewBox="0 0 24 16" aria-hidden="true" shape-rendering="crispEdges">
        <path fill="#ffb348" fill-rule="evenodd" d="M3 2h7v2h2v2h11v6h-3v-2h-2v2h-3v-2h-3v2h-2v2H3v-2H1V4h2zM4 6v4h4V6z"/>
        <path fill="#ffe3a3" d="M3 2h7v2H3zM1 4h2v4H1zm11 2h11v2H12z"/>
      </svg>
      <strong>Sandbox API key</strong>
      <span class="collected"></span>
      <div class="parts" aria-hidden="true"></div>
      <code class="reward" hidden></code>
    </div>`;
  const find = s => root.querySelector(s);
  const status = find('[role="status"]');
  const controls = [...root.querySelectorAll(".actions button")];
  const advance = find(".continue");
  const pieces = ids.map(id => {
    const piece = document.createElement("span");
    piece.title = games[id].name;
    piece.textContent = "··";
    find(".parts").append(piece);
    return piece;
  });
  find(".collected").textContent = "0 / " + ids.length;
  const board = find(".board");
  const initial = root.hasAttribute("data-server") ? ids.indexOf(location.hash.slice(1)) : 0;
  let current = Math.max(initial, 0), state, busy = false;
  const tiles = Array.from({length: 16}, (_, i) => {
    const button = document.createElement("button");
    button.disabled = true;
    button.addEventListener("click", () => update(i));
    board.append(button);
    return button;
  });

  async function update(cell) {
    if (busy) return;
    busy = true;
    const game = ids[current];
    const restart = cell === undefined;
    const keyboard = !restart && document.activeElement === tiles[cell] &&
      tiles[cell].matches(":focus-visible");
    find(".counter").textContent = pad(current + 1) + " / " + pad(ids.length);
    find(".game-name").textContent = games[game].name;
    try {
      state = await request(game, restart ? null : state, cell);
      tiles.forEach((button, i) => tile(button, state, i));
      const stuck = !state.legal.length;
      advance.hidden = true;
      find(".moves").hidden = false;
      status.textContent = stuck ? "Round over. Restart to try again." : games[game].hint;
      if (state.won) {
        const {added, slots, next, key, count} = collect(state);
        pieces[current].textContent = slots[current];
        pieces[current].classList.add("found");
        find(".collected").textContent = count + " / " + ids.length;
        if (key) {
          find(".parts").hidden = true;
          find(".reward").hidden = false;
          find(".reward").textContent = key;
          status.textContent = "All puzzles cleared! Your demo key grants no access.";
        } else {
          status.textContent = added ? "Key part recovered! " + count + " of " + ids.length + "." :
            "Already collected. Try another puzzle.";
          find(".moves").hidden = true;
          advance.hidden = false;
          advance.textContent = "Play " + games[next].name + " →";
          advance.onclick = () => {
            if (busy) return;
            current = ids.indexOf(next);
            update();
          };
        }
      }
      find(".moves").textContent = game === "signal" ? (state.streak || 0) + " / 6" :
        pad(state.moves) + (state.moves === 1 ? " move" : " moves");
      if (keyboard) {
        const target = stuck ? (advance.hidden ? controls[1] : advance) : tiles[state.legal[0]];
        target.focus({preventScroll: true});
      }
      onState(state);
    } catch (err) {
      advance.hidden = true;
      status.textContent = err.message + " Restart to retry.";
      tiles.forEach(b => { b.disabled = true; });
    } finally {
      busy = false;
    }
  }

  controls.forEach((button, i) => button.addEventListener("click", () => {
    if (busy) return;
    current = (current + [-1, 1, 0][i] + ids.length) % ids.length;
    update();
  }));
  board.addEventListener("keydown", e => {
    if (!state || !["relay", "trail"].includes(state.game)) return;
    const step = {ArrowRight: 1, ArrowLeft: -1, ArrowUp: -4, ArrowDown: 4}[e.key];
    if (!step) return;
    e.preventDefault();
    const next = state.board.indexOf("@") + step;
    if (state.legal.includes(next)) update(next);
  });
  update();
}

const server = typeof document !== "undefined" && document.querySelector("#arcade[data-server]");
if (server) {
  const call = async (path, headers) => {
    const result = await fetch(path, {method: headers ? "POST" : "GET", headers, credentials: "omit",
      redirect: "error", signal: AbortSignal.timeout(8000)});
    const data = await result.json();
    if (!result.ok) throw new Error(data.error || "Arcade unavailable.");
    return data;
  };
  call("games").then(games => mount(server, games, (game, state, cell) =>
    state ? call("move", {"X-Arcade-Token": state.token, "X-Arcade-Cell": String(cell)}) :
      call("start", {"X-Arcade-Game": game})
  )).catch(() => { server.textContent = "Arcade unavailable. Reload to retry."; });
}
