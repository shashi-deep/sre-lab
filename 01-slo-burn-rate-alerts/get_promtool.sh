#!/usr/bin/env bash
# Download promtool for Linux x86-64, pinned by version and checksum.
set -euo pipefail
version=3.17.0
sha256=9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427
name="prometheus-${version}.linux-amd64"

curl -fsSLO --retry 3 "https://github.com/prometheus/prometheus/releases/download/v${version}/${name}.tar.gz"
echo "${sha256}  ${name}.tar.gz" | sha256sum --check
tar -xzf "${name}.tar.gz" --strip-components=1 "${name}/promtool"
rm "${name}.tar.gz"
./promtool --version
