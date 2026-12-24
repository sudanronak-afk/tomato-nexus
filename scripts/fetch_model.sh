#!/usr/bin/env bash
# Downloads the public all-MiniLM-L6-v2 ONNX model, verifies its checksum and quantises it to int8 (about 3x faster on CPU).
# Usage: fetch_model.sh [destination] [python with onnx and onnxruntime]
set -euo pipefail
dest="${1:-backend/models/all-MiniLM-L6-v2}"; py="${2:-backend/.venv/bin/python}"
[ -f "$dest/model.onnx" ] && exit 0
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
"$py" -c "import sys, urllib.request as u; u.urlretrieve(sys.argv[2], sys.argv[1])" "$tmp/m.tgz" https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz
echo "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3  $tmp/m.tgz" | sha256sum -c - >/dev/null
tar xzf "$tmp/m.tgz" -C "$tmp"
mkdir -p "$dest" && cp "$tmp/onnx/tokenizer.json" "$dest/"
"$py" -W ignore -c "import sys; from onnxruntime.quantization import quantize_dynamic, QuantType; quantize_dynamic(sys.argv[1], sys.argv[2], weight_type=QuantType.QInt8)" "$tmp/onnx/model.onnx" "$dest/model.onnx"
