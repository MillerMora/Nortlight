#!/usr/bin/env bash
# Installs Nortlight for the current user. Usage: ./install.sh [--uninstall]
# Flatpak GIMP also loads plug-ins from ~/.config/GIMP. For another folder, set GIMP_PLUGINS.
set -euo pipefail

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/nortlight"
target="${GIMP_PLUGINS:-${XDG_CONFIG_HOME:-$HOME/.config}/GIMP/3.2/plug-ins}/nortlight"

rm -rf -- "$target"
if [ "${1:-}" = "--uninstall" ]; then
    echo "Removed $target"
    echo "Your saved looks were kept."
    exit 0
fi

mkdir -p -- "$(dirname "$target")"
cp -r -- "$source_dir" "$target"
chmod +x -- "$target/nortlight.py"
echo "Installed in $target"
echo "Restart GIMP and look for the Nortlight menu."
