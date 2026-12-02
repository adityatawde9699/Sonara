#!/usr/bin/env python3
"""Measure the memory, CPU and timing of a Sonara run.

Runs a command and samples its whole process tree until it exits:

* peak resident memory per role (the desktop app, its WebKit processes,
  the Python synthesis worker, the Piper worker, the LLM worker, a
  llama-server) and for the tree as a whole;
* CPU time per role and wall time;
* with ``--manifest``, when each passage of a synthesis run became ready,
  and from that the time to first audio, the real-time factor, and the
  buffering pauses an uninterrupted listener would hear.

Linux reads /proc (resident set and its high-water mark); other systems
fall back to ``ps``, which reports the resident set only, sampled.

Usage:
    measure_resources.py [--label NAME] [--json OUT] [--manifest PATH] -- COMMAND...

Examples are in docs/BENCHMARKS.md. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# (role, test on the command line), first match wins.
ROLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("llama-server", ("llama-server",)),
    ("llm worker", ("llm_client.py",)),
    ("piper worker", ("piper_worker.py",)),
    ("synthesis worker", ("sonara.py", "runtime_entry")),
    ("webkit", ("WebKitWebProcess", "WebKitNetworkProcess", "WebKitGPUProcess", "WebKitWebDriver")),
    ("desktop app", ("sonara-desktop", "Sonara.app", "sonara.exe")),
)


def role_of(command: str) -> str:
    for role, needles in ROLES:
        if any(needle in command for needle in needles):
            return role
    return "other"


@dataclass
class Proc:
    pid: int
    ppid: int
    command: str
    rss_kib: int
    hwm_kib: int
    cpu_seconds: float


def _proc_table() -> dict[int, Proc]:
    if Path("/proc/self/status").exists():
        return _linux_table()
    return _ps_table()


def _linux_table() -> dict[int, Proc]:
    ticks = os.sysconf("SC_CLK_TCK")
    table: dict[int, Proc] = {}
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            status = Path(f"/proc/{pid}/status").read_text()
            command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            continue
        if "VmRSS" not in status:
            # A zombie or kernel thread: no memory, and its CPU time is
            # already counted under the role it had while it ran.
            continue
        # The command name in stat may hold spaces; fields follow the last ")".
        fields = stat[stat.rfind(")") + 2:].split()
        values = {line.split(":", 1)[0]: line.split(":", 1)[1].split()[0] for line in status.splitlines() if ":" in line and line.split(":", 1)[1].split()}
        table[pid] = Proc(
            pid=pid,
            ppid=int(fields[1]),
            command=command or values.get("Name", ""),
            rss_kib=int(values.get("VmRSS", 0)),
            hwm_kib=int(values.get("VmHWM", 0)),
            cpu_seconds=(int(fields[11]) + int(fields[12])) / ticks,
        )
    return table


def _ps_table() -> dict[int, Proc]:
    output = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,rss=,time=,command="], capture_output=True, text=True, check=True,
    ).stdout
    table: dict[int, Proc] = {}
    for line in output.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        pid, ppid, rss, cpu, command = parts
        seconds = 0.0
        for piece in cpu.replace("-", ":").split(":"):
            seconds = seconds * 60 + float(piece)
        table[int(pid)] = Proc(int(pid), int(ppid), command, int(rss), int(rss), seconds)
    return table


def _tree(table: dict[int, Proc], root: int) -> list[Proc]:
    children: dict[int, list[int]] = {}
    for proc in table.values():
        children.setdefault(proc.ppid, []).append(proc.pid)
    found, stack = [], [root]
    while stack:
        pid = stack.pop()
        if pid in table:
            found.append(table[pid])
        stack.extend(children.get(pid, ()))
    return found


@dataclass
class RoleStats:
    peak_rss_kib: int = 0  # all of the role's processes together, at one sample
    peak_process_kib: int = 0  # the largest single process (its high-water mark)
    cpu_seconds: dict[int, float] = field(default_factory=dict)  # last seen, per pid
    processes: set[int] = field(default_factory=set)


def _manifest_ready(path: Path) -> tuple[int, int | None, list[float]]:
    """(passages ready, passages planned, their durations) from a manifest.

    While the run lasts, passages are in the progress log beside it (a
    header line, then one line per passage); the manifest is written at the end.
    """
    progress = path.with_name("audio_chunks.progress.jsonl")
    try:
        text = progress.read_text(encoding="utf-8")
        # Only whole lines: the last one may be half written.
        entries = [json.loads(line) for line in text[: text.rfind("\n") + 1].splitlines() if line.strip()]
        if entries:
            data = dict(entries[0], chunks=entries[1:])
        else:
            data = {}
    except FileNotFoundError:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0, None, []
    except (OSError, ValueError):
        return 0, None, []
    chunks = data.get("chunks") or []
    planned = data.get("total_units")
    return len(chunks), planned if isinstance(planned, int) else None, [float(c.get("duration_seconds", 0)) for c in chunks]


def listening(ready_at: list[float], durations: list[float], pauses_ms: list[float] | None = None) -> dict:
    """An uninterrupted listen that starts with the first passage.

    Each passage plays when the previous one (and its pause) ends, or when
    it becomes ready, whichever is later; waiting for one is a buffering
    pause.
    """
    if not ready_at:
        return {}
    clock = ready_at[0]
    stalls: list[float] = []
    for index, (ready, duration) in enumerate(zip(ready_at, durations)):
        if ready > clock + 0.001:
            stalls.append(ready - clock)
            clock = ready
        clock += duration + ((pauses_ms[index] if pauses_ms else 0) / 1000)
    return {
        "buffering_pauses": len(stalls),
        "buffering_seconds": round(sum(stalls), 2),
        "longest_pause_seconds": round(max(stalls, default=0.0), 2),
    }


def measure(command: list[str], *, interval: float, manifest: Path | None) -> dict:
    started = time.monotonic()
    child = subprocess.Popen(command)
    roles: dict[str, RoleStats] = {}
    tree_peak = 0
    ready_at: list[float] = []
    planned = None
    durations: list[float] = []
    try:
        while True:
            # Sample before polling: poll() reaps a child that has exited,
            # and its process would then be gone from the table.
            table = _proc_table()
            exited = child.poll() is not None
            procs = _tree(table, child.pid)
            totals: dict[str, int] = {}
            for proc in procs:
                stats = roles.setdefault(role_of(proc.command), RoleStats())
                stats.processes.add(proc.pid)
                stats.cpu_seconds[proc.pid] = proc.cpu_seconds
                stats.peak_process_kib = max(stats.peak_process_kib, proc.hwm_kib, proc.rss_kib)
                totals[role_of(proc.command)] = totals.get(role_of(proc.command), 0) + proc.rss_kib
            for role, total in totals.items():
                roles[role].peak_rss_kib = max(roles[role].peak_rss_kib, total)
            tree_peak = max(tree_peak, sum(totals.values()))
            if manifest is not None:
                count, total_units, durations_now = _manifest_ready(manifest)
                if count > len(ready_at):
                    now = time.monotonic() - started
                    ready_at.extend([now] * (count - len(ready_at)))
                    durations = durations_now
                planned = total_units or planned
            if exited:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        child.terminate()
    wall = time.monotonic() - started
    result: dict = {
        "command": command,
        "exit_code": child.wait(),
        "wall_seconds": round(wall, 2),
        "peak_tree_rss_mib": round(tree_peak / 1024, 1),
        "roles": {
            role: {
                "peak_rss_mib": round(stats.peak_rss_kib / 1024, 1),
                "peak_process_mib": round(stats.peak_process_kib / 1024, 1),
                "cpu_seconds": round(sum(stats.cpu_seconds.values()), 1),
                "processes": len(stats.processes),
            }
            for role, stats in sorted(roles.items(), key=lambda item: -item[1].peak_rss_kib)
        },
    }
    if manifest is not None and ready_at:
        audio = sum(durations)
        synthesis = ready_at[-1] - ready_at[0] if len(ready_at) > 1 else 0.0
        result["synthesis"] = {
            "passages": len(ready_at),
            "planned": planned,
            "audio_seconds": round(audio, 1),
            "first_audio_seconds": round(ready_at[0], 2),
            "all_ready_seconds": round(ready_at[-1], 2),
            # Audio made per second of synthesis; above 1 is faster than listening.
            "speed_vs_realtime": round(audio / ready_at[-1], 2) if ready_at[-1] else None,
            "seconds_per_audio_second": round(synthesis / audio, 3) if audio and synthesis else None,
            **listening(ready_at, durations),
        }
    return result


def system_info() -> dict:
    info = {"platform": platform.platform(), "machine": platform.machine(), "cpus": os.cpu_count()}
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                info["cpu"] = line.split(":", 1)[1].strip()
                break
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                info["memory_gib"] = round(int(line.split()[1]) / 1024 / 1024, 1)
        # A cgroup limit, as under systemd-run -p MemoryMax=...
        limit = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::", 1)[-1].lstrip("/") / "memory.max"
        if limit.is_file() and limit.read_text().strip() != "max":
            info["memory_limit_gib"] = round(int(limit.read_text()) / 1024 ** 3, 2)
    except (OSError, ValueError, IndexError):
        pass
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--label", default="")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between memory samples")
    parser.add_argument("--manifest", type=Path, help="audio_chunks.json of the run, to time synthesis")
    parser.add_argument("--json", type=Path, help="also write the result here")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the command to measure after --")
    # Passages become ready faster than memory changes; sample them often.
    interval = min(args.interval, 0.25) if args.manifest else args.interval
    result = {"label": args.label, "system": system_info(), **measure(command, interval=interval, manifest=args.manifest)}
    text = json.dumps(result, indent=2)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
