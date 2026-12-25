"""Deliver Groundhog outbox items through OpenClaw Telegram.

OpenClaw owns delivery. This bridge uses Groundhog MCP for outbox state and
OpenClaw's configured Telegram channel for transport. It marks an outbox row as
delivered only after OpenClaw reports a successful send.
"""
import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
from contextlib import closing
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scheduler.history import track

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _payload_dict(item: dict[str, Any]) -> dict[str, Any]:
    payload = item.get("payload")
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, str) and payload.strip():
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            return {"message": payload}
    return {}


def _format_message(item: dict[str, Any]) -> str:
    payload = _payload_dict(item)
    message = payload.get("message")
    if message:
        return str(message)

    event_type = item.get("event_type", "groundhog_event")
    details = [
        str(payload[key])
        for key in ("ticker", "alert_type", "date")
        if payload.get(key)
    ]
    suffix = f" ({', '.join(details)})" if details else ""
    return f"Groundhog {event_type}{suffix}"


async def _call_groundhog_tool(name: str, args: dict[str, Any]) -> Any:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server.server"],
        cwd=str(PROJECT_ROOT),
        env=dict(os.environ),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, args)
            text = result.content[0].text if result.content else "null"
            if result.is_error:
                raise RuntimeError(text)
            if result.structured_content is not None:
                return result.structured_content["rows"]
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text


def _send_telegram(target: str, message: str, dry_run: bool) -> bool:
    if dry_run:
        print(f"DRY RUN send to {target}: {message}")
        return True

    proc = subprocess.run(
        [
            "openclaw",
            "message",
            "send",
            "--channel",
            "telegram",
            "--target",
            target,
            "--message",
            message,
            "--json",
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    if proc.returncode != 0:
        return False
    try:
        response = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return False
    payload = response.get("payload") if isinstance(response, dict) else None
    return bool((payload or {}).get("ok", response.get("ok", False)))


def _deliver_item(item, target, dry_run):
    message = _format_message(item)
    if dry_run or _payload_dict(item).get("alert_type") != "price_level":
        return _send_telegram(target, message, dry_run)

    # A successful send can outlive a failed MCP acknowledgment. Serialize
    # concurrent bridge runs and retry only the acknowledgment in that case.
    from config.settings import DB_PATH

    path = DB_PATH.resolve().with_suffix(".telegram-receipts.sqlite")
    with closing(sqlite3.connect(path, timeout=60)) as receipts, receipts:
        receipts.execute("BEGIN IMMEDIATE")
        receipts.execute("CREATE TABLE IF NOT EXISTS sent (outbox_id TEXT PRIMARY KEY)")
        if receipts.execute("SELECT 1 FROM sent WHERE outbox_id = ?", [item["id"]]).fetchone():
            return True
        if not _send_telegram(target, message, False):
            return False
        receipts.execute("INSERT INTO sent VALUES (?)", [item["id"]])
        return True


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deliver pending Groundhog outbox rows via OpenClaw Telegram."
    )
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument(
        "--target",
        default=os.environ.get("OPENCLAW_TELEGRAM_TARGET"),
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.target:
        parser.error("set --target or OPENCLAW_TELEGRAM_TARGET")

    with track("notifications.deliver", dry_run=args.dry_run) as outcome:
        code = await _deliver_pending(args, outcome)
        if code:
            outcome.failed("OutboxReadError" if code == 2 else "DeliveryError")
        return code


async def _deliver_pending(args, outcome):
    try:
        pending = await _call_groundhog_tool("get_pending_outbox", {"limit": args.limit})
    except RuntimeError as error:
        print(f"Groundhog outbox read failed: {error}", file=sys.stderr)
        return 2
    if not isinstance(pending, list):
        print(f"Unexpected get_pending_outbox result: {pending!r}", file=sys.stderr)
        return 2
    outcome.records = 0
    if not pending:
        print("Groundhog outbox: no pending items.")
        return 0

    delivered = 0
    failed = 0
    for item in pending:
        outbox_id = item.get("id")
        if not outbox_id:
            print(f"Skipping item without id: {item!r}", file=sys.stderr)
            failed += 1
            continue

        if not _deliver_item(item, args.target, args.dry_run):
            print(f"Delivery failed; leaving outbox pending: {outbox_id}", file=sys.stderr)
            failed += 1
            continue

        if not args.dry_run:
            try:
                ack = await _call_groundhog_tool("mark_outbox_delivered", {"outbox_id": outbox_id})
                if not isinstance(ack, list) or not any(
                    row.get("id") == outbox_id and row.get("status") == "delivered"
                    for row in ack if isinstance(row, dict)
                ):
                    raise RuntimeError("Groundhog did not confirm delivery.")
            except RuntimeError as error:
                print(f"Sent outbox item {outbox_id} but could not acknowledge it: {error}", file=sys.stderr)
                failed += 1
                continue
            print(f"Delivered Groundhog outbox item: {outbox_id}")
        else:
            print(f"Would deliver Groundhog outbox item: {outbox_id}")
        delivered += 1

    outcome.records = delivered
    action = "would_deliver" if args.dry_run else "delivered"
    print(f"Groundhog outbox delivery complete: {action}={delivered} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
