"""Tests de Weave.

Seguridad: los tests crean repos en la carpeta temporal del sistema. Si alguna
carpeta por encima es un repo git (pasa: la carpeta personal del usuario lo es),
git lo encontraría y los tests podrían operar sobre él. GIT_CEILING_DIRECTORIES
impide que git suba más allá de la carpeta temporal.

El catálogo de modelos de este equipo (data/catalogo, bajado de la red) tampoco entra en los
tests: sin base propia, miran una carpeta vacía.
"""

import os
import tempfile

os.environ["GIT_CEILING_DIRECTORIES"] = os.path.dirname(os.path.abspath(tempfile.gettempdir()))
os.environ["WEAVE_CATALOGO"] = tempfile.mkdtemp(prefix="weave-catalogo-vacio-")
