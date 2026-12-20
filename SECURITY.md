# Security and operating limits

Use [private vulnerability reporting](https://github.com/dasante78/paxarc/security/advisories/new) with a synthetic example. Exclude real events and credentials.

- Choose an unused prefix. Install it before fallback routes. FastAPI checks for overlapping routes at registration. Express middleware order belongs to the app. Test route precedence and proxy rewriting with your service.
- The arcade only handles its reserved paths. It never grants access or changes application data. Existing host middleware and proxies can still process or log requests. Avoid logging game headers. Restrict log access and retention. Use a separate origin for stronger isolation.
- Serve over HTTPS with request, header, body, connection and rate limits at the edge. Do not allow cross-origin play. The arcade rejects browser requests marked cross-site and expects empty POST bodies. It cannot authenticate the player. A client can deliberately trigger a warning or ignore the game entirely.
- Each instance accepts 60 starts per rolling minute and stores up to 256 rounds. Each round ends after ten minutes, 128 moves, a win or no legal moves. A full arcade returns 429 for new starts. These shared limits can be exhausted by a single client. Unrelated routes keep their normal handling.
- Tokens rotate after each accepted move. Use one worker or sticky routing. Restarts discard rounds. Logs contain a server-selected repository label, game ID, timestamp and event name. No IP, query string, request payload, identity or token is copied into an alert.
- The optional webhook runs in the background with two concurrent slots per instance, no redirects, no retries and a three-second network timeout (per socket operation in Python). Delivery is best effort. Never derive its URL from a request or commit it to a repo. Use a trusted HTTPS endpoint with its own authentication. Treat every alert as unverified.
- The SDK has no detection-rate estimate. Do not impose bans based on a move. The previous API firewall and its checks are absent. Preserve independent application authorization, network controls and incident response.
