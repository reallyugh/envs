#!/usr/bin/env bash
# Install the pinned verification toolchain for the offline Kubernetes tasks (envs/tasks/k8s_offline).
#
#   K8S_TOOLS_DIR=/opt/k8s-tools envs/tasks/k8s_offline/_toolchain/install.sh
#
# Reads tools.lock.json next to this script. Each archive is downloaded, its SHA-256 is checked against the lock
# and the install stops on a mismatch. Result under $K8S_TOOLS_DIR (default ~/.cache/k8s-offline-tools):
#   bin/<tool>                       kubeconform, conftest, kustomize
#   schemas/<k8s version>-standalone-strict/*.json   the vendored JSON schemas (copied from this directory)
#   INSTALLED.json                   what was installed (versions, checksums)
# Needs network only here, at image/CI setup time. The verifier itself never touches the network.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${K8S_TOOLS_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/k8s-offline-tools}"
lock="$here/tools.lock.json"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)         platform=linux-amd64 ;;
  Linux-aarch64|Linux-arm64) platform=linux-arm64 ;;
  *) echo "unsupported platform $(uname -s)-$(uname -m); the lock pins linux-amd64 and linux-arm64 only" >&2; exit 1 ;;
esac

mkdir -p "$dest/bin"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

# name<TAB>version<TAB>binary<TAB>url<TAB>sha256 for this platform
python3 - "$lock" "$platform" > "$tmp/plan.tsv" <<'PY'
import json, sys
lock = json.load(open(sys.argv[1])); plat = sys.argv[2]
for name, t in lock["tools"].items():
    p = t["platforms"][plat]
    print("\t".join([name, t["version"], t["binary"], p["url"], p["sha256"]]))
PY

while IFS=$'\t' read -r name version binary url sha; do
  have="$dest/bin/$binary"
  if [[ -x "$have" && -f "$dest/.installed-$name-$version-$sha" ]]; then
    echo "[k8s-tools] $name $version already installed"; continue
  fi
  echo "[k8s-tools] fetching $name $version ($platform)"
  curl -sSfL --retry 3 -o "$tmp/$name.tgz" "$url"
  got="$(sha256sum "$tmp/$name.tgz" | cut -d' ' -f1)"
  if [[ "$got" != "$sha" ]]; then
    echo "[k8s-tools] CHECKSUM MISMATCH for $name: expected $sha, got $got" >&2; exit 1
  fi
  mkdir -p "$tmp/$name"; tar -xzf "$tmp/$name.tgz" -C "$tmp/$name"
  install -m 0755 "$(find "$tmp/$name" -type f -name "$binary" | head -n1)" "$have"
  rm -f "$dest"/.installed-"$name"-*; : > "$dest/.installed-$name-$version-$sha"
done < "$tmp/plan.tsv"

rm -rf "$dest/schemas"; cp -r "$here/schemas" "$dest/schemas"
cp "$lock" "$dest/INSTALLED.json"
"$dest/bin/kubeconform" -v; "$dest/bin/conftest" --version; "$dest/bin/kustomize" version
echo "[k8s-tools] installed to $dest"
