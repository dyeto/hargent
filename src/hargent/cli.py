"""`hargent` command line."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import os
import signal
import sys

import uvicorn

log = logging.getLogger("hargent")


def _load_app(target: str):
    module_name, _, attr = target.partition(":")
    sys.path.insert(0, os.getcwd())
    obj = getattr(importlib.import_module(module_name), attr or "app")
    from hargent import Hargent

    return obj.app if isinstance(obj, Hargent) else obj


def _load_harness(target: str | None):
    """The `Hargent` of `module:attribute` (a Hargent, or its FastAPI app), or one from hargent.yaml."""
    from hargent import Hargent

    if target is None:
        return Hargent()
    module_name, _, attr = target.partition(":")
    sys.path.insert(0, os.getcwd())
    obj = getattr(importlib.import_module(module_name), attr or "app")
    if isinstance(obj, Hargent):
        return obj
    harness = getattr(getattr(obj, "state", None), "harness", None)
    if harness is None:
        raise SystemExit(f"{target} is not a Hargent instance or the app of one")
    return harness


async def _work(harness, *, schedule: bool = False) -> None:
    """Run runs (or, with `schedule`, the scheduler) until SIGTERM or Ctrl-C; a worker then hands unfinished
    runs back to the queue."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await harness.start(serve=False, work=not schedule, schedule=schedule)
    try:
        await stop.wait()
        log.info("Stopping" if schedule else "Stopping: waiting for the runs in progress")
    finally:
        await harness.stop()


def _default_app(demo_mcp_url: str | None):
    from hargent import Agent, Hargent, McpServer
    from hargent.tools import mcp_tools

    servers = [McpServer(name="demo", url=demo_mcp_url)] if demo_mcp_url else []
    tools = [mcp_tools("demo")] if demo_mcp_url else []
    starters = ["/tools", "/think Plan my day"]
    if demo_mcp_url:
        starters.append("/tool demo__get_time ; /tool demo__list_tickets")
    agent = Agent(name="assistant", title="Assistant", tools=tools, starters=starters)
    return Hargent(mcp_servers=servers, agents=[agent]).app


def _admin_command(args: argparse.Namespace) -> str:
    from pathlib import Path

    from hargent import commands
    from hargent.config.settings import Settings

    if args.command == "init":
        return "\n".join(commands.init(Path.cwd()))
    settings = Settings()
    if args.command == "db":
        return asyncio.run(commands.db_upgrade(settings))
    password = commands.read_password(args.password_stdin)
    return asyncio.run(commands.create_user(settings, args.email, args.name, password, args.admin))


def _health(config: str | None) -> str | None:
    from hargent import commands
    from hargent.config.loader import load_config
    from hargent.config.settings import Settings

    settings = Settings()
    executor = settings.executor
    path = (
        config
        or os.environ.get("HARGENT_CONFIG")
        or ("hargent.yaml" if os.path.exists("hargent.yaml") else None)
    )
    if executor is None and path:
        executor = load_config(path).executor.provider
    return asyncio.run(commands.health(settings, executor or "local"))


async def _serve(app, host: str, port: int, demo_port: int | None) -> None:
    servers = [uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))]
    if demo_port:
        from hargent.testing.mcp_server import demo_app

        servers.append(
            uvicorn.Server(uvicorn.Config(demo_app(), host="127.0.0.1", port=demo_port, log_level="warning"))
        )
    await asyncio.gather(*(s.serve() for s in servers))


def main(argv: list[str] | None = None) -> None:
    from hargent import __version__

    parser = argparse.ArgumentParser(prog="hargent")
    parser.add_argument("--version", action="version", version=f"hargent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_ in (("dev", "Run locally (SQLite, in-process executor)"), ("serve", "Run the server")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--app", help="module:attribute of a Hargent instance or FastAPI app")
        p.add_argument("--config", help="hargent.yaml to load (default: HARGENT_CONFIG, then ./hargent.yaml)")
        p.add_argument("--host", default="127.0.0.1" if name == "dev" else "0.0.0.0")
        p.add_argument("--port", type=int, default=8000)
        if name == "dev":
            p.add_argument("--demo-mcp", action="store_true", help="Start the demo MCP server and use it")
            p.add_argument("--demo-mcp-port", type=int, default=9100)
    worker = sub.add_parser("worker", help="Run runs taken from the queue (HARGENT_EXECUTOR=worker)")
    worker.add_argument("--app", help="module:attribute of the Hargent instance (or its FastAPI app)")
    worker.add_argument(
        "--config", help="hargent.yaml to load (default: HARGENT_CONFIG, then ./hargent.yaml)"
    )
    worker.add_argument("--concurrency", type=int, help="runs at once (default: HARGENT_WORKER_CONCURRENCY)")
    scheduler = sub.add_parser(
        "scheduler", help="Start schedules' runs at their times (HARGENT_EXECUTOR=worker)"
    )
    scheduler.add_argument("--app", help="module:attribute of the Hargent instance (or its FastAPI app)")
    scheduler.add_argument(
        "--config", help="hargent.yaml to load (default: HARGENT_CONFIG, then ./hargent.yaml)"
    )
    sub.add_parser("init", help="Write hargent.yaml and .env (with a secret key) in this folder")
    health = sub.add_parser(
        "health",
        help="Exit 0 when the database (and Redis with HARGENT_EXECUTOR=worker) answers, 1 otherwise",
    )
    health.add_argument("--config", help="hargent.yaml to read the executor from (default: ./hargent.yaml)")
    db = sub.add_parser("db", help="Database").add_subparsers(dest="db_command", required=True)
    db.add_parser("upgrade", help="Apply database migrations")
    admin = sub.add_parser("admin", help="Administration").add_subparsers(dest="admin_command", required=True)
    user = admin.add_parser("create-user", help="Create a user that signs in with a password")
    user.add_argument("--email", required=True)
    user.add_argument("--name", default="")
    user.add_argument("--admin", action="store_true", help="Give the admin role")
    user.add_argument("--password-stdin", action="store_true", help="Read the password from standard input")
    demo = sub.add_parser("demo-mcp", help="Run the demo MCP server")
    demo.add_argument("--host", default="127.0.0.1")
    demo.add_argument("--port", type=int, default=9100)
    demo.add_argument("--transport", choices=["http", "sse", "stdio"], default="http")
    demo.add_argument(
        "--auth",
        choices=["none", "oauth", "api_key", "obo"],
        default="none",
        help="Require a sign-in (http only): oauth, an API key `demo-<name>`, or obo: tokens from --issuer",
    )
    demo.add_argument("--issuer", default="", help="obo: the OpenID Connect provider (e.g. hargent demo-idp)")
    demo.add_argument("--audience", default="demo-mcp", help="obo: the audience the tokens must name")
    idp = sub.add_parser("demo-idp", help="Run a fake OpenID Connect provider (to try sign-in)")
    idp.add_argument("--host", default="127.0.0.1")
    idp.add_argument("--port", type=int, default=9200)
    args = parser.parse_args(argv)

    if args.command in ("init", "db", "admin"):
        print(_admin_command(args))
        return
    if args.command == "health":
        if problem := _health(args.config):
            print(f"hargent health: {problem}", file=sys.stderr)
            raise SystemExit(1)
        return
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.command == "demo-idp":
        from hargent.testing.idp import demo_idp_app

        uvicorn.run(demo_idp_app(), host=args.host, port=args.port)
        return
    if args.command == "demo-mcp":
        from hargent.testing.mcp_server import build_demo_server, demo_app, demo_sse_app

        if args.auth != "none":
            from hargent.testing.mcp_auth import secured_demo_app

            if args.transport != "http":
                parser.error("--auth needs --transport http")
            if args.auth == "obo" and not args.issuer:
                parser.error("--auth obo needs --issuer")
            app = secured_demo_app(args.auth, args.host, issuer=args.issuer, audience=args.audience)
            uvicorn.run(app, host=args.host, port=args.port)
        elif args.transport == "stdio":
            build_demo_server().run("stdio")
        else:
            app = demo_sse_app(args.host) if args.transport == "sse" else demo_app(args.host)
            uvicorn.run(app, host=args.host, port=args.port)
        return
    if args.command in ("worker", "scheduler"):
        if getattr(args, "concurrency", None):
            os.environ["HARGENT_WORKER_CONCURRENCY"] = str(args.concurrency)
        if args.config:
            os.environ["HARGENT_CONFIG"] = args.config
        elif "HARGENT_CONFIG" not in os.environ and os.path.exists("hargent.yaml"):
            os.environ["HARGENT_CONFIG"] = "hargent.yaml"
        try:
            asyncio.run(_work(_load_harness(args.app), schedule=args.command == "scheduler"))
        except RuntimeError as exc:
            raise SystemExit(f"hargent {args.command}: {exc}") from None
        return
    demo_port = args.demo_mcp_port if getattr(args, "demo_mcp", False) else None
    if args.config:
        os.environ["HARGENT_CONFIG"] = args.config
    elif not demo_port and "HARGENT_CONFIG" not in os.environ and os.path.exists("hargent.yaml"):
        os.environ["HARGENT_CONFIG"] = "hargent.yaml"
    if args.app:
        app = _load_app(args.app)
    elif "HARGENT_CONFIG" in os.environ and not demo_port:
        from hargent import Hargent

        log.info("Loading %s", os.environ["HARGENT_CONFIG"])
        app = Hargent().app
    else:
        app = _default_app(f"http://127.0.0.1:{demo_port}/mcp" if demo_port else None)
    asyncio.run(_serve(app, args.host, args.port, demo_port))


if __name__ == "__main__":
    main()
