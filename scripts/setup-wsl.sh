#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ "${REPO_ROOT}" == /mnt/* ]]; then
  echo "Error: Do not run setup-wsl.sh from ${REPO_ROOT} (a Windows mount under /mnt/*)." >&2
  echo "Clone this repository inside your Linux home directory instead, for example:" >&2
  echo "  git clone <repo-url> ~/Sarvam-year-end-2026" >&2
  echo "  cd ~/Sarvam-year-end-2026 && ./scripts/setup-wsl.sh" >&2
  exit 1
fi

sandbox_val="$(printf '%s' "${WORLD_TASK_SANDBOX:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
if [[ "${sandbox_val}" == "off" ]]; then
  echo "Error: WORLD_TASK_SANDBOX=off is not allowed. The bubblewrap sandbox must stay enabled." >&2
  echo "Unset WORLD_TASK_SANDBOX and re-run this script." >&2
  exit 1
fi

if [[ ! -d "${REPO_ROOT}/workspace" || ! -d "${REPO_ROOT}/kalo" ]]; then
  echo "Error: Expected workspace/ and kalo/ under ${REPO_ROOT}." >&2
  exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
  echo "Error: apt-get not found. This script is intended for Ubuntu/Debian WSL environments." >&2
  exit 1
fi

echo "==> Installing system dependencies via apt-get"
sudo apt-get update
sudo apt-get install -y \
  postgresql \
  postgresql-contrib \
  bubblewrap \
  socat \
  build-essential \
  pkg-config \
  libssl-dev \
  python3 \
  python3-venv \
  curl \
  git \
  ca-certificates

echo "==> Verifying sandbox tools (bwrap and socat)"
for tool in bwrap socat; do
  tool_path="$(command -v "${tool}" || true)"
  if [[ -z "${tool_path}" || ! -x "${tool_path}" ]]; then
    echo "Error: Required tool '${tool}' is missing or not executable." >&2
    exit 1
  fi
  echo "  Found ${tool} at ${tool_path}"
done

if [[ -f "${HOME}/.cargo/env" ]]; then
  # shellcheck source=/dev/null
  source "${HOME}/.cargo/env"
fi

echo "==> Checking Rust toolchain"
if ! command -v cargo >/dev/null 2>&1 || ! command -v rustc >/dev/null 2>&1; then
  echo "  Rust not found. Installing stable toolchain via rustup..."
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable
  # shellcheck source=/dev/null
  source "${HOME}/.cargo/env"
else
  if command -v rustup >/dev/null 2>&1; then
    rustup toolchain install stable --no-self-update >/dev/null 2>&1 || true
  fi
  echo "  $(rustc --version)"
fi

echo "==> Checking Node.js (20+ required)"
need_node=0
if ! command -v node >/dev/null 2>&1; then
  need_node=1
else
  node_major="$(node -p 'Number(process.versions.node.split(".")[0])' 2>/dev/null || echo 0)"
  if [[ "${node_major}" -lt 20 ]]; then
    echo "  Found Node.js $(node -v), which is older than 20."
    need_node=1
  else
    echo "  Found Node.js $(node -v)"
  fi
fi

if [[ "${need_node}" -eq 1 ]]; then
  echo "  Installing Node.js 20 LTS via NodeSource..."
  curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
  sudo apt-get install -y nodejs
  echo "  Installed Node.js $(node -v)"
fi

echo "==> Checking GitHub CLI (gh)"
if command -v gh >/dev/null 2>&1; then
  echo "  Found $(gh --version | head -n 1)"
else
  echo "  Note: 'gh' CLI is not installed (optional for local dev)."
  echo "  To install it later: https://github.com/cli/cli/blob/trunk/docs/install_linux.md"
  echo "  On Ubuntu: sudo apt-get install -y gh"
fi

echo "==> Starting PostgreSQL and preparing the loka database"
sudo service postgresql start

PG_USER="$(id -un)"
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = '${PG_USER}'" | grep -qx 1; then
  sudo -u postgres psql -v ON_ERROR_STOP=1 -c "CREATE ROLE \"${PG_USER}\" WITH LOGIN SUPERUSER CREATEDB;"
  echo "  Created PostgreSQL role '${PG_USER}' (superuser, createdb)."
else
  echo "  PostgreSQL role '${PG_USER}' already exists."
fi

if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname = 'loka'" | grep -qx 1; then
  sudo -u postgres psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE loka OWNER \"${PG_USER}\";"
  echo "  Created database 'loka'."
else
  echo "  Database 'loka' already exists."
fi

DB_URL="postgres:///loka?host=/var/run/postgresql&user=$(id -un)"
if ! psql "$DB_URL" -tAc "SELECT 1" >/dev/null 2>&1; then
  echo "  Note: Could not connect to $DB_URL without credentials."
  echo "  Check your PostgreSQL pg_hba.conf / password setup if start.sh cannot connect."
fi

echo "==> Building Loka backend (loka-api and loka-agent)"
(
  cd "${REPO_ROOT}/workspace"
  cargo build -p loka-api -p loka-agent
)

echo "==> Installing Loka frontend dependencies"
(
  cd "${REPO_ROOT}/workspace/frontend"
  npm install
)

echo "==> Setting up Kalo Python virtual environment"
KALO_VENV="${REPO_ROOT}/kalo/.venv"
if [[ ! -x "${KALO_VENV}/bin/python" ]]; then
  python3 -m venv "${KALO_VENV}"
fi
"${KALO_VENV}/bin/python" -m pip install --upgrade pip
"${KALO_VENV}/bin/python" -m pip install -r "${REPO_ROOT}/kalo/requirements.txt"

KALO_ENV="${REPO_ROOT}/kalo/.env"
KALO_ENV_EXAMPLE="${REPO_ROOT}/kalo/.env.example"
if [[ ! -f "${KALO_ENV}" ]]; then
  if [[ -f "${KALO_ENV_EXAMPLE}" ]]; then
    cp "${KALO_ENV_EXAMPLE}" "${KALO_ENV}"
    chmod 600 "${KALO_ENV}"
    echo "==> Created kalo/.env from kalo/.env.example (chmod 600)"
  else
    echo "Warning: kalo/.env.example not found; skipping kalo/.env creation." >&2
  fi
else
  chmod 600 "${KALO_ENV}"
  echo "==> Existing kalo/.env kept (chmod 600)"
fi

echo ""
echo "Setup complete."
echo "Next steps:"
echo "  1. Open ${KALO_ENV} and add your SARVAM_API_KEY (never share or commit it)."
echo "  2. Run ./scripts/start.sh to start Postgres, Loka API, runner, UI, and Kalo."
