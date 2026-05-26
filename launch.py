#!/usr/bin/env python3
"""CC-Switch Codex Adapter Launcher — reads config.json to manage adapter processes."""

import json
import os
import re
import subprocess
import sys
import time

CONFIG_FILE = "config.json"


def load_config(script_dir):
    path = os.path.join(script_dir, CONFIG_FILE)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve_adapters(adapters, args):
    alias_map = {}
    for a in adapters:
        alias_map[a["name"]] = a["name"]
        for al in a.get("aliases", []):
            alias_map[al] = a["name"]

    by_name = {a["name"]: a for a in adapters}

    if not args or any(a.lower() == "all" for a in args):
        return adapters, []

    resolved, unknown, seen = [], [], set()
    for arg in args:
        name = alias_map.get(arg)
        if name and name not in seen:
            resolved.append(by_name[name])
            seen.add(name)
        elif not name:
            unknown.append(arg)
    return resolved, unknown


def cmd_start(script_dir, args):
    config = load_config(script_dir)
    adapters, unknown = resolve_adapters(config["adapters"], args)

    log_dir = os.path.join(script_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    adapter_py = os.path.join(script_dir, "adapter.py")

    is_win = sys.platform == "win32"
    python_bin = "pythonw" if is_win else "python3"

    print("Starting CC-Switch Codex Adapters...")
    print()

    for a in adapters:
        port = a["port"]
        log_file = os.path.join(log_dir, f"adapter_{port}.log")
        print(f"  {a['name']}  : port {port}  model: {a['model']}")

        cmd = [python_bin, adapter_py,
               "--port", str(port),
               "--upstream", a["upstream"],
               "--model", a["model"],
               "--log-file", log_file]
        for src, dst in a.get("model_map", {}).items():
            cmd.extend(["--model-map", f"{src}={dst}"])

        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if is_win:
            kwargs["creationflags"] = 0x00000008 | 0x00000200
        else:
            kwargs["start_new_session"] = True

        subprocess.Popen(cmd, **kwargs)

    time.sleep(2)
    print()
    print("All selected adapters started in background.")
    print(f"  Logs: {log_dir}/")
    for a in adapters:
        print(f"  Health: http://127.0.0.1:{a['port']}/health")

    if unknown:
        print()
        avail = []
        for a in config["adapters"]:
            als = ", ".join(a.get("aliases", []))
            avail.append(f"{a['name']} ({als})" if als else a["name"])
        print(f"  Warning: unknown adapters: {', '.join(unknown)}")
        print(f"  Available: {', '.join(avail)}, all")


def cmd_stop(script_dir):
    config = load_config(script_dir)
    ports = [a["port"] for a in config["adapters"]]
    is_win = sys.platform == "win32"

    print("Stopping CC-Switch Codex Adapters...")

    for port in ports:
        for pid in _find_pids(port, is_win):
            _kill_pid(pid, is_win)
            print(f"  Killed port {port} (PID {pid})")

    print("Done.")


def _find_pids(port, is_win):
    if is_win:
        try:
            r = subprocess.run(
                ["netstat", "-aon"], capture_output=True, text=True, timeout=5
            )
        except Exception:
            return []
        pids = set()
        for line in r.stdout.splitlines():
            if f":{port} " in line and "LISTENING" in line:
                parts = line.split()
                if parts:
                    pids.add(parts[-1])
        return sorted(pids)
    else:
        try:
            r = subprocess.run(
                ["lsof", "-ti", f":{port}"],
                capture_output=True, text=True, timeout=5
            )
            pids = [p for p in r.stdout.strip().split() if p]
            if pids:
                return pids
        except FileNotFoundError:
            pass
        try:
            r = subprocess.run(
                ["ss", "-tlnp", f"sport = :{port}"],
                capture_output=True, text=True, timeout=5
            )
            return sorted(set(re.findall(r"pid=(\d+)", r.stdout)))
        except Exception:
            return []


def _kill_pid(pid, is_win):
    try:
        if is_win:
            subprocess.run(
                ["taskkill", "/PID", pid, "/F"], capture_output=True, timeout=5
            )
        else:
            subprocess.run(["kill", "-9", pid], capture_output=True, timeout=5)
    except Exception:
        pass


def cmd_list(script_dir):
    config = load_config(script_dir)
    for a in config["adapters"]:
        aliases = ", ".join(a.get("aliases", []))
        alias_str = f" ({aliases})" if aliases else ""
        print(f"  {a['name']}{alias_str}  : port {a['port']}  model: {a['model']}")


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))

    if not os.path.exists(os.path.join(script_dir, CONFIG_FILE)):
        print(f"Error: config file not found: {script_dir}/{CONFIG_FILE}")
        sys.exit(1)

    if len(sys.argv) < 2:
        cmd_start(script_dir, [])
        return

    command = sys.argv[1].lower()
    args = sys.argv[2:]

    if command == "stop":
        cmd_stop(script_dir)
    elif command == "list":
        cmd_list(script_dir)
    elif command == "start":
        cmd_start(script_dir, args)
    else:
        cmd_start(script_dir, [command] + args)


if __name__ == "__main__":
    main()
