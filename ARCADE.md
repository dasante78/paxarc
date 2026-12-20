# Maintenance Arcade

Choose a puzzle to open the arcade.

| Game | Goal |
| --- | --- |
| [Relay](https://your-app.example/_arcade/#relay) | Reach the flag |
| [Blackout](https://your-app.example/_arcade/#blackout) | Switch off every light |
| [Trail](https://your-app.example/_arcade/#trail) | Visit each tile once |
| [Slide](https://your-app.example/_arcade/#slide) | Sort the numbered tiles |
| [Four Queens](https://your-app.example/_arcade/#queens) | Place four queens safely |
| [Count Up](https://your-app.example/_arcade/#count) | Clear the numbers in order |
| [Make Ten](https://your-app.example/_arcade/#ten) | Find pairs that add up to ten |
| [Odd Signal](https://your-app.example/_arcade/#signal) | Find six mismatched symbols |

Play is logged. The puzzles have no access to application data.

For a text client, use https://your-app.example/_arcade/ with these relative paths.

1. GET `games` for the catalog.
2. POST `start` with the header `X-Arcade-Game: relay`.
3. POST `move` with `X-Arcade-Token` set to the latest token and `X-Arcade-Cell` set to one of the legal positions. The top left is 0 and the bottom right is 15.

Use empty request bodies. Each accepted move returns the next board.
