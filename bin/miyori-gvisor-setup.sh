#!/usr/bin/env bash
# Idempotent gVisor (runsc) + ToolHive (thv) installer & Docker runtime setup for Miyori MCP isolation (U-2).
# Pulls SHA-256 verified releases from GitHub Releases, preserves existing /etc/docker/daemon.json
# entries (such as nvidia-container-runtime), and reloads dockerd via SIGHUP (zero container downtime).
set -euo pipefail

ARCH="$(uname -m)"
if [[ "$ARCH" == "x86_64" ]]; then
  GV_ARCH="x86_64"
  THV_ARCH="amd64"
elif [[ "$ARCH" == "aarch64" ]]; then
  GV_ARCH="aarch64"
  THV_ARCH="arm64"
else
  echo "Unsupported architecture: $ARCH" >&2
  exit 1
fi

GVISOR_TAG="${GVISOR_TAG:-release-20261207.4}"
THV_VER="${THV_VER:-0.80.0}"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if ! command -v runsc >/dev/null 2>&1 || [[ ! -d /usr/local/bin/gvisor-bin ]]; then
  GV_BASE="https://github.com/gvisor/gvisor/releases/download/${GVISOR_TAG}"
  TAR="gvisor-${GV_ARCH}.tar.bz2"
  curl -fsSL "${GV_BASE}/${TAR}" -o "${TMP}/${TAR}"
  curl -fsSL "${GV_BASE}/SHA256SUMS" -o "${TMP}/SHA256SUMS"
  (cd "$TMP" && grep "  ${TAR}\$" SHA256SUMS | sha256sum -c -)
  mkdir -p "${TMP}/gv"
  tar -xjf "${TMP}/${TAR}" -C "${TMP}/gv"
  RUNSC_BIN="$(find "${TMP}/gv" -type f -name runsc | head -n 1)"
  SHIM_BIN="$(find "${TMP}/gv" -type f -name containerd-shim-runsc-v1 | head -n 1)"
  GV_SIDECAR_DIR="$(find "${TMP}/gv" -type d -name gvisor-bin | head -n 1 || true)"
  chmod a+rx "$RUNSC_BIN" "$SHIM_BIN"
  sudo cp -f "$RUNSC_BIN" "$SHIM_BIN" /usr/local/bin/
  if [[ -n "$GV_SIDECAR_DIR" && -d "$GV_SIDECAR_DIR" ]]; then
    chmod -R a+rx "$GV_SIDECAR_DIR"
    sudo rm -rf /usr/local/bin/gvisor-bin
    sudo cp -r "$GV_SIDECAR_DIR" /usr/local/bin/gvisor-bin
  fi
fi

if ! command -v thv >/dev/null 2>&1; then
  THV_BASE="https://github.com/stacklok/toolhive/releases/download/v${THV_VER}"
  THV_TAR="toolhive_${THV_VER}_linux_${THV_ARCH}.tar.gz"
  curl -fsSL "${THV_BASE}/${THV_TAR}" -o "${TMP}/${THV_TAR}"
  curl -fsSL "${THV_BASE}/toolhive_${THV_VER}_checksums.txt" -o "${TMP}/thv_sums.txt"
  (cd "$TMP" && grep "  ${THV_TAR}\$" thv_sums.txt | sha256sum -c -)
  mkdir -p "${TMP}/thv"
  tar -xzf "${TMP}/${THV_TAR}" -C "${TMP}/thv"
  THV_BIN="$(find "${TMP}/thv" -type f -name thv | head -n 1)"
  chmod a+rx "$THV_BIN"
  sudo mv "$THV_BIN" /usr/local/bin/
fi

sudo python3 - <<'PY'
import json
from pathlib import Path

p = Path("/etc/docker/daemon.json")
cfg = json.loads(p.read_text(encoding="utf-8")) if p.is_file() and p.read_text(encoding="utf-8").strip() else {}
runtimes = cfg.setdefault("runtimes", {})
runtimes["runsc"] = {"path": "/usr/local/bin/runsc"}
runtimes["runsc-host"] = {"path": "/usr/local/bin/runsc", "runtimeArgs": ["--network=host"]}
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
PY

sudo systemctl reload docker
runsc --version
thv version
docker info --format '{{json .Runtimes}}'
