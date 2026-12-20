#!/usr/bin/env bash
# Deja dist/Weave-$VERSION.zip para armar un instalador.
# Con ETIQUETA, baja el ZIP que publicó instalar/publicar.py en esa release (ya pasó su revisión
# de claves); si la release se creó sin ese ZIP previo, lo arma con --sin-modulos y el trabajo
# debian lo adjunta a la release para que también entre en SHA256SUMS.txt.
# Sin ella, el del código que se está probando. Cada trabajo del flujo lo llama por su cuenta:
# así no dependen del almacén de artefactos de la cuenta, que puede estar lleno.
set -euo pipefail

: "${VERSION:?falta VERSION}"
dist="${DIST:-dist}"
mkdir -p "$dist"
zip_nombre="Weave-$VERSION.zip"
zip_ruta="$dist/$zip_nombre"

if [ -n "${ETIQUETA:-}" ]; then
  activos="$(gh release view "$ETIQUETA" --repo "$GITHUB_REPOSITORY" --json assets --jq '.assets[].name')"
  if printf '%s\n' "$activos" | tr -d '\r' | grep -Fx "$zip_nombre" >/dev/null; then
    gh release download "$ETIQUETA" --repo "$GITHUB_REPOSITORY" --pattern "$zip_nombre" --dir "$dist" --clobber
  else
    "${PYTHON:-python}" instalar/empaquetar.py --sin-modulos --salida "$zip_ruta"
    if [ "${GITHUB_JOB:-}" = "debian" ]; then
      gh release upload "$ETIQUETA" "$zip_ruta" --repo "$GITHUB_REPOSITORY"
    fi
  fi
else
  "${PYTHON:-python}" instalar/empaquetar.py --sin-modulos --salida "$zip_ruta"
fi
test -s "$zip_ruta"
echo "Paquete: $zip_ruta"
