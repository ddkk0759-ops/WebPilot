#!/bin/sh
# Frozen commit recommended by BrowserGym. Only the local HTML fixtures are used.
set -eu
cd "$(dirname "$0")/.."
rev=7fd85d71a4b60325c6585396ec4f48377d049838
archive=.cache/bootstrap/miniwob.tar.gz
mkdir -p .cache/bootstrap .local/miniwob
if [ ! -f "$archive" ]; then
    curl -fsSL --proto '=https' --retry 3 "https://codeload.github.com/Farama-Foundation/miniwob-plusplus/tar.gz/$rev" -o "$archive.part"
    mv "$archive.part" "$archive"
fi
printf '%s  %s\n' 89cc878fc4769d8815630f5367c5c53b0ad4ae0a98b6fa9663eba83cf99a3807 "$archive" | shasum -a 256 -c -
tar -xzf "$archive" -C .local/miniwob --strip-components 1 "MiniWoB-plusplus-$rev/miniwob/html" "MiniWoB-plusplus-$rev/LICENSE"
test -f .local/miniwob/miniwob/html/miniwob/click-test.html
echo "MiniWoB++ $rev ready"
