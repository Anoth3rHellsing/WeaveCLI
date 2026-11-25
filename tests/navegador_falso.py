"""Navegador de mentira para las capturas: deja un PNG mínimo donde diga --screenshot.

Guarda también la URL y el tamaño que le pidieron, para comprobarlos.
"""

import base64
import sys
from pathlib import Path

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
args = sys.argv[1:]
salida = next(a.split("=", 1)[1] for a in args if a.startswith("--screenshot="))
tamano = next(a.split("=", 1)[1] for a in args if a.startswith("--window-size="))
Path(salida).write_bytes(PNG)
Path(salida).with_suffix(".txt").write_text(f"{args[-1]}\n{tamano}\n", encoding="utf-8")
