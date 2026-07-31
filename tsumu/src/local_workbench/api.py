"""Small localhost-only JSON API for Philip's read-only commands."""

from __future__ import annotations

import argparse
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .cli import execute, parser
from .tasks import TaskCoordinator

MAX_REQUEST_BYTES = 64 * 1024
MAX_ARGV_ITEMS = 64
MAX_ARG_LENGTH = 4096

_READ_ONLY_COMMANDS = {
    ("project", "status"),
    ("context", "build"),
    ("context", "changed"),
    ("session", "status"),
    ("search",),
    ("inspect",),
    ("test",),
    ("security", "scan"),
    ("git", "review"),
    ("storage", "report"),
    ("storage", "inventory"),
    ("storage", "schedule", "status"),
    ("metrics", "report"),
    ("savings", "report"),
    ("savings", "cycle", "status"),
    ("experiment", "report"),
    ("route", "recommend"),
    ("task", "contract"),
    ("reuse", "check"),
    ("reuse", "report"),
    ("handoff", "build"),
    ("portfolio", "summarize"),
    ("control", "prepare"),
    ("control", "finalize"),
    ("plan", "action"),
    ("prepare",),
    ("delivery", "acknowledge"),
    ("delivery", "status"),
    ("facts", "build"),
    ("proof", "build"),
    ("proof", "get"),
    ("proof", "expand"),
    ("proof", "handoff"),
    ("evidence", "get"),
    ("capsule", "get"),
    ("answer", "local"),
    ("delta", "structural"),
    ("delta", "verification"),
    ("resources", "status"),
    ("analysis", "graph"),
    ("analysis", "affected"),
    ("analysis", "consistency"),
    ("logs", "summarize"),
    ("homecore", "adapters"),
    ("homecore", "health"),
    ("stocks", "dataset", "status"),
    ("stocks", "backtest"),
    ("memory", "list"),
    ("memory", "search"),
    ("memory", "get"),
    ("recipe", "list"),
    ("recipe", "get"),
    ("recipe", "plan"),
}


def _response(ok: bool, **values: Any) -> dict[str, Any]:
    return {
        "schema_version": "1.1",
        "schema_compatibility": ["1.0"],
        "ok": ok,
        **values,
    }


def run_command(argv: Any) -> tuple[int, dict[str, Any]]:
    """Validate and execute a CLI argv array without invoking a subprocess."""
    if not isinstance(argv, list) or not argv or len(argv) > MAX_ARGV_ITEMS:
        return 400, _response(False, error={"type": "invalid_request", "message": "argv must be a non-empty JSON array"})
    if any(not isinstance(arg, str) or len(arg) > MAX_ARG_LENGTH for arg in argv):
        return 400, _response(False, error={"type": "invalid_request", "message": "argv items must be short strings"})
    clean = [arg for arg in argv if arg != "--json"]
    if {"--approve-local-generation", "--approve-isolated-execution"}.intersection(clean):
        return 403, _response(False, error={"type": "command_not_allowed", "message": "API permits test planning, not code execution"})
    if not any(clean[: len(prefix)] == list(prefix) for prefix in _READ_ONLY_COMMANDS):
        return 403, _response(False, error={"type": "command_not_allowed", "message": "API permits read-only commands only"})
    try:
        args = parser().parse_args(clean)
        return 200, execute(args)
    except SystemExit:
        return 400, _response(False, error={"type": "invalid_arguments", "message": "invalid command arguments"})
    except (ValueError, OSError) as exc:
        return 400, _response(False, error={"type": type(exc).__name__, "message": str(exc)})


class Handler(BaseHTTPRequestHandler):
    server_version = "PhilipAPI/1"

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send(200, _response(True, data={"service": "tsumu", "version": __version__, "mode": "read-only"}))
        elif parsed.path == "/v1/tasks":
            coordinator = getattr(self.server, "coordinator", None)
            if coordinator is None:
                self._send(503, _response(False, error={"type": "unavailable", "message": "task coordinator unavailable"}))
                return
            query = parse_qs(parsed.query)
            try:
                limit = int(query.get("limit", ["100"])[0])
                state = query.get("state", [None])[0]
                self._send(200, _response(True, data=coordinator.list(state, limit)))
            except ValueError as exc:
                self._send(400, _response(False, error={"type": "invalid_request", "message": str(exc)}))
        elif parsed.path.startswith("/v1/tasks/"):
            coordinator = getattr(self.server, "coordinator", None)
            if coordinator is None:
                self._send(503, _response(False, error={"type": "unavailable", "message": "task coordinator unavailable"}))
                return
            parts = parsed.path.strip("/").split("/")
            try:
                data = (
                    coordinator.result(parts[2])
                    if len(parts) == 4 and parts[3] == "result"
                    else coordinator.status(parts[2])
                    if len(parts) == 3
                    else None
                )
                if data is None:
                    raise ValueError("route not found")
                self._send(200, _response(True, data=data))
            except ValueError as exc:
                self._send(404, _response(False, error={"type": "not_found", "message": str(exc)}))
        else:
            self._send(404, _response(False, error={"type": "not_found", "message": "route not found"}))

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/v1/command" and parsed.path != "/v1/tasks" and not (
            parsed.path.startswith("/v1/tasks/")
            and (parsed.path.endswith("/cancel") or parsed.path.endswith("/resume"))
        ):
            self._send(404, _response(False, error={"type": "not_found", "message": "route not found"}))
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_REQUEST_BYTES:
            self._send(413, _response(False, error={"type": "request_too_large", "message": "request body limit is 65536 bytes"}))
            return
        try:
            request = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send(400, _response(False, error={"type": "invalid_json", "message": "body must be JSON"}))
            return
        if parsed.path == "/v1/command":
            if not isinstance(request, dict) or set(request) != {"argv"}:
                self._send(400, _response(False, error={"type": "invalid_request", "message": "body must contain only argv"}))
                return
            status, payload = run_command(request["argv"])
            self._send(status, payload)
            return
        coordinator = getattr(self.server, "coordinator", None)
        if coordinator is None:
            self._send(503, _response(False, error={"type": "unavailable", "message": "task coordinator unavailable"}))
            return
        try:
            if parsed.path.endswith("/cancel"):
                task_id = parsed.path.strip("/").split("/")[2]
                self._send(200, _response(True, data=coordinator.cancel(task_id)))
                return
            if parsed.path.endswith("/resume"):
                task_id = parsed.path.strip("/").split("/")[2]
                self._send(200, _response(True, data=coordinator.resume(task_id)))
                return
            allowed = {
                "argv", "project", "priority", "depends_on", "cache_key",
                "deadline", "max_retries",
            }
            if not isinstance(request, dict) or not set(request) <= allowed or "argv" not in request:
                raise ValueError("invalid task request")
            task = coordinator.submit(
                request["argv"], request.get("project"), int(request.get("priority", 0)),
                dependencies=request.get("depends_on", []),
                cache_key=request.get("cache_key"),
                deadline=request.get("deadline"),
                max_retries=int(request.get("max_retries", 0)),
            )
            self._send(202, _response(True, data=task))
        except (ValueError, TypeError) as exc:
            self._send(400, _response(False, error={"type": "invalid_request", "message": str(exc)}))

    def log_message(self, format: str, *args: Any) -> None:
        # Avoid persisting command arguments, paths, or query strings in access logs.
        return


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    address = ipaddress.ip_address(host)
    if not address.is_loopback:
        raise ValueError("Philip API can bind only to a loopback address")
    server = ThreadingHTTPServer((host, port), Handler)
    server.coordinator = TaskCoordinator()  # type: ignore[attr-defined]
    print(f"Philip API listening on http://{host}:{server.server_port} (read-only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.coordinator.close()  # type: ignore[attr-defined]


def main() -> int:
    arg_parser = argparse.ArgumentParser(description="Philip localhost read-only API")
    arg_parser.add_argument("--host", default="127.0.0.1")
    arg_parser.add_argument("--port", type=int, default=8765)
    args = arg_parser.parse_args()
    try:
        serve(args.host, args.port)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
