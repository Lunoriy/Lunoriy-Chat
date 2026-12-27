#!/bin/sh
# Installs Lunoriy Chat for the current user. --remove takes it away again; chats and sign-ins stay in ~/.local/share/lunoriy-chat.
set -eu
cd "$(dirname "$0")"
id=io.github.lunoriy.Chat
data="${XDG_DATA_HOME:-$HOME/.local/share}"; app="$data/lunoriy-chat/app"; bin="$HOME/.local/bin/lunoriy-chat"; desktop="$data/applications/$id.desktop"
icon="$data/icons/hicolor/scalable/apps/$id.svg"; glass="$data/icons/GlasIcons/scalable/apps/$id.svg"
if [ "${1:-}" = "--remove" ]; then rm -rf "${app:?}"; rm -f "$bin" "$desktop" "$icon" "$glass"; echo "Removed."; exit 0; fi
python3 -c 'import gi; gi.require_version("Adw","1"); from gi.repository import Adw' || { echo "Missing packages: sudo pacman -S python-gobject libadwaita"; exit 1; }
python3 -c 'import gi; gi.require_version("WebKit","6.0")' 2>/dev/null || echo "Note: Dot and Cloud need: sudo pacman -S webkitgtk-6.0"
command -v claude >/dev/null || echo "Note: Claude accounts need Claude Code (claude)."
[ -x /usr/lib/chatgpt/resources/codex ] || command -v codex >/dev/null || echo "Note: ChatGPT accounts need the ChatGPT app or codex."
mkdir -p "$app" "$(dirname "$bin")" "$(dirname "$desktop")" "$(dirname "$icon")"
chmod 700 "$data/lunoriy-chat"
rm -rf "${app:?}/lunoriychat"; cp -r lunoriychat "$app/"; rm -rf "$app/lunoriychat/__pycache__"; python3 -m compileall -q "$app/lunoriychat"
cp lunoriychat/icon.svg "$icon"; [ -d "$(dirname "$glass")" ] && cp lunoriychat/icon.svg "$glass"
printf '#!/bin/sh\nPYTHONPATH="%s" exec python3 -m lunoriychat "$@"\n' "$app" > "$bin"; chmod +x "$bin"
cat > "$desktop" <<END
[Desktop Entry]
Type=Application
Name=Lunoriy Chat
GenericName=AI chat
Comment=Your Claude and ChatGPT accounts in one window
Exec=$bin
Icon=$id
Categories=Utility;Chat;Network;
Keywords=AI;Claude;ChatGPT;Chat;
StartupNotify=true
END
update-desktop-database "$data/applications" 2>/dev/null || true
for t in hicolor GlasIcons; do gtk-update-icon-cache -qtf "$data/icons/$t" 2>/dev/null || true; done
echo "Done. Start it from the app menu or with: lunoriy-chat"
