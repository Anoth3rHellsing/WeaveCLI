#!/usr/bin/env bash
# Deja dist/Weave-$VERSION.zip para armar un instalador.
# Con ETIQUETA, el ZIP que publicó instalar/publicar.py en esa release (ya pasó su revisión de
# claves); sin ella, el del código que se está probando. Cada trabajo del flujo lo llama por su
# cuenta: así no dependen del almacén de artefactos de la cuenta, que puede estar lleno.
set -euo pipefail

: "${VERSION:?falta VERSION}"
dist="${DIST:-dist}"
mkdir -p "$dist"
if [ -n "${ETIQUETA:-}" ]; then
  gh release download "$ETIQUETA" --repo "$GITHUB_REPOSITORY" --pattern "Weave-$VERSION.zip" --dir "$dist" --clobber
else
  "${PYTHON:-python}" instalar/empaquetar.py --sin-modulos --salida "$dist/Weave-$VERSION.zip"
fi
test -s "$dist/Weave-$VERSION.zip"
echo "Paquete: $dist/Weave-$VERSION.zip"
