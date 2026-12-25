#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ "${REPO_ROOT}" == /mnt/* ]]; then
  echo "Error: Do not run start.sh from ${REPO_ROOT} (a Windows mount under /mnt/*)." >&2
  echo "Clone this repository inside your Linux home directory instead, for example ~/Sarvam-year-end-2026." >&2
  exit 1
fi

sandbox_val="$(printf '%s' "${WORLD_TASK_SANDBOX:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
if [[ "${sandbox_val}" == "off" ]]; then
  echo "Error: WORLD_TASK_SANDBOX=off is not allowed. The bubblewrap sandbox must stay enabled." >&2
  echo "Unset WORLD_TASK_SANDBOX and re-run this script." >&2
  exit 1
fi

for tool in bwrap socat psql node npm curl python3; do
  if ! command -v "${tool}" >/dev/null 2>&1; then
    echo "Error: Required command '${tool}' not found on PATH. Run ./scripts/setup-wsl.sh first." >&2
    exit 1
  fi
done

KALO_PYTHON="${REPO_ROOT}/kalo/.venv/bin/python"
if [[ ! -x "${KALO_PYTHON}" ]]; then
  echo "Error: ${KALO_PYTHON} not found or not executable. Run ./scripts/setup-wsl.sh first." >&2
  exit 1
fi

LOKA_API_BIN="${REPO_ROOT}/workspace/target/debug/loka-api"
LOKA_AGENT_BIN="${REPO_ROOT}/workspace/target/debug/loka-agent"
if [[ ! -x "${LOKA_API_BIN}" || ! -x "${LOKA_AGENT_BIN}" ]]; then
  echo "Error: Loka binaries not found in workspace/target/debug/. Run ./scripts/setup-wsl.sh first." >&2
  exit 1
fi

LOKA_DEV_DIR="${HOME}/.loka-dev"
APP_SESSION_FILE="${LOKA_DEV_DIR}/app-session.key"
RUNNER_CREDS_FILE="${LOKA_DEV_DIR}/runner-creds.env"
RUNNER_ROOT="${LOKA_DEV_DIR}/runner"
LOG_DIR="${LOKA_DEV_DIR}/logs"

mkdir -p "${LOKA_DEV_DIR}" "${RUNNER_ROOT}" "${LOG_DIR}"
chmod 700 "${LOKA_DEV_DIR}" "${RUNNER_ROOT}" "${LOG_DIR}"

if [[ -f "${APP_SESSION_FILE}" ]]; then
  chmod 600 "${APP_SESSION_FILE}"
fi

STARTED_PIDS=()
CLEANED_UP=0

cleanup() {
  if [[ "${CLEANED_UP}" -eq 1 ]]; then
    return
  fi
  CLEANED_UP=1
  if [[ "${#STARTED_PIDS[@]}" -gt 0 ]]; then
    echo ""
    echo "==> Stopping background services"
    for pid in "${STARTED_PIDS[@]}"; do
      if kill -0 "${pid}" 2>/dev/null; then
        command -v pkill >/dev/null 2>&1 && pkill -TERM -P "${pid}" 2>/dev/null || true
        kill -TERM "${pid}" 2>/dev/null || true
      fi
    done
    local deadline=$((SECONDS + 5))
    while [[ "${SECONDS}" -lt "${deadline}" ]]; do
      local any_alive=0
      for pid in "${STARTED_PIDS[@]}"; do
        if kill -0 "${pid}" 2>/dev/null; then
          any_alive=1
        fi
      done
      if [[ "${any_alive}" -eq 0 ]]; then
        break
      fi
      sleep 0.2
    done
    for pid in "${STARTED_PIDS[@]}"; do
      if kill -0 "${pid}" 2>/dev/null; then
        command -v pkill >/dev/null 2>&1 && pkill -KILL -P "${pid}" 2>/dev/null || true
        kill -KILL "${pid}" 2>/dev/null || true
      fi
    done
    wait 2>/dev/null || true
  fi
}

trap 'cleanup' EXIT
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM

echo "==> Checking PostgreSQL"
if ! pg_isready -q 2>/dev/null; then
  echo "  PostgreSQL is not running. Starting it..."
  sudo service postgresql start
  pg_isready -q
fi

API_LOG="${LOG_DIR}/loka-api.log"
RUNNER_LOG="${LOG_DIR}/loka-agent.log"
FRONTEND_LOG="${LOG_DIR}/loka-frontend.log"
KALO_LOG="${LOG_DIR}/kalo.log"

echo "==> Starting loka-api on http://127.0.0.1:8081"
DATABASE_URL="postgres:///loka?host=/var/run/postgresql&user=$(id -un)" \
AUTH_DISABLED=true \
API_BIND_HOST=127.0.0.1 \
PORT=8081 \
LOKA_APP_SESSION_FILE="${APP_SESSION_FILE}" \
  "${LOKA_API_BIN}" >"${API_LOG}" 2>&1 &
API_PID=$!
STARTED_PIDS+=("${API_PID}")

ready=0
for _ in $(seq 1 60); do
  if ! kill -0 "${API_PID}" 2>/dev/null; then
    echo "Error: loka-api exited unexpectedly. Recent log output:" >&2
    tail -n 30 "${API_LOG}" >&2 || true
    exit 1
  fi
  if curl -fsS "http://127.0.0.1:8081/ready" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done

if [[ "${ready}" -ne 1 ]]; then
  echo "Error: Timed out waiting for http://127.0.0.1:8081/ready. Recent log output:" >&2
  tail -n 30 "${API_LOG}" >&2 || true
  exit 1
fi

if [[ -f "${APP_SESSION_FILE}" ]]; then
  chmod 600 "${APP_SESSION_FILE}"
fi

echo "==> One-time Loka login link (valid for 120 seconds)"
LOKA_APP_SESSION_FILE="${APP_SESSION_FILE}" "${LOKA_API_BIN}" login-link || {
  echo "  Warning: Could not print login link." >&2
}

if [[ ! -f "${RUNNER_CREDS_FILE}" ]]; then
  echo "==> Registering Linux runner (wsl-dev)"
  python3 - "${APP_SESSION_FILE}" "${RUNNER_CREDS_FILE}" <<'PY'
import json
import os
import sys
import urllib.error
import urllib.request

session_file, creds_file = sys.argv[1], sys.argv[2]
with open(session_file, "r", encoding="utf-8") as fh:
    session_key = fh.read().strip()

if not session_key:
    print("Error: app-session.key is empty.", file=sys.stderr)
    sys.exit(1)

payload = json.dumps({"name": "wsl-dev", "platform": "linux"}).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:8081/api/world/runners",
    data=payload,
    method="POST",
    headers={
        "Content-Type": "application/json",
        "x-loka-app-session": session_key,
    },
)

try:
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    body = exc.read().decode("utf-8", errors="replace")
    print(f"Error: Runner registration failed with HTTP {exc.code}: {body}", file=sys.stderr)
    sys.exit(1)

runner_id = str((data.get("runner") or {}).get("id") or "").strip()
runner_token = str(data.get("token") or "").strip()
if not runner_id or not runner_token:
    print("Error: Runner registration response missing runner.id or token.", file=sys.stderr)
    sys.exit(1)

tmp_path = creds_file + ".tmp"
fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(f"WORLD_RUNNER_ID={runner_id}\n")
        out.write(f"WORLD_RUNNER_TOKEN={runner_token}\n")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, creds_file)
except Exception:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    raise
PY
  chmod 600 "${RUNNER_CREDS_FILE}"
  echo "  Saved runner credentials to ${RUNNER_CREDS_FILE} (chmod 600)."
fi

WORLD_RUNNER_ID="$(sed -n 's/^WORLD_RUNNER_ID=//p' "${RUNNER_CREDS_FILE}" | head -n 1)"
WORLD_RUNNER_TOKEN="$(sed -n 's/^WORLD_RUNNER_TOKEN=//p' "${RUNNER_CREDS_FILE}" | head -n 1)"
if [[ -z "${WORLD_RUNNER_ID}" || -z "${WORLD_RUNNER_TOKEN}" ]]; then
  echo "Error: ${RUNNER_CREDS_FILE} is missing WORLD_RUNNER_ID or WORLD_RUNNER_TOKEN." >&2
  exit 1
fi

echo "==> Starting loka-agent runner (sandbox enabled)"
WORLD_RUNNER_URL="http://127.0.0.1:8081" \
WORLD_RUNNER_ID="${WORLD_RUNNER_ID}" \
WORLD_RUNNER_TOKEN="${WORLD_RUNNER_TOKEN}" \
WORLD_RUNNER_ROOT="${RUNNER_ROOT}" \
  "${LOKA_AGENT_BIN}" runner >"${RUNNER_LOG}" 2>&1 &
RUNNER_PID=$!
STARTED_PIDS+=("${RUNNER_PID}")

unset WORLD_RUNNER_TOKEN

KALO_ENV="${REPO_ROOT}/kalo/.env"
KALO_ENV_EXAMPLE="${REPO_ROOT}/kalo/.env.example"
if [[ ! -f "${KALO_ENV}" && -f "${KALO_ENV_EXAMPLE}" ]]; then
  cp "${KALO_ENV_EXAMPLE}" "${KALO_ENV}"
  chmod 600 "${KALO_ENV}"
  echo "==> Created kalo/.env from kalo/.env.example (chmod 600)"
fi

if [[ -f "${KALO_ENV}" ]]; then
  chmod 600 "${KALO_ENV}"
  python3 - "${APP_SESSION_FILE}" "${KALO_ENV}" <<'PY'
import json
import os
import sys
import urllib.error
import urllib.request

session_file, env_file = sys.argv[1], sys.argv[2]

with open(env_file, "r", encoding="utf-8") as fh:
    lines = fh.read().splitlines()

token_idx = None
token_val = ""
for idx, line in enumerate(lines):
    stripped = line.strip()
    if stripped.startswith("LOKA_TOKEN="):
        token_idx = idx
        token_val = stripped.split("=", 1)[1].strip()
        break

if token_val:
    sys.exit(0)

with open(session_file, "r", encoding="utf-8") as fh:
    session_key = fh.read().strip()

if not session_key:
    print("Warning: app-session.key is empty; skipping LOKA_TOKEN mint.", file=sys.stderr)
    sys.exit(0)

payload = json.dumps({"name": "kalo", "scope": "write"}).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:8081/api/world/tokens",
    data=payload,
    method="POST",
    headers={
        "Content-Type": "application/json",
        "x-loka-app-session": session_key,
    },
)

try:
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    body = exc.read().decode("utf-8", errors="replace")
    print(f"Error: Failed to mint LOKA_TOKEN (HTTP {exc.code}): {body}", file=sys.stderr)
    sys.exit(1)

secret = str(data.get("secret") or "").strip()
if not secret:
    print("Error: Token creation response missing secret field.", file=sys.stderr)
    sys.exit(1)

if token_idx is not None:
    lines[token_idx] = f"LOKA_TOKEN={secret}"
else:
    lines.append(f"LOKA_TOKEN={secret}")

tmp_path = env_file + ".tmp"
fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
try:
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write("\n".join(lines) + "\n")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, env_file)
except Exception:
    try:
        os.unlink(tmp_path)
    except OSError:
        pass
    raise

print("==> Minted LOKA_TOKEN and saved it to kalo/.env (chmod 600).")
PY
fi

echo "==> Starting Loka frontend on http://localhost:3000"
(
  cd "${REPO_ROOT}/workspace/frontend"
  exec npm run dev
) >"${FRONTEND_LOG}" 2>&1 &
FRONTEND_PID=$!
STARTED_PIDS+=("${FRONTEND_PID}")

echo "==> Starting Kalo on http://127.0.0.1:8090"
(
  cd "${REPO_ROOT}/kalo"
  exec "${KALO_PYTHON}" -m uvicorn app:app --host 127.0.0.1 --port 8090
) >"${KALO_LOG}" 2>&1 &
KALO_PID=$!
STARTED_PIDS+=("${KALO_PID}")

echo ""
echo "All services started."
echo "  Kalo:     http://127.0.0.1:8090"
echo "  Loka UI:  http://localhost:3000"
echo "  Loka API: http://127.0.0.1:8081"
echo ""
echo "Logs: ${LOG_DIR}"
echo "Press Ctrl+C to stop all services."

wait -n "${API_PID}" "${RUNNER_PID}" "${FRONTEND_PID}" "${KALO_PID}" || true
echo ""
echo "A service exited. Check logs under ${LOG_DIR}."
