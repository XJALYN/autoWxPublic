#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

SRC="${1:-AI微信公众号助手AppIcon设计.png}"
ICONDIR="build/icons"
ICONSET="$ICONDIR/AppIcon.iconset"
APPICONDIR="app/icons"

if [[ ! -f "$SRC" ]]; then
  echo "Source icon not found: $SRC" >&2
  exit 1
fi

mkdir -p "$ICONSET" "$ICONDIR/png" "$APPICONDIR"

sips -z 16 16 "$SRC" --out "$ICONSET/icon_16x16.png" >/dev/null
sips -z 32 32 "$SRC" --out "$ICONSET/icon_16x16@2x.png" >/dev/null
sips -z 32 32 "$SRC" --out "$ICONSET/icon_32x32.png" >/dev/null
sips -z 64 64 "$SRC" --out "$ICONSET/icon_32x32@2x.png" >/dev/null
sips -z 128 128 "$SRC" --out "$ICONSET/icon_128x128.png" >/dev/null
sips -z 256 256 "$SRC" --out "$ICONSET/icon_128x128@2x.png" >/dev/null
sips -z 256 256 "$SRC" --out "$ICONSET/icon_256x256.png" >/dev/null
sips -z 512 512 "$SRC" --out "$ICONSET/icon_256x256@2x.png" >/dev/null
sips -z 512 512 "$SRC" --out "$ICONSET/icon_512x512.png" >/dev/null
sips -z 1024 1024 "$SRC" --out "$ICONSET/icon_512x512@2x.png" >/dev/null

iconutil -c icns "$ICONSET" -o "$ICONDIR/icon.icns"
cp "$ICONSET/icon_512x512.png" "$ICONDIR/icon.png"

for size in 16 32 48 64 128 256 512; do
  sips -z "$size" "$size" "$SRC" --out "$ICONDIR/png/icon-${size}.png" >/dev/null
done

sips -z 32 32 "$SRC" --out "$APPICONDIR/favicon-32.png" >/dev/null
sips -z 16 16 "$SRC" --out "$APPICONDIR/favicon-16.png" >/dev/null
sips -z 192 192 "$SRC" --out "$APPICONDIR/icon-192.png" >/dev/null
sips -z 32 32 "$SRC" --out "$APPICONDIR/app-icon-32.png" >/dev/null

.venv/bin/python3 - <<PY
from PIL import Image
from pathlib import Path

src = Path("$SRC")
ico_path = Path("$ICONDIR/icon.ico")
sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
Image.open(src).save(ico_path, format="ICO", sizes=sizes)
print(f"Generated icons in {Path('$ICONDIR').resolve()}")
PY
