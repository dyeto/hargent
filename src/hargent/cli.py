"""`hargent` command line."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import os
import sys

import uvicorn

log = logging.getLogger("hargent")


def _load_app(target: str):
    module_name, _, attr = target.partition(":")
    sys.path.insert(0, os.getcwd())
    obj = getattr(importlib.import_module(module_name), attr or "app")
    from hargent import Hargent

    return obj.app if isinstance(obj, Hargent) else obj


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


async def _serve(app, host: str, port: int, demo_port: int | None) -> None:
    servers = [uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))]
    if demo_port:
        from hargent.testing.mcp_server import demo_app

        servers.append(
            uvicorn.Server(uvicorn.Config(demo_app(), host="127.0.0.1", port=demo_port, log_level="warning"))
        )
    await asyncio.gather(*(s.serve() for s in servers))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="hargent")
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
    demo = sub.add_parser("demo-mcp", help="Run the demo MCP server")
    demo.add_argument("--port", type=int, default=9100)
    demo.add_argument("--transport", choices=["http", "sse", "stdio"], default="http")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.command == "demo-mcp":
        from hargent.testing.mcp_server import build_demo_server, demo_app, demo_sse_app

        if args.transport == "stdio":
            build_demo_server().run("stdio")
        else:
            app = demo_sse_app() if args.transport == "sse" else demo_app()
            uvicorn.run(app, host="127.0.0.1", port=args.port)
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
