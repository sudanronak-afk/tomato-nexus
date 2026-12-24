#!/usr/bin/env bash
# Downloads the public all-MiniLM-L6-v2 ONNX model and verifies its checksum.
set -euo pipefail
dest="${1:-backend/models/all-MiniLM-L6-v2}"
[ -f "$dest/model.onnx" ] && exit 0
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
curl -fsSL --retry 3 -o "$tmp/m.tgz" https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz
echo "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3  $tmp/m.tgz" | sha256sum -c - >/dev/null
tar xzf "$tmp/m.tgz" -C "$tmp"
mkdir -p "$dest" && cp "$tmp/onnx/model.onnx" "$tmp/onnx/tokenizer.json" "$dest/"
