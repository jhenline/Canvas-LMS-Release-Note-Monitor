#!/bin/zsh
# Install (or reinstall) the launchd jobs:
#   com.canvas.release-notes-checker    weekly check + email (Mondays 9:00)
#   com.canvas.release-notes-dashboard  dashboard always running at http://localhost:5050
# Usage: ./launchd/install.sh [--no-dashboard]     Remove both: ./launchd/install.sh --uninstall
set -e
DIR="$(cd "$(dirname "$0")/.." && pwd)"
UID_="$(id -u)"
LABELS=(com.canvas.release-notes-checker com.canvas.release-notes-dashboard)
[[ "$1" == "--no-dashboard" ]] && LABELS=(com.canvas.release-notes-checker)

if [[ "$1" == "--uninstall" ]]; then
  for L in com.canvas.release-notes-checker com.canvas.release-notes-dashboard; do
    launchctl bootout "gui/$UID_/$L" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/$L.plist"
    echo "Removed $L"
  done
  exit 0
fi

mkdir -p "$DIR/logs" "$HOME/Library/LaunchAgents"
for L in $LABELS; do
  DEST="$HOME/Library/LaunchAgents/$L.plist"
  launchctl bootout "gui/$UID_/$L" 2>/dev/null || true
  sed "s|__DIR__|$DIR|g" "$DIR/launchd/$L.plist.template" > "$DEST"
  launchctl bootstrap "gui/$UID_" "$DEST"
  echo "Installed $L"
done
echo "Weekly check: Mondays 9:00. Run now with: launchctl kickstart gui/$UID_/com.canvas.release-notes-checker"
[[ " ${LABELS[*]} " == *dashboard* ]] && echo "Dashboard: http://localhost:5050 (restart: launchctl kickstart -k gui/$UID_/com.canvas.release-notes-dashboard)"
exit 0
