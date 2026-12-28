import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request


workspace = Path(__file__).resolve().parents[1]
runtime = workspace / "target" / "local-dev"
logs = runtime / "app"
services = [
    ("backend", workspace, [str(runtime / "build/debug/loka-api")], 8082),
    ("teaching", workspace / "sarvam_service", [str(workspace / "sarvam_service/.venv/bin/python"), "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8081"], 8081),
    ("frontend", workspace / "frontend", ["node", "node_modules/next/dist/bin/next", "dev", "--webpack", "--hostname", "127.0.0.1", "--port", "3000"], 3000),
]


def listening(port):
    with socket.socket() as connection:
        connection.settimeout(0.5)
        return connection.connect_ex(("127.0.0.1", port)) == 0


def shutdown(signum, frame):
    raise KeyboardInterrupt


def main():
    occupied = [port for _, _, _, port in services if listening(port)]
    if occupied:
        raise RuntimeError(f"App ports already in use: {occupied}. Stop the existing workspace services first.")
    for name, _, command, _ in services:
        executable = Path(command[0]) if "/" in command[0] else shutil.which(command[0])
        if not executable or not Path(executable).is_file():
            raise RuntimeError(f"Missing {name} executable: {command[0]}")
    if shutil.which("docker"):
        container = subprocess.run(["docker", "inspect", "--format", "{{.State.Running}}", "sarvam-loka-postgres"], capture_output=True, text=True)
        if container.returncode == 0 and container.stdout.strip() != "true":
            subprocess.run(["docker", "start", "sarvam-loka-postgres"], check=True, stdout=subprocess.DEVNULL)
    logs.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(API_URL="http://127.0.0.1:8081", LOKA_RUST_API_URL="http://127.0.0.1:8082", PORT="8082", API_BIND_HOST="127.0.0.1", NEXT_TELEMETRY_DISABLED="1", LOKA_APP_SESSION_FILE=str(runtime / "app-session.key"))
    font_cache = runtime / "fonts/responses.cjs"
    if font_cache.exists():
        env["NEXT_FONT_GOOGLE_MOCKED_RESPONSES"] = str(font_cache)
    processes = []
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        for name, cwd, command, port in services:
            with (logs / f"{name}.log").open("a") as output:
                process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            processes.append((name, process))
            deadline = time.monotonic() + 45
            while not listening(port):
                if process.poll() is not None:
                    raise RuntimeError(f"{name} stopped. See {logs / (name + '.log')}")
                if time.monotonic() > deadline:
                    raise RuntimeError(f"{name} did not listen on port {port}. See {logs / (name + '.log')}")
                time.sleep(0.2)
            print(f"{name}: PID {process.pid}, port {port}, source {cwd}", flush=True)
        (logs / "pids.json").write_text(json.dumps({"supervisor": os.getpid(), **{name: process.pid for name, process in processes}}, indent=2) + "\n")
        with urllib.request.urlopen("http://127.0.0.1:8081/health", timeout=10) as response:
            if response.status != 200:
                raise RuntimeError("Teaching service health check failed")
        print("Workspace ready at http://127.0.0.1:3000", flush=True)
        while all(process.poll() is None for _, process in processes):
            time.sleep(1)
        raise RuntimeError("A workspace service stopped; shutting down the remaining services.")
    except KeyboardInterrupt:
        pass
    finally:
        for _, process in reversed(processes):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        for _, process in reversed(processes):
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        (logs / "pids.json").unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
