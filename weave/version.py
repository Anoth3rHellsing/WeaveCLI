"""La versión de Weave y de dónde salen sus actualizaciones y su tienda.

Cada release es una etiqueta `vX.Y.Z` en el repositorio de GitHub (la crea
`instalar/publicar.py`). `WEAVE_REPO` y `WEAVE_WORKSHOP` cambian los repositorios:
valen `dueño/nombre`, una URL https de GitHub o, para pruebas, una carpeta local.
"""

import os

VERSION = "0.2.0"
REPO = os.environ.get("WEAVE_REPO") or "Anoth3rHellsing/WeaveCLI"
WORKSHOP = os.environ.get("WEAVE_WORKSHOP") or "Anoth3rHellsing/WeaveWorkshop"
