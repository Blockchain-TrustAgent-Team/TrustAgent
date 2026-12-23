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

sys.path.insert(
    0,
    str(ROOT / "blockchain/network/scripts"),
)

from backend_gateway_env import (
    GatewayEnvironmentError,
    build_service_environment,
)

SERVICES = json.loads(
    (ROOT / "frontend/src/services.json").read_text(
        encoding="utf8"
    )
)

PORTS = {
    service["name"]: service["port"]
    for service in SERVICES
}

MODULES = {
    "backend": "backend.app.main",
    "orchestrator": "ai.orchestrator.main",
    "org2-agents": "ai.org2_agents.main",
    "org3-agents": "ai.org3_agents.main",
    "ai-reviewer": "ai.reviewer.main",
}

GATEWAY_NAME = "blockchain-gateway"


def command(name):

    if name == "frontend":

        return [
            "node",
            "node_modules/vite/bin/vite.js",
        ], ROOT / name

    if name == GATEWAY_NAME:

        return [
            "node",
            "dist/index.js",
        ], ROOT / "blockchain/gateway"

    return [
        sys.executable,
        "-m",
        "uvicorn",
        MODULES[name] + ":app",
        "--port",
        str(PORTS[name]),
    ], ROOT


def health_ok(client, url, name):

    try:

        with client.open(url, timeout=2) as response:

            if response.status != 200:

                return False

            data = json.load(response)

        return (
            isinstance(data, dict)
            and data.get("service") == name
            and data.get("status") == "ok"
        )

    except (OSError, ValueError, KeyError):

        return False


def external_gateway_url():

    return (
        f"http://127.0.0.1:"
        f"{PORTS[GATEWAY_NAME]}/health"
    )


def require_external_gateway():

    client = build_opener(ProxyHandler({}))

    if not health_ok(
        client,
        external_gateway_url(),
        GATEWAY_NAME,
    ):

        raise SystemExit(
            "External Gateway is unavailable or returned "
            "an unexpected health response. "
            "Start the Docker Gateway before using "
            "--external-gateway."
        )

    print(
        "External Gateway detected at "
        f"{external_gateway_url()}"
    )

    print(
        "External Gateway will not be started "
        "or stopped by dev.py."
    )


def require_free_port(name):

    port = (
        5173
        if name == "frontend"
        else PORTS[name]
    )

    with socket.socket() as probe:

        probe.settimeout(0.2)

        occupied = (
            probe.connect_ex(
                ("127.0.0.1", port)
            ) == 0
        )

    if occupied:

        if name == GATEWAY_NAME:

            raise SystemExit(
                f"{name}: port {port} already in use. "
                "If the Docker Gateway is running, "
                "use --external-gateway."
            )

        raise SystemExit(
            f"{name}: port {port} already in use"
        )


def check(processes):

    client = build_opener(ProxyHandler({}))

    pending = set(PORTS)

    deadline = time.monotonic() + 45

    while pending and time.monotonic() < deadline:

        if any(
            process.poll() is not None
            for process in processes
        ):

            raise SystemExit(
                "A service exited during startup"
            )

        for name in pending.copy():

            url = (
                "http://127.0.0.1:5173/local-health/"
                + name
            )

            if health_ok(client, url, name):

                pending.remove(name)

        time.sleep(0.5)

    if pending:

        raise SystemExit(
            f"Unavailable: {pending}"
        )

    print(
        "All six health checks passed through Vite"
    )


def stop_processes(processes):

    # 仅管理本脚本创建的子进程。
    # 不停止外部 Gateway 或其他 Docker 容器。

    for process in reversed(processes):

        if process.poll() is None:

            process.terminate()

    for process in reversed(processes):

        try:

            process.wait(timeout=10)

        except subprocess.TimeoutExpired:

            process.kill()

            process.wait()


def wait_for_workflow(processes):
    client = build_opener(ProxyHandler({}))
    pending = set(PORTS)
    deadline = time.monotonic() + 45
    while pending and time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise SystemExit("A service exited before workflow startup")
        for name in pending.copy():
            if health_ok(client, f"http://127.0.0.1:{PORTS[name]}/health", name):
                pending.remove(name)
        if pending:
            time.sleep(0.5)
    if pending:
        raise SystemExit(f"Workflow dependencies unavailable: {pending}")


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "services",
        nargs="*",
        help="Default: all HTTP services and frontend",
    )

    parser.add_argument(
        "--check",
        action="store_true",
        help="Start all, verify and stop",
    )

    parser.add_argument(
        "--external-gateway",
        action="store_true",
        help=(
            "Reuse an existing Gateway on the configured "
            "local port without managing its process"
        ),
    )

    parser.add_argument(
        "--workflow", action="store_true",
        help="Run the normal order workflow with backend (requires migrated database)",
    )
    args = parser.parse_args()

    names = args.services or [
        *PORTS,
        "frontend",
    ]
    if args.workflow and (args.check or "backend" not in names):
        parser.error("--workflow requires backend and cannot be combined with --check")

    if (
        set(names) - {*PORTS, "frontend"}
        or (args.check and args.services)
    ):

        parser.error(
            "Choose from frontend, "
            + ", ".join(PORTS)
            + " or use --check without service names"
        )

    if len(names) != len(set(names)):

        parser.error(
            "Duplicate service names are not allowed"
        )

    if args.external_gateway:

        require_external_gateway()

        names = [
            name
            for name in names
            if name != GATEWAY_NAME
        ]

    for name in names:

        require_free_port(name)

    if not names:

        print(
            "No local processes to start. "
            "External Gateway remains running."
        )

        return

    # Validate service environments before starting any child.

    try:

        service_environments = {
            name: build_service_environment(
                name,
                require_backend_gateway=args.external_gateway,
            )
            for name in names
        }

    except GatewayEnvironmentError as error:

        raise SystemExit(str(error)) from None

    processes = []

    try:

        for name in names:

            cmd, cwd = command(name)

            print(
                f"Starting local service: {name}",
                flush=True,
            )

            processes.append(
                subprocess.Popen(
                    cmd,
                    cwd=cwd,
                    env=service_environments[name],
                )
            )

        if args.workflow:
            wait_for_workflow(processes)
            print("Starting normal order workflow", flush=True)
            processes.append(subprocess.Popen(
                [sys.executable, "-m", "backend.app.workflow"],
                cwd=ROOT, env=service_environments["backend"],
            ))

        if args.check:

            check(processes)

        else:

            while all(
                process.poll() is None
                for process in processes
            ):

                time.sleep(0.5)

            raise SystemExit(
                "A service exited. "
                "Check dependencies and port availability."
            )

    except KeyboardInterrupt:

        pass

    finally:

        stop_processes(processes)

        if args.external_gateway:

            print(
                "Local processes stopped. "
                "External Gateway was not stopped."
            )


if __name__ == "__main__":

    main()
