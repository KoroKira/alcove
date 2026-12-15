"""``alcove`` command-line entry point.

Commands (lot 1, issue #61): search, capture, list, export, whoami.
Configuration precedence: flags > environment > config file > defaults.
The API token only ever comes from the environment or the config file —
never from a command-line flag (shell history) and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, TextIO

from . import __version__
from .client import AlcoveClient, AlcoveError, ConfigError, Transport
from .render import render_pad_markdown, render_workspace_markdown

DEFAULT_BASE_URL = "http://localhost:8000"
MAX_TITLE_LENGTH = 100  # server-side CreatePadRequest limit


# -- configuration -----------------------------------------------------------


def default_config_path(env: dict[str, str]) -> Path:
    xdg = env.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "alcove" / "config.toml"


def load_config_file(path: Path, *, required: bool) -> dict[str, Any]:
    if not path.exists():
        if required:
            raise ConfigError(f"Config file not found: {path}")
        return {}
    try:
        import tomllib
    except ModuleNotFoundError:  # Python < 3.11
        raise ConfigError(
            "Reading a config file needs Python 3.11+; use the "
            "ALCOVE_BASE_URL / ALCOVE_API_TOKEN environment variables instead."
        ) from None
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"Could not read config file {path}: {error}") from error
    section = data.get("alcove")
    return section if isinstance(section, dict) else data


def resolve_settings(
    args: argparse.Namespace, env: dict[str, str]
) -> tuple[str, str]:
    config_path = Path(args.config) if args.config else default_config_path(env)
    config = load_config_file(config_path, required=bool(args.config))
    base_url = (
        args.base_url
        or env.get("ALCOVE_BASE_URL")
        or config.get("base_url")
        or DEFAULT_BASE_URL
    )
    token = env.get("ALCOVE_API_TOKEN") or config.get("token") or ""
    return str(base_url), str(token)


# -- argument parsing ---------------------------------------------------------


def _limit(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 100:
        raise argparse.ArgumentTypeError("limit must be between 1 and 100")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alcove",
        description=(
            "Search, capture and export Alcove pads from the terminal. "
            "Authenticates with a scoped API token from ALCOVE_API_TOKEN "
            "(or the config file); see cli/README.md."
        ),
    )
    parser.add_argument("--version", action="version", version=f"alcove {__version__}")
    # Global options, accepted before or after the subcommand. The
    # subparser copies use SUPPRESS defaults so they never clobber a
    # value already parsed at the top level.
    def add_common(target: argparse.ArgumentParser, *, suppress: bool) -> None:
        default = argparse.SUPPRESS if suppress else None
        target.add_argument(
            "--base-url",
            default=default,
            help="Alcove base URL (default: $ALCOVE_BASE_URL, config file, "
            f"or {DEFAULT_BASE_URL})",
        )
        target.add_argument(
            "--config",
            default=default,
            help="Config file path (default: $XDG_CONFIG_HOME/alcove/config.toml)",
        )
        target.add_argument(
            "--timeout",
            type=float,
            default=argparse.SUPPRESS if suppress else 30.0,
            help="HTTP timeout in seconds (default: 30)",
        )

    add_common(parser, suppress=False)
    common = argparse.ArgumentParser(add_help=False)
    add_common(common, suppress=True)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    search = sub.add_parser("search", parents=[common], help="Search pads by name and content")
    search.add_argument("query", nargs="+", help="Search terms")
    search.add_argument("--limit", type=_limit, default=20, help="Max results (1-100, default: 20)")
    search.add_argument("--json", action="store_true", help="Print raw JSON")

    capture = sub.add_parser(
        "capture", parents=[common], help="Create a markdown note pad from arguments or stdin"
    )
    capture.add_argument("text", nargs="*", help="Note text ('-' or nothing reads stdin)")
    capture.add_argument("--title", help="Pad title (default: first line of the note)")
    capture.add_argument("--json", action="store_true", help="Print the created pad as JSON")

    list_cmd = sub.add_parser("list", aliases=["ls"], parents=[common], help="List your pads")
    list_cmd.add_argument("--json", action="store_true", help="Print raw JSON")

    export = sub.add_parser("export", parents=[common], help="Export one pad, or the workspace pad list")
    export.add_argument("pad_id", nargs="?", help="Pad id (omit to export the workspace list)")
    export.add_argument(
        "--format",
        choices=["json", "markdown"],
        help="Output format (default: markdown for a pad, json for the workspace)",
    )
    export.add_argument("-o", "--output", help="Write to this file instead of stdout")

    whoami = sub.add_parser("whoami", parents=[common], help="Show the account the token belongs to")
    whoami.add_argument("--json", action="store_true", help="Print raw JSON")
    return parser


# -- commands -----------------------------------------------------------------


def _print_json(payload: Any, out: TextIO) -> None:
    out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def cmd_search(client: AlcoveClient, args: argparse.Namespace, out: TextIO) -> int:
    results = client.search(" ".join(args.query), limit=args.limit)
    if args.json:
        _print_json(results, out)
        return 0
    if not results:
        out.write("No pads matched.\n")
        return 0
    for result in results:
        out.write(f"{result.get('pad_name') or 'Untitled'}  ({result.get('pad_id')})\n")
        for match in result.get("matches") or []:
            excerpt = " ".join(str(match.get("excerpt") or match.get("text") or "").split())
            if excerpt:
                out.write(f"    {excerpt}\n")
    return 0


def derive_title(content: str, explicit: Optional[str]) -> str:
    if explicit and explicit.strip():
        return explicit.strip()[:MAX_TITLE_LENGTH]
    for line in content.splitlines():
        cleaned = line.strip().lstrip("#").strip()
        if cleaned:
            return cleaned[:MAX_TITLE_LENGTH]
    return "Capture " + datetime.now().strftime("%Y-%m-%d %H:%M")


def cmd_capture(
    client: AlcoveClient, args: argparse.Namespace, out: TextIO, stdin: TextIO
) -> int:
    if not args.text or args.text == ["-"]:
        content = stdin.read()
    else:
        content = " ".join(args.text)
    content = content.rstrip("\n")
    if not content.strip():
        raise ConfigError(
            "Nothing to capture: pass the note text as arguments or pipe it on stdin."
        )
    pad = client.create_document_pad(derive_title(content, args.title), content)
    if args.json:
        _print_json(pad, out)
    else:
        out.write(f"Created pad {pad.get('id')} — {pad.get('display_name')}\n")
    return 0


def cmd_list(client: AlcoveClient, args: argparse.Namespace, out: TextIO) -> int:
    pads = client.list_pads()
    if args.json:
        _print_json(pads, out)
        return 0
    if not pads:
        out.write("No pads yet. Capture one with: alcove capture \"hello\"\n")
        return 0
    for pad in pads:
        updated = (pad.get("updated_at") or "")[:10]
        out.write(
            f"{pad.get('id')}  {pad.get('pad_type') or '?':<9} {updated:<10}  "
            f"{pad.get('display_name') or 'Untitled'}\n"
        )
    return 0


def cmd_export(client: AlcoveClient, args: argparse.Namespace, out: TextIO) -> int:
    fmt = args.format or ("markdown" if args.pad_id else "json")
    if args.pad_id:
        try:
            uuid.UUID(args.pad_id)
        except ValueError:
            raise ConfigError(
                f"Invalid pad id {args.pad_id!r}: expected a UUID "
                "(see `alcove list`)."
            ) from None
        response = client.get_pad(args.pad_id)
        text = (
            json.dumps(response, indent=2, ensure_ascii=False) + "\n"
            if fmt == "json"
            else render_pad_markdown(response)
        )
    else:
        pads = client.list_pads()
        if fmt == "json":
            envelope = {
                "format": "alcove.cli-export/v1",
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "pads": pads,
            }
            text = json.dumps(envelope, indent=2, ensure_ascii=False) + "\n"
        else:
            text = render_workspace_markdown(pads)
    if args.output:
        try:
            Path(args.output).write_text(text, encoding="utf-8")
        except OSError as error:
            raise ConfigError(f"Could not write {args.output}: {error}") from error
    else:
        out.write(text)
    return 0


def cmd_whoami(client: AlcoveClient, args: argparse.Namespace, out: TextIO) -> int:
    me = client.me()
    if args.json:
        _print_json(me, out)
    else:
        name = me.get("name") or me.get("username") or "?"
        count = len(me.get("pads") or [])
        noun = "pad" if count == 1 else "pads"
        out.write(f"{name} <{me.get('email') or '?'}> ({count} {noun})\n")
    return 0


# -- entry point ---------------------------------------------------------------


def main(
    argv: Optional[list[str]] = None,
    *,
    env: Optional[dict[str, str]] = None,
    transport: Optional[Transport] = None,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    args = build_parser().parse_args(argv)
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    try:
        base_url, token = resolve_settings(args, dict(os.environ if env is None else env))
        client = AlcoveClient(base_url, token, timeout=args.timeout, transport=transport)
        if args.command == "search":
            return cmd_search(client, args, out)
        if args.command == "capture":
            return cmd_capture(client, args, out, stdin or sys.stdin)
        if args.command in ("list", "ls"):
            return cmd_list(client, args, out)
        if args.command == "export":
            return cmd_export(client, args, out)
        if args.command == "whoami":
            return cmd_whoami(client, args, out)
        raise ConfigError(f"Unknown command: {args.command}")
    except AlcoveError as error:
        err.write(f"alcove: error: {error}\n")
        return error.exit_code


def main_entry() -> None:
    sys.exit(main())


if __name__ == "__main__":
    main_entry()
