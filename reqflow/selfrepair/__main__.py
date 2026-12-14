"""Operator CLI: python -m reqflow.selfrepair --policy <file> <command>."""
import argparse
import asyncio
import json

from .config import load_policy
from .models import RepairError
from .store import RepairStore
from .supervisor import Supervisor


async def run(args):
    policy = load_policy(args.policy)
    store = RepairStore(policy.state_dir)
    supervisor = Supervisor(policy)
    if args.command == "list":
        return store.list()
    if args.command == "show":
        return store.get(args.repair_id)
    if args.command == "init":
        return await supervisor.initialize()
    if args.command == "approve":
        return await supervisor.publish(args.repair_id, approved=True)
    if args.command == "reject":
        store.transition(args.repair_id, "pending_review", "rejected")
        return store.get(args.repair_id)
    if args.command == "rollback":
        return await supervisor.rollback()
    if args.command == "once":
        return await supervisor.tick()
    while True:
        try:
            result = await supervisor.tick()
            if result is not None:
                print(json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as exc:
            from .store import redact

            print(json.dumps({"error": redact(f"{type(exc).__name__}: {exc}")}, ensure_ascii=False), flush=True)
        await asyncio.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", required=True)
    parser.add_argument("command", choices=["init", "once", "supervise", "list", "show", "approve", "reject", "rollback"])
    parser.add_argument("repair_id", nargs="?")
    args = parser.parse_args()
    if args.command in ("show", "approve", "reject") and args.repair_id is None:
        parser.error("this command requires repair_id")
    try:
        result = asyncio.run(run(args))
    except (RepairError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
