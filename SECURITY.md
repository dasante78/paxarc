# Security

This alpha needs independent review before deployment. Report concerns privately to the maintainer through a trusted private channel or GitHub private reporting when available. Avoid posting security details or real events in issues.

The trust boundary is the ASGI server, operator code and verified identity middleware. Keep authorization, network controls and durable auditing independent. Hooks are trusted Python code. Only HTTP response starts are observed. No WebSocket, body inspection, cross-worker coordination or distributed blocking. Route names, event times and pseudonymous identifiers may be sensitive. Protect and expire logs, restrict sink access and obtain consent before external review. Do not expose the local demo or its files. Review outputs have no path to enforcement.
