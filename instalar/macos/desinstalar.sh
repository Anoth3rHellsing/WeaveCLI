#!/bin/bash
# Quita lo que puso instalar.sh. No toca Hermes, ni tus proyectos, ni data/weave.db.
#   bash instalar/macos/desinstalar.sh [--simular]
set -uo pipefail
SIMULAR=0; [ "${1:-}" = "--simular" ] && SIMULAR=1
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
ETIQUETA="com.weave.panel"
hacer() { if [ "$SIMULAR" = 1 ]; then printf '[simular] %s\n' "$*"; else "$@"; fi; }

if [ "$(uname -s)" = Darwin ]; then
  hacer launchctl bootout "gui/$(id -u)/$ETIQUETA" 2>/dev/null
  hacer rm -f "$HOME/Library/LaunchAgents/$ETIQUETA.plist" "$HOME/Desktop/Weave.command"
fi
HERMES="$(command -v hermes 2>/dev/null || echo "$HOME/.local/bin/hermes")"
[ -x "$HERMES" ] && hacer "$HERMES" plugins disable weave-registro
hacer rm -f "$HERMES_HOME/plugins/weave-registro" "$HOME/.local/bin/weave" "$HOME/.weave/ventana.json"
hacer rm -rf "$HOME/.weave/venv" "$HOME/.weave/webview"
echo "Weave desinstalado. Tu base de datos sigue en data/weave.db y tus proyectos no se tocaron."
