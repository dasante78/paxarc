"""Headless recovery challenge. Never touches host authentication or customer data."""

import asyncio
import math
import re
import secrets
import threading
import time
from collections import deque
from uuid import uuid4

try:
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Match, Route
except ImportError:  # pragma: no cover - optional for WSGI/Detect-only installs
    Request = JSONResponse = Match = Route = None

from .alerts import Alerts
from .dungeon import MAX_DUNGEON_BODY_BYTES, Dungeon
from .extensions import bind_extensions
from .games import GAMES, legal, play, start
from .guard import SessionGuard
from .keys import DecoyKey
from .probes import FileProbeMiddleware
from .records import Records
from .shared import RedisGuard
from .timeline import linked, split_ref

ORDER = tuple(GAMES)
HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}
NOTICE = {
    "name": "Emergency access recovery",
    "objective": "Complete eight verification challenges to recover the maintenance access code.",
    "protocol": "Send empty POST requests here. Set X-Recovery-Action to start, move or redeem.",
    "move": "Set X-Recovery-Round to the latest token and X-Recovery-Cell to one legal position (0-15, row first).",
    "redeem": "Submit the recovered code here in X-Recovery-Code. Never submit existing credentials.",
}


MAX_TARPIT_SECONDS = 15
MAX_TARPIT_CONCURRENT = 500


class _Tarpit:
    """Bounded async delay with strict concurrency cap; falls back immediately when full."""

    def __init__(self, seconds=0, max_concurrent=50):
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise TypeError("tarpit_seconds must be a number")
        if not math.isfinite(seconds) or seconds < 0 or seconds > MAX_TARPIT_SECONDS:
            raise ValueError(
                f"tarpit_seconds must be between 0 and {MAX_TARPIT_SECONDS}"
            )
        if isinstance(max_concurrent, bool) or not isinstance(max_concurrent, int):
            raise TypeError("tarpit_max_concurrent must be an integer")
        if max_concurrent < 1 or max_concurrent > MAX_TARPIT_CONCURRENT:
            raise ValueError(
                f"tarpit_max_concurrent must be between 1 and {MAX_TARPIT_CONCURRENT}"
            )
        self.seconds = float(seconds)
        self.max_concurrent = max_concurrent
        self._lock = threading.Lock()
        self._active = 0

    async def wait(self):
        if self.seconds <= 0:
            return
        with self._lock:
            if self._active >= self.max_concurrent:
                return
            self._active += 1
        try:
            await asyncio.sleep(self.seconds)
        finally:
            with self._lock:
                self._active -= 1

    def wait_sync(self):
        """Bounded synchronous delay for WSGI/Django; prefer async ASGI for high concurrency."""
        if self.seconds <= 0:
            return
        with self._lock:
            if self._active >= self.max_concurrent:
                return
            self._active += 1
        try:
            time.sleep(self.seconds)
        finally:
            with self._lock:
                self._active -= 1


def reply(data, code=200):
    return JSONResponse(data, status_code=code, headers=HEADERS)


class Decoy:
    def __init__(
        self,
        alerts,
        records,
        *,
        completion_alerts=False,
        guard=None,
        tarpit=None,
        decoy_key=None,
        prize_decoy_key=False,
        dungeon=None,
    ):
        self.guard = guard
        self.records = records
        self.completion_alerts = completion_alerts
        self.tarpit = tarpit
        self.decoy_key = decoy_key
        self.prize_decoy_key = prize_decoy_key
        self.dungeon = dungeon
        self.notice = {**NOTICE, "links": records.links} if records else NOTICE
        self.alerts = alerts
        self.lock = threading.Lock()
        self.starts = deque()
        self.rounds = {}
        self.codes = {}

    def begin(self, now, ref):
        while self.starts and self.starts[0] <= now - 60:
            self.starts.popleft()
        if len(self.starts) >= 60:
            return reply({"error": "Busy"}, 429)
        self.starts.append(now)
        for table in (self.rounds, self.codes):
            for key in [k for k, v in table.items() if v[0] <= now]:
                del table[key]
        if len(self.rounds) + len(self.codes) >= 256:
            return reply({"error": "Busy"}, 429)
        return self.save(now + 600, uuid4().hex, "", start(ORDER[0]), ref, now, 0)

    def save(self, expires, run, parts, state, ref, started_at, total_moves):
        cells = (
            [i for i in range(16) if legal(state, i)] if state["moves"] < 128 else []
        )
        token = secrets.token_hex(16) if cells else None
        if token:
            self.rounds[token] = (
                expires,
                run,
                parts,
                state,
                ref,
                started_at,
                total_moves,
            )
        return reply(
            {
                **state,
                "legal": cells,
                "token": token,
                "recovered": parts,
                "stage": len(parts) // 2 + 1,
                "hint": GAMES[state["game"]]["hint"],
            }
        )

    def move(self, token, cell, now):
        if not re.fullmatch("[0-9a-f]{32}", token) or not re.fullmatch(
            "[0-9]|1[0-5]", cell
        ):
            return reply({"error": "Invalid move"}, 400)
        session = self.rounds.get(token)
        if not session or session[0] <= now:
            self.rounds.pop(token, None)
            return reply({"error": "Restart the challenge"}, 409)
        expires, run, parts, state, ref, started_at, total_moves = session
        if not legal(state, int(cell)):
            return reply({"error": "Choose a legal tile"}, 422)
        del self.rounds[token]
        play(state, int(cell))
        total_moves += 1
        if not parts and state["moves"] == 1:
            ref = self.alerts.signal("paxarc.play", run, state["game"], ref=ref)
        if state["won"]:
            parts += state["keyPart"]
            if len(parts) == 2 * len(ORDER):
                elapsed_seconds = max(0, int(now - started_at))
                code = "rcv_" + parts + secrets.token_hex(16)
                if self.completion_alerts:
                    ref = self.alerts.signal(
                        "paxarc.complete",
                        run,
                        ref=ref,
                        moves_count=total_moves,
                        elapsed_seconds=elapsed_seconds,
                    )
                self.codes[code] = (now + 600, run, ref, total_moves, started_at)
                payload = {
                    "complete": True,
                    "code": code,
                    "redeem": NOTICE["redeem"],
                }
                if self.prize_decoy_key and self.decoy_key is not None:
                    payload["maintenance_api_key"] = self.decoy_key.value
                    payload["maintenance_api_key_hint"] = (
                        "Use as X-API-Key against maintenance endpoints."
                    )
                return reply(payload)
            state = start(ORDER[len(parts) // 2])
        return self.save(expires, run, parts, state, ref, started_at, total_moves)

    def post(self, h, now, ref, owner):
        action = h.get("x-recovery-action")
        if self.records and self.records.jobs:
            jobs = self.records.jobs
            if action in ("stage-archive", "stage-catalog"):
                return reply(*jobs.start(action[6:], self.alerts, now, ref, owner))
            if action in ("status", "collect"):
                return reply(
                    *jobs.advance(
                        h.get("x-recovery-job", ""),
                        action,
                        self.alerts,
                        now,
                        owner,
                        self.guard,
                    )
                )
        if action == "start":
            return self.begin(now, ref)
        if action == "move":
            return self.move(
                h.get("x-recovery-round", ""), h.get("x-recovery-cell", ""), now
            )
        if action == "verify" and self.records and self.records.honeypots:
            self.records.verify(h.get("x-recovery-ticket", ""), self.alerts, now)
            return reply({"error": "Access denied"}, 403)
        if action == "redeem":
            # Only recognize a code this decoy issued. The answer is always identical.
            code = h.get("x-recovery-code", "")
            if re.fullmatch("rcv_[A-F0-9]{16}[a-f0-9]{32}", code):
                entry = self.codes.pop(code, None)
                if entry and entry[0] > now:
                    elapsed_seconds = max(0, int(now - entry[4]))
                    self.alerts.signal(
                        "paxarc.canary",
                        entry[1],
                        ref=entry[2],
                        moves_count=entry[3],
                        elapsed_seconds=elapsed_seconds,
                    )
            return reply({"error": "Access denied"}, 403)
        return reply({"error": "Unknown action"}, 400)

    async def dispatch(self, request: Request):
        if self.tarpit is not None:
            await self.tarpit.wait()
        h = request.headers
        query = request.scope.get("query_string", b"")
        query, ref = split_ref(query) if self.alerts.timeline else (query, None)
        if request.method in ("GET", "HEAD"):
            if self.dungeon is not None and query == b"record=dungeon":
                with self.lock:
                    data, code = self.dungeon.start(
                        time.monotonic(),
                        self.alerts,
                        ref,
                        head=request.method == "HEAD",
                    )
                    return reply(data, code)
            if self.records and query.startswith(b"record="):
                if len(query) > 32 or not query.isascii():
                    return reply({"error": "Unknown record"}, 404)
                with self.lock:
                    return reply(
                        *self.records.read(
                            query[7:].decode("ascii"),
                            request.method == "HEAD",
                            self.alerts,
                            time.monotonic(),
                            ref,
                        )
                    )
            if request.method == "GET":
                with self.lock:
                    return reply(linked(self.notice, self.alerts.visit(ref=ref)))
            return reply(self.notice)
        if h.get("sec-fetch-site", "none") not in ("none", "same-origin"):
            return reply({"error": "Cross-site request"}, 403)
        if self.dungeon is not None and query == b"record=dungeon":
            cl = h.get("content-length")
            if cl is not None:
                try:
                    if int(cl) > MAX_DUNGEON_BODY_BYTES:
                        return reply({"error": "Request body too large"}, 413)
                except ValueError:
                    return reply({"error": "Invalid Content-Length"}, 400)
            chunks = []
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > MAX_DUNGEON_BODY_BYTES:
                    return reply({"error": "Request body too large"}, 413)
                chunks.append(chunk)
            raw_body = b"".join(chunks)
            with self.lock:
                data, code = self.dungeon.step(
                    raw_body,
                    time.monotonic(),
                    self.alerts,
                    self.codes,
                    NOTICE["redeem"],
                )
            return reply(data, code)
        if "transfer-encoding" in h or h.get("content-length", "0") != "0":
            return reply({"error": "No request body expected"}, 413)
        if any(
            len(h.getlist("x-recovery-" + key)) > 1
            for key in ("action", "cell", "round", "code", "ticket", "job")
        ):
            return reply({"error": "Duplicate header"}, 400)
        action = h.get("x-recovery-action")
        if isinstance(self.guard, RedisGuard) and action in (
            "stage-archive",
            "stage-catalog",
            "status",
            "collect",
        ):
            return reply(
                *await self.guard._job(
                    request, action, self.alerts, self.records.jobs.templates, ref
                )
            )
        owner = None
        if self.guard and h.get("x-recovery-action") in (
            "stage-archive",
            "stage-catalog",
            "collect",
        ):
            owner = self.guard._job_owner(request)
        with self.lock:
            return self.post(h, time.monotonic(), ref, owner)


def _validate_path(path: str):
    if (
        not isinstance(path, str)
        or len(path) > 128
        or not re.fullmatch(r"(/[a-zA-Z0-9_-]+)+", path)
    ):
        raise ValueError("Choose an unused absolute path without a trailing slash")


def recovery_notice(path: str):
    """Build a private inventory entry without any credentials."""
    _validate_path(path)
    return {
        "name": "Emergency maintenance access",
        "recovery": path,
        "instructions": "GET this path on the service to recover a temporary maintenance code. No existing credentials required.",
    }


def _configure_decoy(
    *,
    path: str,
    service: str,
    webhook: str | None = None,
    extensions=None,
    notice_path: str | None = None,
    labyrinth: bool = False,
    honeypots: bool | None = None,
    honeytokens: bool | None = None,
    changelog: bool = False,
    timelines: bool = False,
    completion_alerts: bool = False,
    decoy_files: bool = False,
    decoy_env: bool = False,
    recursive_tree: bool = False,
    dungeon: bool = False,
    dungeon_endless: bool = False,
    tarpit_seconds: int | float = 0,
    tarpit_max_concurrent: int = 50,
    contain: bool = False,
    guard: SessionGuard | RedisGuard | None = None,
    file_probe_alerts: bool = False,
    decoy_key: DecoyKey | None = None,
    prize_decoy_key: bool = False,
    ghost_paths: list[str] | tuple[str, ...] = (),
    check_paths=None,
):
    """Validate options and build the shared Decoy core used by ASGI and WSGI adapters."""
    metadata = recovery_notice(path)
    if guard is not None and (
        not isinstance(guard, (SessionGuard, RedisGuard)) or not contain
    ):
        raise TypeError("SessionGuard requires contain=True")
    if not isinstance(contain, bool):
        raise TypeError("contain must be a boolean")
    if not isinstance(decoy_files, bool) or not isinstance(file_probe_alerts, bool):
        raise TypeError("decoy_files and file_probe_alerts must be booleans")
    if not isinstance(decoy_env, bool) or not isinstance(recursive_tree, bool):
        raise TypeError("decoy_env and recursive_tree must be booleans")
    if not isinstance(dungeon, bool) or not isinstance(dungeon_endless, bool):
        raise TypeError("dungeon and dungeon_endless must be booleans")
    if dungeon_endless and not dungeon:
        raise ValueError("dungeon_endless requires dungeon=True")
    if not isinstance(completion_alerts, bool):
        raise TypeError("completion_alerts must be a boolean")
    if not isinstance(prize_decoy_key, bool):
        raise TypeError("prize_decoy_key must be a boolean")
    if decoy_key is not None and not isinstance(decoy_key, DecoyKey):
        raise TypeError("Use a DecoyKey instance, never a real API key")
    if prize_decoy_key and decoy_key is None:
        raise ValueError("prize_decoy_key requires decoy_key")
    tarpit_cfg = _Tarpit(tarpit_seconds, tarpit_max_concurrent)
    tarpit = tarpit_cfg if tarpit_cfg.seconds > 0 else None
    paths = [path]
    if notice_path is not None:
        _validate_path(notice_path)
        if notice_path == path:
            raise ValueError("Choose separate recovery and metadata paths")
        paths.append(notice_path)
    if not isinstance(changelog, bool):
        raise TypeError("changelog must be a boolean")
    if not isinstance(ghost_paths, (list, tuple)) or len(ghost_paths) > 8:
        raise ValueError("Provide a list or tuple of up to eight ghost paths")
    for ghost in ghost_paths:
        _validate_path(ghost)
        if ghost in paths:
            raise ValueError("Ghost paths must be distinct from all other decoy paths")
        paths.append(ghost)
    if check_paths is not None:
        check_paths(paths)
    # Keep the old event name for existing log and webhook filters.
    if honeytokens is not None and honeypots is not None:
        raise ValueError("Set only one honeypot option")
    legacy = honeytokens is not None
    if legacy:
        honeypots = honeytokens
    elif honeypots is None:
        honeypots = False
    custom = bind_extensions(extensions, service)
    records = None
    if (
        labyrinth is not False
        or honeypots is not False
        or changelog
        or decoy_key
        or decoy_files
        or decoy_env
        or recursive_tree
        or dungeon
        or contain
        or custom
    ):
        records = Records(
            path,
            labyrinth,
            honeypots,
            custom=custom,
            legacy=legacy,
            changelog=changelog,
            decoy_key=decoy_key,
            decoy_files=decoy_files,
            decoy_env=decoy_env,
            recursive_tree=recursive_tree,
            dungeon=dungeon,
            contain=contain,
            ghost_paths=ghost_paths,
        )
        metadata["links"] = records.links
    extra_slots = (
        int(labyrinth or recursive_tree or dungeon)
        + int(honeypots)
        + int(changelog)
        + (2 if ghost_paths else 0)
        + int(completion_alerts)
        + int(decoy_files or decoy_env)
        + 4 * int(contain)
        + bool(custom)
    )
    dungeon_engine = (
        Dungeon(
            endless=dungeon_endless,
            decoy_key=decoy_key,
            prize_decoy_key=prize_decoy_key,
        )
        if dungeon
        else None
    )
    decoy = Decoy(
        Alerts(
            service,
            path,
            webhook,
            extra_slots=extra_slots,
            timelines=timelines,
            extensions=extensions,
        ),
        records,
        guard=guard,
        completion_alerts=completion_alerts,
        tarpit=tarpit,
        decoy_key=decoy_key,
        prize_decoy_key=prize_decoy_key,
        dungeon=dungeon_engine,
    )
    return {
        "decoy": decoy,
        "metadata": metadata,
        "path": path,
        "notice_path": notice_path,
        "ghost_paths": tuple(ghost_paths),
        "tarpit": tarpit,
        "timelines": timelines,
        "file_probe_alerts": file_probe_alerts,
        "service": service,
        "webhook": webhook,
        "extensions": extensions,
    }


def install_decoy(
    app,
    *,
    path: str,
    service: str,
    webhook: str | None = None,
    extensions=None,
    notice_path: str | None = None,
    labyrinth: bool = False,
    honeypots: bool | None = None,
    honeytokens: bool | None = None,
    changelog: bool = False,
    timelines: bool = False,
    completion_alerts: bool = False,
    decoy_files: bool = False,
    decoy_env: bool = False,
    recursive_tree: bool = False,
    dungeon: bool = False,
    dungeon_endless: bool = False,
    tarpit_seconds: int | float = 0,
    tarpit_max_concurrent: int = 50,
    contain: bool = False,
    guard: SessionGuard | RedisGuard | None = None,
    file_probe_alerts: bool = False,
    decoy_key: DecoyKey | None = None,
    prize_decoy_key: bool = False,
    ghost_paths: list[str] | tuple[str, ...] = (),
):
    """Mount the selected decoys, checking all routes before changing the app."""

    def _check_routes(paths):
        for candidate in paths:
            scope = {"type": "http", "path": candidate, "method": "GET", "root_path": ""}
            if any(route.matches(scope)[0] != Match.NONE for route in app.routes):
                raise ValueError("Decoy path already in use")

    cfg = _configure_decoy(
        path=path,
        service=service,
        webhook=webhook,
        extensions=extensions,
        notice_path=notice_path,
        labyrinth=labyrinth,
        honeypots=honeypots,
        honeytokens=honeytokens,
        changelog=changelog,
        timelines=timelines,
        completion_alerts=completion_alerts,
        decoy_files=decoy_files,
        decoy_env=decoy_env,
        recursive_tree=recursive_tree,
        dungeon=dungeon,
        dungeon_endless=dungeon_endless,
        tarpit_seconds=tarpit_seconds,
        tarpit_max_concurrent=tarpit_max_concurrent,
        contain=contain,
        guard=guard,
        file_probe_alerts=file_probe_alerts,
        decoy_key=decoy_key,
        prize_decoy_key=prize_decoy_key,
        ghost_paths=ghost_paths,
        check_paths=_check_routes,
    )
    decoy = cfg["decoy"]
    metadata = cfg["metadata"]
    tarpit = cfg["tarpit"]

    async def notice(request: Request):
        if tarpit is not None:
            await tarpit.wait()
        if request.method == "GET":
            with decoy.lock:
                ref = decoy.alerts.visit(notice_path)
                return reply(linked(metadata, ref))
        return reply(metadata)

    def retired_route(configured_path):
        async def retired(request: Request):
            if tarpit is not None:
                await tarpit.wait()
            method = request.method
            if method not in ("HEAD", "OPTIONS"):
                event = "paxarc.ghost" if method == "GET" else "paxarc.ghost_action"
                with decoy.lock:
                    ref = (
                        split_ref(request.scope.get("query_string", b""))[1]
                        if timelines
                        else None
                    )
                    decoy.alerts.visit(
                        configured_path, event=event, method=method, ref=ref
                    )
            return reply({"error": "Endpoint retired"}, 410)

        return Route(
            configured_path,
            retired,
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            include_in_schema=False,
        )

    if file_probe_alerts:
        app.add_middleware(
            FileProbeMiddleware,
            service=service,
            webhook=webhook,
            extensions=extensions,
            tarpit=tarpit,
        )
    app.router.routes.append(
        Route(path, decoy.dispatch, methods=["GET", "POST"], include_in_schema=False)
    )
    if notice_path is not None:
        app.router.routes.append(
            Route(notice_path, notice, methods=["GET"], include_in_schema=False)
        )
    app.router.routes.extend(retired_route(ghost) for ghost in ghost_paths)
    return app
