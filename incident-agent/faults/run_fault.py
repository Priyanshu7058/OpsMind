"""Inject one fault, record the ground truth, and always clean up afterwards.

Examples (run from the project folder):
  python faults/run_fault.py list
  python faults/run_fault.py run db_down --dry-run
  python faults/run_fault.py run pool_shrink
  python faults/run_fault.py run cpu_saturation --warmup 60 --duration 180
  python faults/run_fault.py cleanup pool_shrink      # emergency repair
"""
import argparse
import sys
from datetime import datetime, timezone

import faultlib
from catalog import FAULTS

# profile -> (Locust user class, default users, default ramp-up per second)
LOAD_PROFILES = {
    "steady": ("SteadyUser", 10, 2),
    "burst": ("BurstUser", 50, 10),
}


def start_load(profile, users, rate, seconds):
    """Start a headless Locust run inside the loadgen container. It stops by itself."""
    user_class, default_users, default_rate = LOAD_PROFILES[profile]
    faultlib.run([
        "docker", "compose", "exec", "-T", "-d", "loadgen",
        "locust", "-f", "/mnt/locust/locustfile.py",
        "--headless", "--host", "http://orders:8000",
        "-u", str(users or default_users),
        "-r", str(rate or default_rate),
        "-t", "%ds" % seconds,
        "--only-summary", user_class,
    ])


def cmd_list(args):
    print("%-16s %-20s %-10s %s" % ("ID", "CATEGORY", "SERVICE", "TITLE"))
    for f in FAULTS.values():
        print("%-16s %-20s %-10s %s" % (f.id, f.category, f.affected_service, f.title))


def cmd_cleanup(args):
    fault = FAULTS[args.fault]
    print("Cleaning up: %s" % fault.id)
    fault.cleanup()


def cmd_run(args):
    fault = FAULTS[args.fault]
    profile = args.load or fault.recommended_load
    total = args.warmup + args.duration + args.cooldown + 5
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + fault.id

    print("Run %s" % run_id)
    print("Plan: %ds warm-up, %ds fault, %ds cool-down, load profile: %s" % (
        args.warmup, args.duration, args.cooldown, profile))

    if profile != "none":
        print("\n[1] Start background load")
        start_load(profile, args.users, args.rate, total)

    print("\n[2] Warm-up")
    faultlib.wait(args.warmup, "healthy baseline")

    injected_at = faultlib.utc_now()
    try:
        print("\n[3] INJECT FAULT: %s" % fault.title)
        fault.inject()
        faultlib.wait(args.duration, "fault is active")
    finally:
        # Runs even if injection failed or you press Ctrl+C
        print("\n[4] CLEAN UP")
        fault.cleanup()
    cleaned_up_at = faultlib.utc_now()

    print("\n[5] Cool-down")
    faultlib.wait(args.cooldown, "watching recovery")

    record = fault.answer_key()
    record.update({
        "run_id": run_id,
        "injected_at": injected_at,
        "cleaned_up_at": cleaned_up_at,
        "load_profile": profile,
        "duration_seconds": args.duration,
    })
    if faultlib.dry_run:
        print("\nDry run finished: nothing was changed and no ground truth was written.")
        return
    path = faultlib.write_ground_truth(run_id, record)
    print("\nDone. Fault window (UTC): %s to %s" % (injected_at, cleaned_up_at))
    print("Ground truth saved to: %s" % path)
    print("Do not show that file to the agent.")


def main():
    parser = argparse.ArgumentParser(description="Inject a fault into the incident-agent system.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="show available faults").set_defaults(func=cmd_list)

    p = sub.add_parser("cleanup", help="repair a fault (use if a run was interrupted badly)")
    p.add_argument("fault", choices=sorted(FAULTS))
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_cleanup)

    p = sub.add_parser("run", help="inject a fault, wait, then clean up")
    p.add_argument("fault", choices=sorted(FAULTS))
    p.add_argument("--warmup", type=int, default=30, help="seconds of healthy traffic first")
    p.add_argument("--duration", type=int, default=120, help="seconds the fault stays active")
    p.add_argument("--cooldown", type=int, default=30, help="seconds to watch recovery")
    p.add_argument("--load", choices=["steady", "burst", "none"], help="override the fault's default load")
    p.add_argument("--users", type=int, help="override number of Locust users")
    p.add_argument("--rate", type=int, help="override ramp-up (users started per second)")
    p.add_argument("--dry-run", action="store_true", help="print commands without running them")
    p.set_defaults(func=cmd_run)

    args = parser.parse_args()
    faultlib.dry_run = getattr(args, "dry_run", False)
    if faultlib.dry_run:
        print("*** DRY RUN: commands are printed, not executed ***\n")
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\nInterrupted. Cleanup has been run; check 'docker compose ps' if unsure.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
