"""Shared helpers for fault injection.

A fault has two actions and an answer key:
  inject()   breaks something on purpose
  cleanup()  repairs it
  answer_key the ground truth: what really went wrong

The agent must NEVER see the answer key. It only sees the telemetry the fault causes.
"""
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
TRUTH_DIR = Path(__file__).resolve().parent / "ground_truth"

dry_run = False  # set to True by run_fault.py when --dry-run is passed


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def wait(seconds, why):
    print("  ... %s (%ds)" % (why, seconds))
    if not dry_run:
        time.sleep(seconds)


def run(cmd, env_overrides=None):
    """Run a command from the project folder. In dry-run mode, only print it."""
    text = " ".join(cmd).replace("\n", "\\n")
    prefix = "".join("%s=%s " % (k, v) for k, v in (env_overrides or {}).items())
    shown = prefix + text
    print("  $ " + (shown if len(shown) <= 140 else shown[:137] + "..."))
    if dry_run:
        return
    env = dict(os.environ)
    env.update(env_overrides or {})
    result = subprocess.run(
        cmd,
        cwd=str(PROJECT_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            "command failed (exit %d): %s\n%s" % (result.returncode, text[:200], result.stderr.strip())
        )


def compose(*args, **env):
    """docker compose <args>, with optional environment variables for this one call."""
    run(["docker", "compose"] + list(args), env)


def recreate_service(service, **env):
    """Recreate one container so it picks up new environment values.

    With no env given, the defaults written in docker-compose.yml apply (the healthy setup).
    """
    compose("up", "-d", "--no-deps", "--force-recreate", service, **env)


class Fault:
    id = ""
    title = ""
    category = ""
    affected_service = ""
    root_cause = ""
    expected_fix = ""
    misleading_signals = []
    recommended_load = "steady"  # "steady", "burst" or "none"

    def inject(self):
        raise NotImplementedError

    def cleanup(self):
        raise NotImplementedError

    def answer_key(self):
        return {
            "fault_id": self.id,
            "title": self.title,
            "category": self.category,
            "affected_service": self.affected_service,
            "root_cause": self.root_cause,
            "expected_fix": self.expected_fix,
            "misleading_signals": list(self.misleading_signals),
        }


def write_ground_truth(run_id, record):
    TRUTH_DIR.mkdir(parents=True, exist_ok=True)
    path = TRUTH_DIR / (run_id + ".json")
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return path
