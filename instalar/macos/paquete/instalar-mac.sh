#!/bin/bash
# Instala Weave en macOS desde un paquete para compartir (también sirve en Linux).
#
#   bash instalar-mac.sh                 copia Weave a ~/Weave e instala, preguntando
#   bash instalar-mac.sh --destino DIR   otra carpeta (los módulos van al lado, en DIR-modulos)
#   bash instalar-mac.sh --simular       enseña lo que haría, sin tocar nada
#   bash instalar-mac.sh --si            contesta "sí" a todo
#
# Qué hace: copia las carpetas Weave y Weave-modulos del paquete a su sitio definitivo y llama
# al instalador de Weave (Python, Hermes, plugin, gateway, comando weave y atajo del Escritorio).
# Al final abre el archivo de claves de Hermes para que pongas las tuyas. El paquete no trae
# ninguna clave.
#
# Escrito para el bash 3.2 que trae macOS.
set -euo pipefail

SI=0
SIMULAR=0
DESTINO="$HOME/Weave"
while [ $# -gt 0 ]; do
  case "$1" in
    --si|-y) SI=1 ;;
    --simular|--dry-run) SIMULAR=1 ;;
    --destino) shift; [ $# -gt 0 ] || { echo "Falta la carpeta después de --destino"; exit 2; }; DESTINO="$1" ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $1 (usa --destino DIR, --si, --simular o --help)"; exit 2 ;;
  esac
  shift
done

AQUI="$(cd "$(dirname "$0")" && pwd)"
ORIGEN="$AQUI/Weave"
ORIGEN_MOD="$AQUI/Weave-modulos"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

paso() { printf '\n\033[1;35m==>\033[0m %s\n' "$*"; }
ok()   { printf '    \033[32mok\033[0m %s\n' "$*"; }
aviso(){ printf '    \033[33m!\033[0m %s\n' "$*"; }
falla(){ printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
preguntar() {
  if [ "$SI" = 1 ]; then return 0; fi
  if [ ! -t 0 ]; then return 1; fi
  printf '    %s [s/N] ' "$1"; read -r r
  case "$r" in s|S|si|sí|Si|SI|y|Y|yes) return 0 ;; *) return 1 ;; esac
}
vacia() { [ ! -e "$1" ] || [ -z "$(ls -A "$1" 2>/dev/null)" ]; }
copiar() {  # copiar ORIGEN DESTINO
  if [ "$SIMULAR" = 1 ]; then printf '    [simular] copiar %s -> %s\n' "$1" "$2"; return 0; fi
  mkdir -p "$2"
  cp -R "$1/." "$2/"
  # Lo que sale de un ZIP descargado lleva la marca de cuarentena de macOS: fuera, o Gatekeeper
  # se queja al abrir el atajo.
  if command -v xattr >/dev/null 2>&1; then xattr -dr com.apple.quarantine "$2" 2>/dev/null || true; fi
}

# ---------------------------------------------------------------- paquete
paso "Paquete"
[ -f "$ORIGEN/weave/__init__.py" ] || falla "No encuentro la carpeta Weave junto a este instalador. Descomprime el ZIP entero y ejecútalo desde la carpeta descomprimida."
ok "paquete en $AQUI"
case "$DESTINO" in /*) ;; *) DESTINO="$PWD/$DESTINO" ;; esac
DESTINO="${DESTINO%/}"
DESTINO_MOD="$(dirname "$DESTINO")/Weave-modulos"
if [ -z "$DESTINO" ] || [ "$DESTINO" = "$HOME" ]; then falla "Elige una carpeta para Weave, no la raíz ni tu carpeta personal."; fi
case "$DESTINO/" in "$AQUI"/*) falla "El destino no puede estar dentro del paquete descomprimido: esa carpeta la puedes borrar después." ;; esac

# ---------------------------------------------------------------- copia
paso "Copia"
if [ -f "$DESTINO/weave/__init__.py" ]; then
  aviso "Ya hay un Weave en $DESTINO: no copio encima (podrías tener mejoras tuyas). Sigo con su instalador."
elif ! vacia "$DESTINO"; then
  falla "$DESTINO ya existe y no es Weave. Elige otra carpeta: bash instalar-mac.sh --destino ~/otra/Weave"
else
  copiar "$ORIGEN" "$DESTINO"
  ok "Weave en $DESTINO"
fi
if [ ! -d "$ORIGEN_MOD" ]; then ok "el paquete no trae módulos"
elif [ -f "$DESTINO_MOD/.weave-modulos" ]; then aviso "Ya hay módulos en $DESTINO_MOD: no copio encima."
elif ! vacia "$DESTINO_MOD"; then aviso "$DESTINO_MOD ya existe y no es la carpeta de módulos de Weave: no copio los módulos."
else
  copiar "$ORIGEN_MOD" "$DESTINO_MOD"
  ok "módulos en $DESTINO_MOD"
fi

# ---------------------------------------------------------------- instalador de Weave
paso "Instalador de Weave"
# En simulación no se copió nada: se simula con el instalador que viene en el paquete.
BASE="$DESTINO"
if [ "$SIMULAR" = 1 ] && [ ! -f "$DESTINO/instalar/macos/instalar.sh" ]; then BASE="$ORIGEN"; fi
set -- --preparar-repos
[ "$SI" = 1 ] && set -- "$@" --si
[ "$SIMULAR" = 1 ] && set -- "$@" --simular
bash "$BASE/instalar/macos/instalar.sh" "$@" || falla "El instalador de Weave no terminó bien. Corrige lo que diga arriba y repite: lo que ya quedó hecho no se repite."

# ---------------------------------------------------------------- claves
paso "Tus claves"
ENVF="$HERMES_HOME/.env"
tiene_clave() { [ -f "$ENVF" ] && grep -q '^ANTHROPIC_API_KEY=.' "$ENVF" 2>/dev/null; }
if tiene_clave; then ok "ANTHROPIC_API_KEY ya está en $ENVF"
elif [ "$SIMULAR" = 1 ]; then printf '    [simular] abrir %s para que pongas tus claves\n' "$ENVF"
else
  if [ ! -f "$ENVF" ]; then
    mkdir -p "$HERMES_HOME"
    ( umask 077; cat >"$ENVF" <<'EOF'
# Claves de Hermes Agent. Este archivo es solo tuyo: no lo compartas ni lo subas a ningún sitio.
# Quita el # de la línea, pega tu clave después del = y guarda.
# Anthropic (Claude): https://console.anthropic.com  ->  API keys
# ANTHROPIC_API_KEY=
# DeepSeek (opcional, más barato): https://platform.deepseek.com  ->  API keys
# DEEPSEEK_API_KEY=
# Google Gemini (opcional): https://aistudio.google.com/apikey
# GEMINI_API_KEY=
EOF
    )
  fi
  aviso "Weave usa TUS claves de API (cada tarea gasta de tu saldo). Van en $ENVF"
  if preguntar "¿Abro ese archivo en un editor de texto para que las pongas ahora?"; then
    if command -v open >/dev/null 2>&1; then open -e "$ENVF"; else "${EDITOR:-nano}" "$ENVF"; fi
    if [ -t 0 ]; then printf '    Cuando hayas guardado y cerrado el editor, pulsa Intro '; read -r _; fi
    if tiene_clave; then
      ok "clave guardada"
      HERMES="$(command -v hermes 2>/dev/null || echo "$HOME/.local/bin/hermes")"
      if "$HERMES" gateway restart >/dev/null 2>&1; then ok "gateway de Hermes reiniciado para que las lea"; fi
    else aviso "Sigue sin ANTHROPIC_API_KEY. Cuando la pongas: hermes gateway restart"; fi
  else aviso "Cuando las pongas: hermes gateway restart"; fi
fi

paso "Listo"
echo "    Weave está en $DESTINO. Ábrelo con doble clic en Weave.command (Escritorio) o con: weave app"
echo "    La carpeta descomprimida del paquete ya no hace falta: puedes borrarla."
echo "    Los módulos con backend (como el Laboratorio MT5) piden tu visto bueno la primera vez:"
echo "    en su pestaña, «revisar backend» y «aprobar»."
echo "    Desinstalar: bash $DESTINO/instalar/macos/desinstalar.sh"
if [ "$SIMULAR" = 1 ]; then echo "    (simulación: no se cambió nada)"; fi
exit 0
