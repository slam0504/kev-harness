#!/usr/bin/env bash
# Poll a local kev.serve HTTP endpoint until /v1/models responds 200 or timeout expires.
# Usage: scripts/health_check.sh [port] [timeout_seconds]
# Exit codes: 0 = healthy, 1 = timeout / unhealthy, 2 = usage error.

set -euo pipefail

if [ -d "/opt/homebrew/bin" ]; then
  export PATH="/opt/homebrew/bin:${PATH}"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/_lib.sh
source "${SCRIPT_DIR}/_lib.sh"

HOST="${KEVH_KEV_HOST:-127.0.0.1}"
PORT="8008"
TIMEOUT="60"

usage() {
  cat >&2 <<'EOF'
Usage: scripts/health_check.sh [--host <addr>] [port] [timeout_seconds]

Defaults:
  host     127.0.0.1 (or KEVH_KEV_HOST)
  port     8008
  timeout  60 seconds
EOF
}

POSITIONAL=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --host)
      [ "$#" -ge 2 ] || kevh_die 2 "Missing value for --host"
      HOST="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      usage
      kevh_die 2 "Unknown option: $1"
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done

if [ "${#POSITIONAL[@]}" -gt 2 ]; then
  usage
  kevh_die 2 "Too many positional arguments."
fi

if [ "${#POSITIONAL[@]}" -ge 1 ]; then
  PORT="${POSITIONAL[0]}"
fi
if [ "${#POSITIONAL[@]}" -ge 2 ]; then
  TIMEOUT="${POSITIONAL[1]}"
fi

case "${PORT}" in
  ''|*[!0-9]*)
    kevh_die 2 "Invalid port '${PORT}'; expected integer 1-65535."
    ;;
esac
if [ "${PORT}" -lt 1 ] || [ "${PORT}" -gt 65535 ]; then
  kevh_die 2 "Port out of range: ${PORT}"
fi

case "${TIMEOUT}" in
  ''|*[!0-9]*)
    kevh_die 2 "Invalid timeout '${TIMEOUT}'; expected positive integer seconds."
    ;;
esac
if [ "${TIMEOUT}" -lt 1 ]; then
  kevh_die 2 "Timeout must be >= 1 second."
fi

PY="$(_kevh_python)"
"${PY}" - "${HOST}" "${PORT}" "${TIMEOUT}" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request

host = sys.argv[1]
port = int(sys.argv[2])
timeout_s = int(sys.argv[3])
url = f"http://{host}:{port}/v1/models"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.monotonic() + timeout_s
last_err = "no response"

while True:
    try:
        req = urllib.request.Request(url, method="GET")
        with opener.open(req, timeout=2.0) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                models = payload.get("models")
                if isinstance(models, list) and len(models) > 0:
                    first = models[0]
                    run = first.get("run", "unknown")
                    backend = first.get("backend", "unknown")
                    device = first.get("device", "unknown")
                    print(
                        json.dumps(
                            {
                                "status": "ok",
                                "host": host,
                                "port": port,
                                "run": run,
                                "backend": backend,
                                "device": device,
                            }
                        )
                    )
                    sys.exit(0)
                last_err = "empty models list"
            else:
                last_err = f"HTTP {resp.status}"
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
        last_err = f"{type(exc).__name__}: {exc}"

    if time.monotonic() >= deadline:
        print(
            f"[ERROR] Health check timed out after {timeout_s}s on {host}:{port} ({last_err})",
            file=sys.stderr,
        )
        sys.exit(1)
    time.sleep(0.5)
PY
