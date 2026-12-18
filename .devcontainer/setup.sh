#!/usr/bin/env bash
# Prepares a Codespace: Python packages, LISFLOOD-FP compiled from its Zenodo source, and Wflow.jl.
set -euo pipefail
sudo apt-get update -qq
sudo apt-get install -y -qq libnuma-dev libnetcdf-dev cmake unzip > /dev/null
pip install -q -e ".[dev,open-data]"
if [ ! -x "$HOME/lisflood-bin/lisflood" ]; then
  tmp=$(mktemp -d)
  wget -q "https://zenodo.org/records/13121102/files/LISFLOOD-FP-v8.2.zip?download=1" -O "$tmp/lf.zip"
  echo "a0a607cf68078b56a9c50c7013cafa95  $tmp/lf.zip" | md5sum -c -
  unzip -q "$tmp/lf.zip" -d "$tmp/src"
  cmake -S "$tmp/src/LISFLOOD-FP" -B "$tmp/build" -DCMAKE_BUILD_TYPE=Release > /dev/null
  cmake --build "$tmp/build" -j"$(nproc)" --target lisflood > /dev/null
  mkdir -p "$HOME/lisflood-bin" && cp "$tmp/build/lisflood" "$HOME/lisflood-bin/"
  rm -rf "$tmp"
fi
if command -v julia > /dev/null; then
  julia -e 'using Pkg; Pkg.add(name="Wflow", version="1.0.4")' > /dev/null
fi
echo "Ready. Try: pytest  |  python -m fiman.forecast  |  python -m fiman.models.lisflood --bin ~/lisflood-bin/lisflood --out-dir /tmp/model --scenarios 80"
