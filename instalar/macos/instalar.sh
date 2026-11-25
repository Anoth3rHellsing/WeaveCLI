#!/bin/bash
# Instalador de Weave para macOS (también sirve en Linux).
#
#   bash instalar/macos/instalar.sh            instala, preguntando lo que haga falta
#   bash instalar/macos/instalar.sh --si       contesta "sí" a todo (sin preguntas)
#   bash instalar/macos/instalar.sh --simular  muestra lo que haría, sin tocar nada
#
# Qué hace: comprueba git y Python >= 3.12, instala Hermes Agent si falta (con su
# instalador oficial, preguntando antes), enlaza el plugin de Weave en Hermes, crea
# el comando `weave`, un «Weave.command» en el Escritorio para abrir el cliente con
# doble clic y, si quieres, un agente de inicio de sesión que arranca el cliente solo.
# No pide ni guarda claves: van en ~/.hermes/.env (fuera del repositorio).
#
# Escrito para el bash 3.2 que trae macOS: nada de arrays asociativos ni ${x,,}.
set -euo pipefail

SI=0
SIMULAR=0
for arg in "$@"; do
  case "$arg" in
    --si|-y) SI=1 ;;
    --simular|--dry-run) SIMULAR=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg (usa --si, --simular o --help)"; exit 2 ;;
  esac
done

AQUI="$(cd "$(dirname "$0")" && pwd)"
WEAVE_DIR="$(cd "$AQUI/../.." && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
BIN="$HOME/.local/bin"
PUERTO="${WEAVE_PUERTO:-8765}"
ETIQUETA="com.weave.panel"

paso() { printf '\n\033[1;35m==>\033[0m %s\n' "$*"; }
ok()   { printf '    \033[32mok\033[0m %s\n' "$*"; }
aviso(){ printf '    \033[33m!\033[0m %s\n' "$*"; }
falla(){ printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
hacer() {  # ejecuta, o solo lo muestra con --simular
  if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s\n' "$*"; else "$@"; fi
}
escribir() {  # escribir RUTA (contenido por stdin)
  if [ "$SIMULAR" = 1 ]; then printf '    [simular] escribir %s\n' "$1"; cat >/dev/null; else cat >"$1"; fi
}
preguntar() {  # preguntar "texto" -> 0 si sí
  if [ "$SI" = 1 ]; then return 0; fi
  if [ ! -t 0 ]; then return 1; fi
  printf '    %s [s/N] ' "$1"; read -r r
  case "$r" in s|S|si|sí|Si|SI|y|Y|yes) return 0 ;; *) return 1 ;; esac
}

# ---------------------------------------------------------------- sistema
paso "Sistema"
SO="$(uname -s)"
# Solo para probar el instalador fuera de un Mac: con --simular, WEAVE_SO=Darwin recorre la rama de macOS.
if [ "$SIMULAR" = 1 ] && [ -n "${WEAVE_SO:-}" ]; then SO="$WEAVE_SO"; fi
case "$SO" in
  Darwin) ok "macOS $(sw_vers -productVersion 2>/dev/null || echo '?')" ;;
  Linux)  ok "Linux (no es macOS, pero el instalador sirve igual; sin el atajo .command ni LaunchAgent)" ;;
  *) if [ "$SIMULAR" = 1 ]; then aviso "$SO: solo se simula"; else falla "Este instalador es para macOS o Linux (sistema: $SO)."; fi ;;
esac
[ -f "$WEAVE_DIR/weave/__init__.py" ] || falla "No encuentro Weave en $WEAVE_DIR (¿moviste instalar.sh fuera del repo?)."
ok "Weave en $WEAVE_DIR"

# ---------------------------------------------------------------- git
paso "git"
if command -v git >/dev/null 2>&1; then ok "$(git --version)"
elif [ "$SO" = Darwin ]; then
  aviso "No hay git. macOS lo instala con las Command Line Tools."
  if preguntar "¿Abrir el instalador de las Command Line Tools?"; then hacer xcode-select --install || true; fi
  falla "Instala git (xcode-select --install) y vuelve a ejecutar este instalador."
else falla "Instala git con el gestor de paquetes de tu sistema."
fi

# ---------------------------------------------------------------- python
paso "Python >= 3.12"
PY=""
for c in python3.14 python3.13 python3.12 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  aviso "No encuentro Python 3.12 o más nuevo (el que trae macOS suele ser 3.9)."
  if command -v brew >/dev/null 2>&1 && preguntar "¿Instalarlo con Homebrew (brew install python@3.12)?"; then
    hacer brew install python@3.12
    PY="$(brew --prefix)/bin/python3.12"
  else
    falla "Instala Python 3.12+ (https://www.python.org/downloads/ o brew install python@3.12) y repite."
  fi
fi
ok "$PY ($("$PY" --version 2>&1 || echo 'se instalará'))"

# ---------------------------------------------------------------- hermes
paso "Hermes Agent"
HERMES="$(command -v hermes 2>/dev/null || true)"
[ -z "$HERMES" ] && [ -x "$BIN/hermes" ] && HERMES="$BIN/hermes"
if [ -z "$HERMES" ]; then
  aviso "Hermes no está instalado."
  if preguntar "¿Instalarlo con su instalador oficial (curl https://hermes-agent.nousresearch.com/install.sh | bash)?"; then
    if [ "$SIMULAR" = 1 ]; then printf '    [simular] curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash\n'
    else curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash; fi
    HERMES="$(command -v hermes 2>/dev/null || echo "$BIN/hermes")"
  else
    falla "Weave necesita Hermes: https://hermes-agent.nousresearch.com/docs"
  fi
fi
ok "Hermes en $HERMES"

# ---------------------------------------------------------------- tests
paso "Tests de Weave"
if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s -m unittest discover -s tests -t .\n' "$PY"
elif (cd "$WEAVE_DIR" && "$PY" -m unittest discover -s tests -t . >/tmp/weave-tests.log 2>&1); then
  ok "en verde ($(grep -E '^Ran ' /tmp/weave-tests.log || echo 'ok'))"
else
  aviso "Algunos tests fallan en este equipo: mira /tmp/weave-tests.log. Sigo con la instalación."
fi

# ---------------------------------------------------------------- automejora
paso "Automejora (weave mejora su propio núcleo)"
# Las mejoras del núcleo son tareas en este mismo repo: rama, tests y merge. Sin git no hay ramas.
if [ -d "$WEAVE_DIR/.git" ]; then
  ok "repo git en $WEAVE_DIR: las mejoras del núcleo van en ramas y entran con tu merge"
  ok "tras fusionar una mejora del núcleo: botón «reiniciar weave» en el panel, o: weave reiniciar"
else
  aviso "$WEAVE_DIR no es un repo git (¿copiado sin .git?). Funciona todo menos «mejorar el núcleo»: git init, git add -A y git commit lo arreglan."
fi

# ---------------------------------------------------------------- ventana propia
paso "Ventana propia de Weave (pywebview)"
# Entorno virtual propio: pywebview no toca el Python del sistema. Versión fija, la probada en Windows.
PYWEBVIEW_VERSION="6.2.1"
VENV="$HOME/.weave/venv"
PY_APP="$PY"
if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import webview' 2>/dev/null; then
  ok "pywebview ya está en $VENV"; PY_APP="$VENV/bin/python"
elif preguntar "¿Instalar pywebview $PYWEBVIEW_VERSION en $VENV para abrir Weave en su propia ventana?"; then
  if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s -m venv %s; pip install pywebview==%s\n' "$PY" "$VENV" "$PYWEBVIEW_VERSION"
  elif "$PY" -m venv "$VENV" && "$VENV/bin/python" -m pip install --disable-pip-version-check -q "pywebview==$PYWEBVIEW_VERSION"; then
    ok "pywebview $PYWEBVIEW_VERSION en $VENV"; PY_APP="$VENV/bin/python"
  else aviso "No pude instalar pywebview; Weave se abrirá en el navegador."; fi
else aviso "Sin pywebview: Weave se abrirá en el navegador."; fi

# ---------------------------------------------------------------- plugin
paso "Plugin de Weave en Hermes"
hacer mkdir -p "$HERMES_HOME/plugins"
hacer ln -sfn "$WEAVE_DIR/weave/hermes_plugin" "$HERMES_HOME/plugins/weave-registro"
ok "enlace $HERMES_HOME/plugins/weave-registro -> $WEAVE_DIR/weave/hermes_plugin"
hacer "$HERMES" plugins enable weave-registro || aviso "No pude activarlo; hazlo con: hermes plugins enable weave-registro"
hacer "$HERMES" gateway restart || aviso "Reinicia el gateway cuando puedas: hermes gateway restart"

# ---------------------------------------------------------------- comando weave
paso "Comando «weave»"
hacer mkdir -p "$BIN"
escribir "$BIN/weave" <<EOF
#!/bin/sh
# Lanzador de Weave (creado por instalar/macos/instalar.sh).
cd "$WEAVE_DIR" && exec "$PY_APP" -m weave "\$@"
EOF
hacer chmod +x "$BIN/weave"
ok "$BIN/weave  →  weave panel · weave hoy · weave sombra · weave saldo"
case ":$PATH:" in *":$BIN:"*) ;; *) aviso "Añade $BIN a tu PATH (por ejemplo en ~/.zshrc: export PATH=\"$BIN:\$PATH\")." ;; esac

# ---------------------------------------------------------------- atajo y arranque
if [ "$SO" = Darwin ]; then
  paso "Atajo «Weave.command» en el Escritorio"
  escribir "$HOME/Desktop/Weave.command" <<EOF
#!/bin/sh
# Doble clic: abre Weave en su ventana; la ventana arranca el cliente si no está ya
# (sin pywebview, abre el navegador). Cerrar esta Terminal no cierra Weave.
cd "$WEAVE_DIR" && nohup "$PY_APP" -m weave app --puerto $PUERTO >>"\$HOME/Library/Logs/weave-app.log" 2>&1 &
EOF
  hacer chmod +x "$HOME/Desktop/Weave.command"
  ok "doble clic en Weave.command abre http://127.0.0.1:$PUERTO"

  paso "Arranque al iniciar sesión (opcional)"
  if preguntar "¿Arrancar el cliente de Weave solo al iniciar sesión?"; then
    PLIST="$HOME/Library/LaunchAgents/$ETIQUETA.plist"
    hacer mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
    escribir "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$ETIQUETA</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>weave</string><string>panel</string><string>--puerto</string><string>$PUERTO</string><string>--esperar</string><string>20</string></array>
  <key>WorkingDirectory</key><string>$WEAVE_DIR</string>
  <key>EnvironmentVariables</key><dict><key>WEAVE_HERMES</key><string>$HERMES</string><key>PATH</key><string>$BIN:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/weave-panel.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/weave-panel.log</string>
</dict>
</plist>
EOF
    hacer launchctl bootout "gui/$(id -u)/$ETIQUETA" 2>/dev/null || true
    hacer launchctl bootstrap "gui/$(id -u)" "$PLIST"
    ok "LaunchAgent $ETIQUETA activo (registro en ~/Library/Logs/weave-panel.log)"
  else
    ok "sin arranque automático (puedes repetir el instalador para activarlo)"
  fi
fi

# ---------------------------------------------------------------- claves
paso "Claves"
if [ -f "$HERMES_HOME/.env" ] && grep -q '^ANTHROPIC_API_KEY=.' "$HERMES_HOME/.env" 2>/dev/null; then
  ok "ANTHROPIC_API_KEY está en $HERMES_HOME/.env"
else
  aviso "Pon ANTHROPIC_API_KEY (y DEEPSEEK_API_KEY si usas DeepSeek) en $HERMES_HOME/.env. Weave nunca las pide ni las guarda."
fi

paso "Listo"
echo "    Abre el cliente con:  weave panel   (o doble clic en Weave.command)  →  http://127.0.0.1:$PUERTO"
echo "    Desinstalar:          bash $AQUI/desinstalar.sh"
[ "$SIMULAR" = 1 ] && echo "    (simulación: no se cambió nada)"
exit 0
