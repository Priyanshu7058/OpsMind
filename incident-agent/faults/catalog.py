"""The faults we can inject. Each one is a small class: inject, cleanup, answer key."""
from faultlib import Fault, compose, recreate_service, run

# Runs inside the payments container: a loop that keeps one CPU core busy.
# The marker comment lets the cleanup code find these processes later.
BURN_CODE = (
    "import time\n"
    "# FAULT_CPU_BURN\n"
    "end = time.time() + 900\n"
    "while time.time() < end:\n"
    "    pass\n"
)

# Runs inside the payments container: kill every process whose command line has the marker.
KILL_CODE = (
    "import os, signal\n"
    "me = os.getpid()\n"
    "for p in os.listdir('/proc'):\n"
    "    if not p.isdigit() or int(p) == me:\n"
    "        continue\n"
    "    try:\n"
    "        cmdline = open('/proc/' + p + '/cmdline').read()\n"
    "    except OSError:\n"
    "        continue\n"
    "    if 'FAULT_CPU_BURN' in cmdline:\n"
    "        os.kill(int(p), signal.SIGKILL)\n"
)


class PoolShrink(Fault):
    id = "pool_shrink"
    title = "Config change shrinks the payments database connection pool"
    category = "configuration"
    affected_service = "payments"
    recommended_load = "burst"
    root_cause = (
        "A configuration change reduced the payments service's database connection pool "
        "from 5 to 2 connections. Under load the pool runs out, requests wait for a "
        "connection, time out, and fail."
    )
    expected_fix = "Roll back the payments configuration (DB_POOL_SIZE back to 5) or raise the pool size."
    misleading_signals = [
        "Logs say 'connection pool exhausted', which looks like a traffic problem, but the traffic did not change",
        "orders returns 502 errors, which looks like payments being down rather than misconfigured",
    ]

    def inject(self):
        recreate_service("payments", DB_POOL_SIZE="2")

    def cleanup(self):
        recreate_service("payments")


class DbDown(Fault):
    id = "db_down"
    title = "Database container stops"
    category = "dependency outage"
    affected_service = "db"
    recommended_load = "steady"
    root_cause = "The PostgreSQL database container stopped, so payments cannot obtain database connections."
    expected_fix = "Restart the database and confirm payments reconnects on its own."
    misleading_signals = [
        "payments logs 'connection pool exhausted', but the pool is not overloaded: it simply cannot get connections",
        "orders returns 502 errors, which looks like a payments outage",
    ]

    def inject(self):
        compose("stop", "db")

    def cleanup(self):
        compose("start", "db")


class CpuSaturation(Fault):
    id = "cpu_saturation"
    title = "Runaway processes starve the payments service of CPU"
    category = "resource exhaustion"
    affected_service = "payments"
    recommended_load = "steady"
    root_cause = (
        "Runaway CPU-bound processes inside the payments container use up its whole CPU "
        "quota (0.5 core), so request handling is throttled and latency rises."
    )
    expected_fix = "Find and stop the runaway processes, then find out how they started."
    misleading_signals = [
        "Slowness is first visible in orders' latency, which points at payments as a slow dependency",
        "The database and its connection pool are healthy, so a database cause looks unlikely but latency is still high",
    ]

    def inject(self):
        for _ in range(4):
            compose("exec", "-T", "-d", "payments", "python", "-c", BURN_CODE)

    def cleanup(self):
        compose("exec", "-T", "payments", "python", "-c", KILL_CODE)


class BadTimeout(Fault):
    id = "bad_timeout"
    title = "Config change sets an unrealistically short payments timeout in orders"
    category = "configuration"
    affected_service = "orders"
    recommended_load = "steady"
    root_cause = (
        "A configuration change set the orders service's payments timeout to 0.05 seconds. "
        "payments normally answers in 50 to 200 ms, so nearly every call from orders gives "
        "up before payments replies."
    )
    expected_fix = "Roll back the orders configuration (PAYMENTS_TIMEOUT back to 2.0 seconds)."
    misleading_signals = [
        "orders logs 'payments timed out', which looks like a slow payments service",
        "payments itself is healthy and keeps completing payments after orders has already given up",
    ]

    def inject(self):
        recreate_service("orders", PAYMENTS_TIMEOUT="0.05")

    def cleanup(self):
        recreate_service("orders")


FAULTS = {f.id: f for f in (PoolShrink(), DbDown(), CpuSaturation(), BadTimeout())}
