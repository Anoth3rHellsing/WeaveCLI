#!/bin/bash
# Desinstalador de Weave para macOS (también sirve en Linux).
#
#   bash instalar/macos/desinstalar.sh                quita Weave de este equipo, preguntando antes
#   bash instalar/macos/desinstalar.sh --si           sin preguntas
#   bash instalar/macos/desinstalar.sh --simular      muestra lo que haría, sin tocar nada
#   bash instalar/macos/desinstalar.sh --con-gateway  además quita el arranque automático del gateway de Hermes
#   bash instalar/macos/desinstalar.sh --todo         además borra los datos de Weave (data/: registro de gasto,
#                                                     tareas, miniaturas, post mortem), sus registros y las skills del Workshop
#   bash instalar/macos/desinstalar.sh --forzar       aunque haya tareas trabajando (se cortan)
#
# Qué quita siempre: cierra el cliente y la ventana de Weave y quita el arranque al iniciar sesión,
# el atajo del Escritorio, el comando weave, el entorno de la ventana (pywebview), las copias de
# rescate, el plugin de Weave en Hermes y sus horarios (los jobs weave-* de `hermes cron`).
# Qué no toca nunca: Hermes ni tus claves (.env), tus proyectos y sus ramas, los módulos
# (Weave-modulos), las películas (Weave-peliculas) ni la carpeta con el código de Weave. Al
# terminar dice dónde queda cada cosa, por si quieres borrarla a mano.
#
# Escrito para el bash 3.2 que trae macOS.
set -uo pipefail

SI=0; SIMULAR=0; GATEWAY=0; TODO=0; FORZAR=0
for arg in "$@"; do
  case "$arg" in
    --si|-y) SI=1 ;;
    --simular|--dry-run) SIMULAR=1 ;;
    --con-gateway) GATEWAY=1 ;;
    --todo) TODO=1 ;;
    --forzar) FORZAR=1 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg (usa --si, --simular, --con-gateway, --todo, --forzar o --help)"; exit 2 ;;
  esac
done

AQUI="$(cd "$(dirname "$0")" && pwd)"
WEAVE_DIR="$(cd "$AQUI/../.." && pwd)"
DATOS="$WEAVE_DIR/data"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
BIN="$HOME/.local/bin"
CASA="$HOME/.weave"
PUERTO="${WEAVE_PUERTO:-8765}"
ETIQUETA="com.weave.panel"
# Solo para probar el desinstalador (tests): con esta variable no mira procesos, launchctl ni
# Hermes, que son del equipo de verdad. Solo las carpetas, que en el test son temporales.
SOLO_CARPETAS="${WEAVE_DESINSTALAR_SOLO_CARPETAS:-}"
FALLOS=0

paso() { printf '\n\033[1;35m==>\033[0m %s\n' "$*"; }
ok()   { printf '    \033[32mok\033[0m %s\n' "$*"; }
aviso(){ printf '    \033[33m!\033[0m %s\n' "$*"; }
falla(){ printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
hacer() {  # ejecuta, o solo lo muestra con --simular
  if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s\n' "$*"; return 0; fi
  if "$@" >/dev/null 2>&1; then ok "$*"; else FALLOS=$((FALLOS + 1)); aviso "no pude: $*"; fi
}
borrar() {  # borrar RUTA...: un enlace se quita él solo, sin entrar en lo enlazado (rm no sigue enlaces)
  local r
  for r in "$@"; do
    if [ -e "$r" ] || [ -L "$r" ]; then
      if [ "$SIMULAR" = 1 ]; then printf '    [simular] borrar %s\n' "$r"
      elif rm -rf "$r" 2>/dev/null; then ok "borrado $r"
      else FALLOS=$((FALLOS + 1)); aviso "no pude borrar $r (¿algo lo tiene abierto?)"; fi
    fi
  done
}
preguntar() {  # preguntar "texto" -> 0 si sí
  if [ "$SI" = 1 ]; then return 0; fi
  printf '    %s [s/N] ' "$1"; read -r r
  case "$r" in s|S|si|sí|Si|SI|y|Y|yes) return 0 ;; *) return 1 ;; esac
}
hay_tareas() {  # 0 si el cliente está abierto y tiene tareas trabajando
  local t
  t="$(curl -fsS -m 5 "http://127.0.0.1:$PUERTO/api/tareas" 2>/dev/null)" || return 1
  grep -Eq '"trabajando": ?true|"estado": ?"(preparando|trabajando)"' <<<"$t"
}

# ---------------------------------------------------------------- weave
paso "Weave"
SO="$(uname -s)"
# Solo para probar el desinstalador fuera de un Mac: con --simular, WEAVE_SO=Darwin recorre la rama de macOS.
if [ "$SIMULAR" = 1 ] && [ -n "${WEAVE_SO:-}" ]; then SO="$WEAVE_SO"; fi
[ -f "$WEAVE_DIR/weave/__init__.py" ] || falla "No encuentro Weave en $WEAVE_DIR (¿moviste desinstalar.sh fuera de su carpeta?)."
ok "Weave en $WEAVE_DIR"
if [ -z "$SOLO_CARPETAS" ] && hay_tareas; then
  if [ "$FORZAR" = 1 ]; then aviso "Hay tareas trabajando: se cortan (--forzar)."
  elif [ "$SIMULAR" = 1 ]; then aviso "Hay tareas trabajando: sin --forzar, el desinstalador se pararía aquí."
  else falla "Hay tareas trabajando: desinstalar las cortaría. Espera a que acaben o páralas y repite (o usa --forzar)."; fi
fi
[ "$TODO" = 1 ] && aviso "Con --todo también se borran los datos de Weave: $DATOS (registro de gasto, tareas, miniaturas y post mortem). No se puede deshacer."
if [ "$SIMULAR" = 0 ] && [ "$SI" = 0 ]; then
  [ -t 0 ] || falla "Sin nadie a quien preguntar no desinstalo nada: repite con --si."
  preguntar "¿Quitar Weave de este equipo?" || { echo "    No se cambió nada."; exit 0; }
  if [ "$TODO" = 1 ]; then
    printf '    Para borrar también los datos, escribe BORRAR: '; read -r r
    [ "$r" = "BORRAR" ] || { echo "    No se cambió nada."; exit 0; }
  fi
fi

# ---------------------------------------------------------------- arranque y procesos
paso "Cliente y ventana de Weave"
PLIST="$HOME/Library/LaunchAgents/$ETIQUETA.plist"
if [ -n "$SOLO_CARPETAS" ]; then ok "solo carpetas (prueba): no miro procesos, launchctl ni Hermes"
else
  # Primero lo que lo volvería a arrancar: el agente de inicio de sesión (KeepAlive).
  if [ "$SO" = Darwin ] && [ -f "$PLIST" ]; then
    if [ "$SIMULAR" = 1 ]; then printf '    [simular] launchctl bootout gui/%s/%s\n' "$(id -u)" "$ETIQUETA"
    else launchctl bootout "gui/$(id -u)/$ETIQUETA" 2>/dev/null; ok "agente de inicio de sesión $ETIQUETA parado"; fi
  fi
  # El guardián antes que el cliente: si el cliente muere solo, el guardián lo levanta otra vez.
  cerrar() {  # cerrar "qué es" "patrón de su línea de órdenes"
    if pgrep -f -- "$2" >/dev/null 2>&1; then
      if [ "$SIMULAR" = 1 ]; then printf '    [simular] cerrar %s\n' "$1"
      else pkill -f -- "$2" 2>/dev/null; ok "cerrado $1"; fi
    fi
  }
  cerrar "el guardián" "guardian\.py panel --puerto $PUERTO( |\$)"
  cerrar "el cliente" "-m weave panel( --puerto $PUERTO( |\$)|\$)"
  cerrar "la ventana" "-m weave app( --puerto $PUERTO( |\$)|\$)"
  [ "$SIMULAR" = 1 ] || sleep 1
fi
borrar "$PLIST"

# ---------------------------------------------------------------- atajo y comando
paso "Atajo y comando weave"
borrar "$HOME/Desktop/Weave.command"
if [ -f "$BIN/weave" ] && ! grep -q "Lanzador de Weave" "$BIN/weave" 2>/dev/null; then
  aviso "$BIN/weave no es el lanzador que pone Weave: no lo toco."
else
  borrar "$BIN/weave"
fi

# ---------------------------------------------------------------- carpeta de Weave en tu usuario
paso "Ventana y copias de rescate ($CASA)"
if [ "$TODO" = 1 ]; then
  borrar "$CASA" "$HOME/Library/Logs/weave-panel.log" "$HOME/Library/Logs/weave-app.log"
else
  # Los registros (panel.log) se quedan por si hace falta mirarlos; con --todo, también se van.
  borrar "$CASA/venv" "$CASA/webview" "$CASA/ventana.json" "$CASA/rescate"
  [ "$SIMULAR" = 1 ] || rmdir "$CASA" 2>/dev/null
fi
[ -e "$CASA" ] || ok "no queda nada en $CASA"

HERMES=""
if [ -z "$SOLO_CARPETAS" ]; then
  HERMES="$(command -v hermes 2>/dev/null || true)"
  [ -z "$HERMES" ] && [ -x "$BIN/hermes" ] && HERMES="$BIN/hermes"
fi

# ---------------------------------------------------------------- horarios
# Los jobs weave-* de `hermes cron` (los de Instructions/horarios.yaml) los corre Hermes, no Weave:
# si se quedan, siguen llamando a modelos y gastando saldo con Weave ya quitado.
paso "Horarios de Weave en Hermes (hermes cron)"
HORARIOS="$(grep -oE '"name": *"weave-[A-Za-z0-9_.-]+"' "$HERMES_HOME/cron/jobs.json" 2>/dev/null | sed -E 's/.*"(weave-[^"]+)"$/\1/' | sort -u)"
if [ -z "$HORARIOS" ]; then ok "no hay horarios weave-* en Hermes"
else
  for h in $HORARIOS; do
    if [ "$SIMULAR" = 1 ]; then printf '    [simular] hermes cron remove %s\n' "$h"
    elif [ -z "$HERMES" ]; then FALLOS=$((FALLOS + 1)); aviso "El horario $h sigue en Hermes y no encuentro hermes para quitarlo: hermes cron remove $h"
    else hacer "$HERMES" cron remove "$h"; fi
  done
  echo "    Para volver a tenerlos tras reinstalar: weave horarios --aplicar"
fi

# ---------------------------------------------------------------- plugin
paso "Plugin de Weave en Hermes"
ENLACE="$HERMES_HOME/plugins/weave-registro"
PLUGIN_QUITADO=0
if [ -L "$ENLACE" ]; then
  [ -n "$HERMES" ] && hacer "$HERMES" plugins disable weave-registro
  borrar "$ENLACE"   # solo el enlace: el código del plugin sigue en la carpeta de Weave
  PLUGIN_QUITADO=1
elif [ -e "$ENLACE" ]; then aviso "$ENLACE es una carpeta de verdad, no el enlace que pone Weave: no la toco."
else ok "el plugin no estaba enlazado"; fi
if [ -n "$HERMES" ]; then
  if [ "$PLUGIN_QUITADO" = 1 ]; then
    # El gateway en marcha tiene el plugin cargado y seguiría apuntando gasto en data/weave.db.
    if [ "$SIMULAR" = 1 ]; then printf '    [simular] %s gateway restart (si está en marcha, para que suelte el plugin)\n' "$HERMES"
    elif "$HERMES" gateway status 2>&1 | grep -q 'is running'; then hacer "$HERMES" gateway restart; fi
  fi
  [ "$GATEWAY" = 1 ] && hacer "$HERMES" gateway uninstall
fi

# ---------------------------------------------------------------- datos (solo con --todo)
SKILLS="$HERMES_HOME/skills/workshop"
if [ "$TODO" = 1 ]; then
  paso "Datos de Weave (--todo)"
  borrar "$DATOS"
  borrar "$SKILLS"   # las skills que Weave instaló desde el Workshop; las tuyas, en otras carpetas, no se tocan
fi

# ---------------------------------------------------------------- lo que queda
paso "Listo"
if [ "$SIMULAR" = 1 ]; then echo "    (simulación: no se cambió nada)"
elif [ "$FALLOS" -gt 0 ]; then aviso "Weave quitado, salvo $FALLOS cosa(s) de arriba. Cierra lo que las tenga abiertas y repite: lo ya quitado no molesta."
else echo "    Weave quitado de este equipo."; fi
echo "    Lo que no se toca, por si quieres borrarlo a mano:"
echo "      código de Weave ........ $WEAVE_DIR"
if [ "$TODO" = 0 ]; then
  [ -e "$DATOS" ] && echo "      tus datos .............. $DATOS   (con --todo se borran)"
  [ -e "$SKILLS" ] && echo "      skills del Workshop .... $SKILLS   (con --todo se borran)"
  [ -e "$CASA" ] && echo "      registros del cliente .. $CASA"
fi
MODULOS="${WEAVE_MODULOS:-$(dirname "$WEAVE_DIR")/Weave-modulos}"
PELICULAS="${WEAVE_CINE:-$(dirname "$WEAVE_DIR")/Weave-peliculas}"
[ -e "$MODULOS" ] && echo "      módulos ................ $MODULOS"
[ -e "$PELICULAS" ] && echo "      películas .............. $PELICULAS"
echo "      ramas de las tareas .... la carpeta .weave-ramas que hay junto a cada proyecto"
echo "      Hermes y tus claves .... $HERMES_HOME"
# El paquete del sistema (.deb o Arch) trae un comando weave que vuelve a instalar Weave al usarlo.
[ -d /usr/share/weave-cli ] && echo "    Queda el paquete del sistema weave-cli; para quitarlo: sudo apt remove weave-cli  (en Arch: sudo pacman -R weave-cli)"
[ "$GATEWAY" = 0 ] && echo "    El gateway de Hermes sigue arrancando solo; para quitarlo: bash $AQUI/desinstalar.sh --con-gateway"
echo "    Para volver a instalarlo: bash $AQUI/instalar.sh"
[ "$FALLOS" -gt 0 ] && [ "$SIMULAR" = 0 ] && exit 1
exit 0
