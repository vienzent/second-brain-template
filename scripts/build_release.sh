#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
archive="$repo/dist/second-brain-template.zip"
checksum="$archive.sha256"

git -C "$repo" diff --quiet
git -C "$repo" diff --cached --quiet
mkdir -p "$repo/dist"
git -C "$repo" archive \
  --format=zip \
  --prefix=second-brain-template/ \
  --output="$archive" \
  HEAD
(
  cd "$repo/dist"
  sha256sum "$(basename "$archive")" > "$(basename "$checksum")"
)
printf 'created %s\n' "$archive"
printf 'created %s\n' "$checksum"
