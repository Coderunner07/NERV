#!/bin/bash
# build.sh mac       -> builds NERV.app and puts it in ~/Applications
# build.sh sim [ID]  -> builds for the booted iOS simulator (or device ID) and starts it
set -euo pipefail
cd "$(dirname "$0")"
out="$PWD/build"
if [ "${1:-mac}" = mac ]; then
  xcodebuild -quiet -project NERV.xcodeproj -target NERV -sdk macosx SYMROOT="$out" OBJROOT="$out/obj" ARCHS=arm64 build
  mkdir -p ~/Applications
  rm -rf ~/Applications/NERV.app
  mv "$out/Release/NERV.app" ~/Applications/NERV.app  # one copy only, or macOS may open the stale one
  echo "installed: ~/Applications/NERV.app"
else
  xcodebuild -quiet -project NERV.xcodeproj -target NERV -sdk iphonesimulator SYMROOT="$out" OBJROOT="$out/obj" ARCHS=arm64 build
  xcrun simctl install "${2:-booted}" "$out/Release-iphonesimulator/NERV.app"
  xcrun simctl launch "${2:-booted}" local.agent.nerv
fi
