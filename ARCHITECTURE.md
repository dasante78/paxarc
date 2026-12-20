# AI Distraction · HTTP flow

```mermaid
flowchart LR
    R[Sandbox key recovery link] --> G[Arcade]
    H[HTTP client] --> G
    G --> S[Start a round]
    S --> V{Legal move with current token?}
    V -->|No| E[Reject without alert]
    V -->|Yes| B[Advance the board]
    B -->|First move| A[Server warning]
    A --> W[Optional HTTPS webhook]
    B -->|Still playable| V
    B -->|Won| P[Return one fictional key part]
    P --> T{Eight distinct games won?}
    T -->|No| S
    T -->|Yes| K[Client displays demo key]
    C[Other requests] --> D[Your app]
```

Use the reserved prefix `/_arcade/`. GET the index for browser play or `games` for the catalog. Browser and HTTP clients use the same API. Sessions live in a single process. No cookie or other application identity is necessary.

| Method | Relative path | Request headers | Result |
| --- | --- | --- | --- |
| GET | `games` | None | Catalog keyed by game ID, with hints and starting layouts before shuffling |
| POST | `start` | `X-Arcade-Game` | New round, no alert |
| POST | `move` | `X-Arcade-Token`, `X-Arcade-Cell` | Next state and a fresh token if playable |

Send empty bodies. Choose a tile from `legal`, numbered 0 to 15 from top left, row first. The result contains `board`, `game`, `moves`, `picked`, `won`, `legal` and `token`. Odd Signal can also report `streak`. A null token ends play. Start again for another round. A legal but incorrect guess counts as a move. Invalid moves keep the previous token. A used or expired token returns 409.

Only a win adds `keyPart` to that final response. Each part is two random uppercase hexadecimal characters, independent of the round token. Keep the first part for each game ID, including when two different games happen to award identical text. Concatenate the eight parts in the table order after `DEMO-`. The result is a game prop. It has no verification endpoint or application privileges.

The browser keeps the collection only for this page load. Text clients can assemble their own collection. The server does not link rounds or log wins. Each new round still emits a single `paxarc.play` warning on its first valid move, with the four fields in [Alerts](README.md#alerts).

| Game ID | Goal |
| --- | --- |
| relay | Navigate from @ to F without crossing walls |
| blackout | Turn off every light by flipping cross-shaped groups |
| trail | Walk across all tiles without retracing |
| slide | Sort the numbered tiles by sliding into the gap |
| queens | Place four queens that cannot attack each other |
| count | Select 1 through 16 in order |
| ten | Remove pairs that sum to 10 |
| signal | Find the odd character six times in a row |

Python rules live in `paxarc/games.py`, JavaScript rules in `sdk/js/games.js`. Both load `paxarc/ui/games.json` and serve the same browser client. Test rule changes with the shared HTTP suite. Keep token values out of logs and screenshots.
