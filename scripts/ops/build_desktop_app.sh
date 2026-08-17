#!/bin/zsh
# CryptoTrader.app 네이티브 셸 빌드 (swiftc — 의존성 설치 0)
# 산출: desktop/CryptoTrader.app/Contents/MacOS/CryptoTrader (컴파일 바이너리, arm64)
set -euo pipefail

# 루트는 이 스크립트 위치에서 유도한다(하드코딩 금지 — 체크아웃 위치가 기기마다 다르다).
# ${0:A} = 이 파일의 절대경로, :h 두 번 = scripts/ops → scripts → 루트.
ROOT="${CRYPTO_PROJECT_ROOT:-${0:A:h:h:h}}"
SRC="$ROOT/desktop/CryptoTraderShell.swift"
APP="$ROOT/desktop/CryptoTrader.app"
OUT="$APP/Contents/MacOS/CryptoTrader"
RES="$APP/Contents/Resources"
ICON_SRC="$ROOT/desktop/icon_build/AppIcon.icns"
PLIST="$APP/Contents/Info.plist"

/usr/bin/swiftc -O -target arm64-apple-macosx12.0 \
  -framework Cocoa -framework WebKit \
  -o "$OUT" "$SRC"

# 앱 아이콘 유지 — 빌드가 Resources를 건드리지 않아도 재서명 전 존재·plist 확인
mkdir -p "$RES"
if [[ -f "$ICON_SRC" ]]; then
  cp -f "$ICON_SRC" "$RES/AppIcon.icns"
fi
if [[ -f "$RES/AppIcon.icns" ]]; then
  /usr/libexec/PlistBuddy -c "Set :CFBundleIconFile AppIcon" "$PLIST" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string AppIcon" "$PLIST"
  /usr/libexec/PlistBuddy -c "Set :CFBundleIconName AppIcon" "$PLIST" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleIconName string AppIcon" "$PLIST"
fi

# ad-hoc 서명 — 로컬 실행용(배포 아님)
/usr/bin/codesign --force --deep --sign - "$APP" 2>/dev/null || true

echo "built: $OUT ($(file -b "$OUT" | cut -d, -f1))"
[[ -f "$RES/AppIcon.icns" ]] && echo "icon:  $RES/AppIcon.icns"
