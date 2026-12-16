#!/usr/bin/env bash
# Idempotent gVisor (runsc) installer & Docker runtime registration for Miyori MCP isolation (U-2).
# Preserves existing /etc/docker/daemon.json entries (such as nvidia-container-runtime)
# and reloads dockerd via SIGHUP (zero downtime for running containers).
set -euo pipefail

ARCH="$(uname -m)"
if [[ "$ARCH" != "x86_64" && "$ARCH" != "aarch64" ]]; then
  echo "Unsupported architecture: $ARCH" >&2
  exit 1
fi

if ! command -v runsc >/dev/null 2>&1; then
  URL="https://storage.googleapis.com/gvisor/releases/release/latest/${ARCH}"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  curl -fsSL "${URL}/runsc" -o "${TMP}/runsc"
  curl -fsSL "${URL}/runsc.sha512" -o "${TMP}/runsc.sha512"
  curl -fsSL "${URL}/containerd-shim-runsc-v1" -o "${TMP}/containerd-shim-runsc-v1"
  curl -fsSL "${URL}/containerd-shim-runsc-v1.sha512" -o "${TMP}/containerd-shim-runsc-v1.sha512"
  (cd "$TMP" && sha512sum -c runsc.sha512 && sha512sum -c containerd-shim-runsc-v1.sha512)
  chmod a+rx "${TMP}/runsc" "${TMP}/containerd-shim-runsc-v1"
  sudo mv "${TMP}/runsc" "${TMP}/containerd-shim-runsc-v1" /usr/local/bin/
fi

sudo python3 - <<'PY'
import json
from pathlib import Path

p = Path("/etc/docker/daemon.json")
cfg = json.loads(p.read_text(encoding="utf-8")) if p.is_file() and p.read_text(encoding="utf-8").strip() else {}
runtimes = cfg.setdefault("runtimes", {})
runtimes["runsc"] = {"path": "/usr/local/bin/runsc"}
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
PY

sudo systemctl reload docker
runsc --version
docker info --format '{{json .Runtimes}}'
