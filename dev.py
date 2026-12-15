"""Start selected local HTTP services from the repository root."""
import argparse
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent
SERVICES = json.loads((ROOT / "frontend/src/services.json").read_text(encoding="utf8"))
PORTS = {s["name"]: s["port"] for s in SERVICES}
MODULES = {
    "backend": "backend.app.main",
    "orchestrator": "ai.orchestrator.main",
    "org2-agents": "ai.org2_agents.main",
    "org3-agents": "ai.org3_agents.main",
    "ai-reviewer": "ai.reviewer.main",
}


def command(name):
    if name == "frontend":
        return ["node", "node_modules/vite/bin/vite.js"], ROOT / name
    if name == "blockchain-gateway":
        return ["node", "dist/index.js"], ROOT / "blockchain/gateway"
    return [sys.executable, "-m", "uvicorn", MODULES[name] + ":app",
            "--port", str(PORTS[name])], ROOT


def check(processes):
    client = build_opener(ProxyHandler({}))
    pending = set(PORTS)
    deadline = time.monotonic() + 45
    while pending and time.monotonic() < deadline:
        if any(p.poll() is not None for p in processes):
            raise SystemExit("A service exited during startup")
        for name in pending.copy():
            try:
                with client.open("http://127.0.0.1:5173/local-health/" + name, timeout=2) as r:
                    data = json.load(r)
                if data["service"] == name and data["status"] == "ok":
                    pending.remove(name)
            except (OSError, ValueError, KeyError):
                pass
        time.sleep(0.5)
    if pending:
        raise SystemExit(f"Unavailable: {pending}")
    print("All six health checks passed through Vite")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("services", nargs="*", help="Default: all HTTP services and frontend")
    parser.add_argument("--check", action="store_true", help="Start all, verify and stop")
    args = parser.parse_args()
    names = args.services or [*PORTS, "frontend"]
    if set(names) - {*PORTS, "frontend"} or (args.check and args.services):
        parser.error("Choose from frontend, " + ", ".join(PORTS) + " or use --check alone")
    for name in names:
        port = 5173 if name == "frontend" else PORTS[name]
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(f"{name}: port {port} already in use")
    processes = []
    try:
        for name in names:
            cmd, cwd = command(name)
            processes.append(subprocess.Popen(cmd, cwd=cwd))
        if args.check:
            check(processes)
        else:
            while all(p.poll() is None for p in processes):
                time.sleep(0.5)
            raise SystemExit("A service exited. Check dependencies and port availability.")
    except KeyboardInterrupt:
        pass
    finally:
        for p in processes:
            if p.poll() is None:
                p.terminate()
        for p in processes:
            p.wait()


if __name__ == "__main__":
    main()
