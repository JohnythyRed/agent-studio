"""Run scenario groups from the command line (e.g. in CI):

    python -m tester.cli --target http://localhost:8000 --token as_… [--groups smoke,runs] [--callback URL]

Exit code 0 when nothing failed. For the webhook scenarios the tester's own server must be running
(the callback URL), so from the CLI they need `--serve` (starts the receiver on --port).
"""

import argparse
import asyncio
import os
import sys

from . import (
    scenarios,  # noqa: F401
    store,
)
from .config import DEFAULT_CALLBACK, DEFAULT_TARGET
from .framework import GROUPS, RunRequest, runner

ICONS = {"passed": "✓", "failed": "✗", "error": "!", "skipped": "–"}


async def main() -> int:
    ap = argparse.ArgumentParser(description="Agent Studio Tester")
    ap.add_argument("--target", default=DEFAULT_TARGET)
    ap.add_argument("--token", default=os.environ.get("TESTER_TOKEN", ""))
    ap.add_argument("--callback", default=DEFAULT_CALLBACK)
    ap.add_argument("--groups", default=",".join(GROUPS))
    ap.add_argument("--serve", action="store_true", help="also run the webhook receiver")
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if not args.token:
        ap.error("--token (or TESTER_TOKEN) is required")
    store.init()
    server = serving = None
    if args.serve:
        import uvicorn

        from .main import app

        server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=args.port, log_level="warning"))
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
    groups = [g.strip() for g in args.groups.split(",") if g.strip()]
    run_id = await runner.start(RunRequest(args.target, args.token, args.callback, groups))
    await runner.wait(run_id)
    run = store.get_run(run_id)
    current = None
    for r in run["results"]:
        if r["group"] != current:
            current = r["group"]
            print(f"\n{GROUPS[current].title['en']}")
        print(f"  {ICONS.get(r['status'], '?')} {r['scenario']:<28} {r['duration']:>6.2f}s  {r['message']}")
        if args.verbose or r["status"] in ("failed", "error"):
            for line in r["log"][-12:]:
                print(f"      {line}")
    s = run["summary"]
    print(
        f"\n{s.get('passed', 0)} passed, {s.get('failed', 0)} failed, {s.get('error', 0)} errors, "
        f"{s.get('skipped', 0)} skipped"
    )
    if server:
        server.should_exit = True
        await serving
    return 0 if not s.get("failed") and not s.get("error") else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
