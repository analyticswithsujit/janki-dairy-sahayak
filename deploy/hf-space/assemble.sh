#!/usr/bin/env bash
# Build the folder that is uploaded to the Hugging Face Space: the app, its data and docs, the Space
# Dockerfile at the root, and a README with the Space's settings on top.
set -euo pipefail
out="${1:?usage: assemble.sh <out-dir>}"
rm -rf "$out"; mkdir -p "$out/deploy/hf-space"
cp -r app db scripts web docs pyproject.toml LICENSE "$out/"
cp deploy/hf-space/entrypoint.sh "$out/deploy/hf-space/"
cp deploy/hf-space/Dockerfile "$out/Dockerfile"
cat deploy/hf-space/README.space.md README.md > "$out/README.md"
find "$out" -name "__pycache__" -prune -exec rm -rf {} +
