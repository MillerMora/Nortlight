#!/bin/sh
# Installs Nortlight for the current user, on Linux and macOS.
#   From a copy of the project:  ./install.sh
#   Without downloading it:      curl -fsSL https://raw.githubusercontent.com/MillerMora/Nortlight/main/install.sh | sh
#   To remove it:                ./install.sh --uninstall   (or: ... | sh -s -- --uninstall)
# GIMP from Flatpak, Snap, AppImage and every distribution loads plug-ins from ~/.config/GIMP. For another folder, set GIMP_PLUGINS.
set -eu

archive="${NORTLIGHT_ARCHIVE:-https://github.com/MillerMora/Nortlight/releases/latest/download/nortlight.tar.gz}"

fail() {
    echo "Nortlight: $1" >&2
    exit 1
}

plugin_folders() {
    if [ -n "${GIMP_PLUGINS:-}" ]; then
        echo "$GIMP_PLUGINS"
        return
    fi
    case "$(uname -s)" in
        Darwin) settings="$HOME/Library/Application Support/GIMP" ;;
        *) settings="${XDG_CONFIG_HOME:-$HOME/.config}/GIMP" ;;
    esac
    found=
    for version in "$settings"/3.[2-9]; do       # every GIMP that has been opened, from 3.2 on
        if [ -d "$version" ]; then
            echo "$version/plug-ins"
            found=1
        fi
    done
    [ -n "$found" ] || echo "$settings/3.2/plug-ins"
}

check_python() {
    # Some distributions, such as openSUSE, leave out of GIMP what plug-ins in Python need. Flatpak, Snap and AppImage bring it.
    [ "$(uname -s)" = Linux ] || return 0
    case "$(command -v gimp || true)" in
        /usr/bin/*) ;;
        *) return 0 ;;
    esac
    if ! python3 -c 'import gi; gi.require_version("Gimp", "3.0"); from gi.repository import Gimp' >/dev/null 2>&1; then
        echo
        echo "Your GIMP cannot run plug-ins in Python yet, so Nortlight will not appear. Install this first:"
        if command -v zypper >/dev/null 2>&1; then
            echo "  sudo zypper install gimp-plugin-python3"
        elif command -v pacman >/dev/null 2>&1; then
            echo "  sudo pacman -S python-gobject"
        elif command -v apt-get >/dev/null 2>&1; then
            echo "  sudo apt install python3-gi gir1.2-gimp-3.0"
        elif command -v dnf >/dev/null 2>&1; then
            echo "  sudo dnf install python3-gobject"
        else
            echo "  PyGObject for Python 3"
        fi
        echo
    fi
}

main() {
    # The script may come through a pipe: then there is no folder next to it.
    source_folder=
    case "$0" in
        *install.sh) source_folder="$(cd "$(dirname "$0")" && pwd)/nortlight" ;;
    esac

    if [ "${1:-}" != "--uninstall" ] && [ ! -f "$source_folder/nortlight.py" ]; then
        temporary="$(mktemp -d)"
        trap 'rm -rf -- "$temporary"' EXIT
        echo "Downloading Nortlight..."
        if [ -f "$archive" ]; then
            cp -- "$archive" "$temporary/nortlight.tar.gz"
        elif command -v curl >/dev/null 2>&1; then
            curl -fsSL "$archive" -o "$temporary/nortlight.tar.gz" || fail "could not download $archive"
        elif command -v wget >/dev/null 2>&1; then
            wget -qO "$temporary/nortlight.tar.gz" "$archive" || fail "could not download $archive"
        else
            fail "curl or wget is needed"
        fi
        tar -xzf "$temporary/nortlight.tar.gz" -C "$temporary" || fail "the download is damaged"
        source_folder="$temporary/nortlight"
        [ -f "$source_folder/nortlight.py" ] || fail "the download is not complete"
    fi

    plugin_folders | while IFS= read -r folder; do
        target="$folder/nortlight"
        rm -rf -- "$target"
        if [ "${1:-}" = "--uninstall" ]; then
            rm -rf -- "${folder%/*}/nortlight-subject"      # what "Remove background" downloads
            echo "Removed $target"
            continue
        fi
        mkdir -p -- "$folder"
        cp -R -- "$source_folder" "$target"
        chmod +x "$target/nortlight.py"
        echo "Installed in $target"
    done

    if [ "${1:-}" = "--uninstall" ]; then
        rm -rf -- "$HOME/snap/gimp/common/nortlight-subject"
        echo "Your saved looks were kept."
    else
        check_python
        echo "Restart GIMP and look for the Nortlight menu."
    fi
}

main "$@"                                       # at the end, so that a download cut in half does nothing
