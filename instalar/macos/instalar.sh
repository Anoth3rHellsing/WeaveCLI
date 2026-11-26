#!/bin/bash
# Instalador de Weave para macOS (también sirve en Linux).
#
#   bash instalar/macos/instalar.sh            instala, preguntando lo que haga falta
#   bash instalar/macos/instalar.sh --si       contesta "sí" a todo (sin preguntas)
#   bash instalar/macos/instalar.sh --simular  muestra lo que haría, sin tocar nada
#   bash instalar/macos/instalar.sh --preparar-repos   si la carpeta no es un repo git (copia de un paquete), lo crea sin preguntar
#
# Qué hace: comprueba git, instala Hermes Agent si falta (con su instalador oficial,
# preguntando antes), busca Python >= 3.12 (si no hay, usa el que trae Hermes), enlaza el plugin de Weave en Hermes, deja el
# gateway de Hermes arrancando al iniciar sesión, crea el comando `weave`, un
# «Weave.command» en el Escritorio para abrir el cliente con doble clic y, si quieres,
# un agente de inicio de sesión que arranca el cliente solo.
# No pide ni guarda claves: van en ~/.hermes/.env (fuera del repositorio).
#
# Escrito para el bash 3.2 que trae macOS: nada de arrays asociativos ni ${x,,}.
set -euo pipefail

SI=0
SIMULAR=0
PREPARAR=0
for arg in "$@"; do
  case "$arg" in
    --si|-y) SI=1 ;;
    --simular|--dry-run) SIMULAR=1 ;;
    --preparar-repos) PREPARAR=1 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg (usa --si, --simular, --preparar-repos o --help)"; exit 2 ;;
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

# ---------------------------------------------------------------- python
paso "Python >= 3.12"
PYTHON_PKG="3.14.10"   # instalador oficial de python.org para macOS (comprobado que existe el 26-11-2026)
vale_py() { command -v "$1" >/dev/null 2>&1 && "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; }
buscar_py() {  # el del sistema, el de Homebrew o el de python.org
  for c in python3.14 python3.13 python3.12 python3 python /opt/homebrew/bin/python3 /usr/local/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if vale_py "$c"; then command -v "$c"; return 0; fi
  done
  return 1
}
PY=""
# Solo para probar el instalador: con --simular, WEAVE_SIN_PYTHON=1 hace como si el equipo no tuviera Python.
if [ "$SIMULAR" = 1 ] && [ -n "${WEAVE_SIN_PYTHON:-}" ]; then :; else PY="$(buscar_py || true)"; fi
if [ -z "$PY" ]; then
  # Un Mac recién estrenado no trae Python 3.12, pero Hermes trae el suyo: sirve, y no hay que instalar nada más.
  for c in "$HERMES_HOME"/tools/python-*/bin/python3 "$HERMES_HOME"/tools/python-*/python/bin/python3; do
    if vale_py "$c"; then PY="$c"; break; fi
  done
  if [ -n "$PY" ]; then
    aviso "No hay Python 3.12+ en el sistema: uso el que trae Hermes. Si Hermes lo actualiza y Weave deja de abrir, repite este instalador."
  fi
fi
if [ -z "$PY" ]; then
  aviso "No encuentro Python 3.12 o más nuevo (el que trae macOS suele ser 3.9)."
  if command -v brew >/dev/null 2>&1 && preguntar "¿Instalarlo con Homebrew (brew install python@3.12)?"; then
    hacer brew install python@3.12
    PY="$(brew --prefix)/bin/python3.12"
  elif [ "$SO" = Darwin ] && preguntar "¿Descargo el instalador oficial de Python $PYTHON_PKG (python.org) y lo abro?"; then
    PKG="$HOME/Downloads/python-$PYTHON_PKG-macos11.pkg"
    hacer mkdir -p "$HOME/Downloads"
    hacer curl -fL --progress-bar -o "$PKG" "https://www.python.org/ftp/python/$PYTHON_PKG/python-$PYTHON_PKG-macos11.pkg"
    hacer open "$PKG"
    if [ "$SIMULAR" = 1 ]; then PY="python3"
    else
      if [ -t 0 ]; then printf '    Sigue el instalador de Python y, cuando termine, pulsa Intro '; read -r _; fi
      PY="$(buscar_py || true)"
      [ -n "$PY" ] || falla "Python todavía no aparece. Termina su instalador y repite este."
    fi
  else
    falla "Instala Python 3.12+ (https://www.python.org/downloads/ o brew install python@3.12) y repite."
  fi
fi
ok "$PY ($("$PY" --version 2>&1 || echo 'se instalará'))"

# ---------------------------------------------------------------- tests
paso "Tests de Weave (tardan unos minutos)"
if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s -m unittest discover -s tests -t .\n' "$PY"
elif (cd "$WEAVE_DIR" && "$PY" -m unittest discover -s tests -t . >/tmp/weave-tests.log 2>&1); then
  ok "en verde ($(grep -E '^Ran ' /tmp/weave-tests.log || echo 'ok'))"
else
  aviso "Algunos tests fallan en este equipo: mira /tmp/weave-tests.log. Sigo con la instalación."
fi

# ---------------------------------------------------------------- automejora
paso "Automejora (weave mejora su propio núcleo)"
# Las mejoras del núcleo son tareas en este mismo repo: rama, tests y merge. Sin git no hay ramas.
preparar_repo() {  # git init, identidad local si falta y primer commit: lo mismo que al dar de alta un proyecto
  if [ "$SIMULAR" = 1 ]; then printf '    [simular] git init y primer commit en %s\n' "$1"; return 0; fi
  if r="$(cd "$WEAVE_DIR" && "$PY" -c "import sys; from weave import ramas; print(' '.join(ramas.preparar_repo(sys.argv[1])[1]))" "$1" 2>&1)"; then
    ok "$1 ya es un repo git. $r"
  else
    aviso "No pude preparar $1 como repo git: $r"
  fi
}
if [ -d "$WEAVE_DIR/.git" ]; then
  ok "repo git en $WEAVE_DIR: las mejoras del núcleo van en ramas y entran con tu merge"
  ok "tras fusionar una mejora del núcleo: botón «reiniciar weave» en el panel, o: weave reiniciar"
elif [ "$PREPARAR" = 1 ] || preguntar "$WEAVE_DIR no es un repo git (¿copia de un paquete?). ¿Lo preparo (git init y primer commit) para que Weave pueda mejorarse a sí mismo?"; then
  preparar_repo "$WEAVE_DIR"
else
  aviso "$WEAVE_DIR no es un repo git. Funciona todo menos «mejorar el núcleo». Para tenerlo, repite el instalador con --preparar-repos."
fi
# Los módulos viven en un proyecto aparte, al lado. Si llegó copiado (sin .git), también se prepara:
# cada módulo nuevo es una rama de ese repo.
MOD_DIR="${WEAVE_MODULOS:-$(dirname "$WEAVE_DIR")/Weave-modulos}"
if [ -f "$MOD_DIR/.weave-modulos" ] && [ ! -d "$MOD_DIR/.git" ]; then
  if [ "$PREPARAR" = 1 ] || preguntar "$MOD_DIR (los módulos) no es un repo git. ¿Lo preparo?"; then preparar_repo "$MOD_DIR"; fi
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

# ---------------------------------------------------------------- gateway
paso "Gateway de Hermes"
# Las tareas corren dentro del gateway: que arranque solo al iniciar sesión y que esté en marcha ya.
hacer "$HERMES" gateway install --start-on-login --if-missing --start-now || aviso "Hermes no pudo dejar el gateway arrancando solo; Weave.command lo arranca al abrirse."
tareas_trabajando() {  # cuántas tareas trabajan en el cliente de Weave; 0 si no está abierto
  { curl -fsS -m 5 "http://127.0.0.1:$PUERTO/api/tareas" 2>/dev/null || true; } | "$PY" -c 'import json, sys
try:
    print(sum(1 for t in json.load(sys.stdin) if t.get("trabajando") or t.get("estado") in ("preparando", "trabajando")))
except Exception:
    print(0)' 2>/dev/null || echo 0
}
# El plugin se carga al arrancar el gateway: hay que reiniciarlo, pero nunca con tareas trabajando.
if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s gateway restart (si no hay tareas trabajando)\n' "$HERMES"
else
  N="$(tareas_trabajando)"
  if [ "${N:-0}" -gt 0 ] 2>/dev/null; then aviso "Hay $N tarea(s) trabajando: no reinicio el gateway. Cuando acaben: hermes gateway restart"
  else "$HERMES" gateway restart || aviso "Reinicia el gateway cuando puedas: hermes gateway restart"; fi
fi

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
# Primero el gateway de Hermes (no hace nada si ya está en marcha): las tareas corren dentro de él.
"$HERMES" gateway ensure --timeout 30 >/dev/null 2>&1 || true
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
