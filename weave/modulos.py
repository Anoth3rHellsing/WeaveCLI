"""Módulos de Weave: pestañas que programan los propios agentes, sin reiniciar nada.

Viven en un proyecto aparte (por defecto `Weave-modulos`, junto a la carpeta de
Weave; `WEAVE_MODULOS` lo cambia) con una carpeta por módulo. Se piden como
cualquier tarea: rama, tests obligatorios, revisión y fusión. Al fusionarse,
la pestaña aparece sola: el panel vigila la firma de los archivos.

Cada módulo:
- `modulo.json`: nombre, descripción, icono y si tiene backend;
- `index.html`: la pestaña, servida desde otro origen (otro puerto) en un iframe:
  no puede tocar el panel ni llamar a la API de Weave por su cuenta. Lo que
  necesita lo pide por `window.weave` (puente con postMessage): lectura de
  tareas, gasto y proyectos, sus propios datos y su backend;
- `backend.py` (opcional): `manejar(peticion)`. Corre dentro del cliente con
  los permisos del usuario, así que **solo corre si el usuario aprobó ese
  contenido exacto** (hash). Cada cambio pide aprobarlo otra vez. Se recarga
  en caliente cuando cambia.
"""

import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from weave import ramas as _ramas
from weave import salud as _salud

RAIZ = Path(__file__).resolve().parent.parent
RUTA_DEFECTO = Path(os.environ.get("WEAVE_MODULOS") or (RAIZ.parent / "Weave-modulos"))
DATOS_DEFECTO = RAIZ / "data" / "modulos"
MARCA = ".weave-modulos"
ID_VALIDO = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_DATOS = 1_000_000
MAX_ARCHIVOS_FIRMA = 2000
IGNORAR = {".git", "__pycache__", "node_modules", ".weave-ramas"}
COMANDO_TESTS = "python correr_tests.py"


class ErrorModulo(ValueError):
    pass


def id_test(mid):
    return "test_" + mid.replace("-", "_") + ".py"


CONTRATO = """# Módulos de Weave

Cada carpeta de aquí es una pestaña de Weave. La programan los agentes en una
rama; cuando el usuario la fusiona, la pestaña aparece sin reiniciar nada.

## Qué lleva un módulo

Carpeta `<id>/` (minúsculas, números y guiones; hasta 40 caracteres):

| Archivo | Para qué |
|---|---|
| `modulo.json` | `{"nombre": "Gasto semanal", "descripcion": "…", "icono": "≈", "backend": false}` |
| `index.html` | La pestaña. HTML, CSS y JS propios: nada cargado de internet. Puede usar más archivos de su carpeta con rutas relativas. |
| `backend.py` | Opcional, solo si `"backend": true`. Librería estándar de Python. |
| `tests/test_<id con _>.py` | Obligatorio. `unittest`. Sin `__init__.py` en `tests/`. |

## La pestaña

Se carga en un iframe aislado, en otro origen: no ve el panel ni llama a la API
de Weave directamente. Weave le inyecta `window.weave`:

```js
const tareas = await weave.api('/api/tareas');         // solo lectura, ver abajo
const yo = await weave.datos.leer();                    // sus datos (JSON) o null
await weave.datos.guardar({filtros: ['opus']});         // hasta 1 MB
const r = await weave.backend('GET', '/resumen?dias=7'); // su backend.py
```

`weave.api` admite solo estas rutas GET:

| Ruta | Qué devuelve |
|---|---|
| `/api/tareas` | Las tareas: id, titulo, estado, modelo, esfuerzo, proyecto, coste_usd, tokens… |
| `/api/tareas/<id>` y `/api/tareas/<id>/eventos` | Una tarea y su historial (mensajes, herramientas, tests). |
| `/api/proyectos` | Los proyectos dados de alta. |
| `/api/gasto?dias=7` | Gasto por día (hora local), proyecto y modelo: `{"dias", "total", "filas": [{"dia", "proyecto", "proveedor", "modelo", "llamadas", "tokens_entrada", "tokens_salida", "coste_usd", "sin_precio"}]}`. |
| `/api/resumen` | Gasto de hoy por proyecto y modelo, total de la semana, saldo, informe sombra y gasto por proyecto. |
| `/api/modelos` | Modelos y esfuerzos disponibles. |

No puede lanzar tareas, fusionar ni gastar. **Todo coste es una estimación**
(precios de `precios.yaml`): muéstralo siempre con la etiqueta «est.» o «estimación».

`console.log` y los errores salen en la consola de Weave. `localStorage` funciona,
pero lo comparten todos los módulos: para datos propios, `weave.datos`.

Estilo: fondo oscuro, letra monoespaciada y la paleta del panel
(`--bg #07050c`, texto `#dad4ea`, tenue `#8a81a6`, acento `#bca0ff`,
profundo `#3e1a72`). Que funcione de 360 px a pantalla completa.

## El backend

```python
def manejar(peticion):
    # peticion = {"metodo": "GET", "ruta": "/resumen", "consulta": {"dias": "7"},
    #             "cuerpo": None, "datos_dir": "<carpeta propia para archivos>"}
    return {"ok": True}          # o (codigo, objeto)
```

Corre dentro del cliente de Weave con los permisos del usuario. Por eso **no corre
hasta que el usuario lo aprueba**, y cada cambio de `backend.py` vuelve a pedir
aprobación. Nada de red salvo que la especificación lo pida; nada de borrar ni
escribir fuera de `datos_dir`.

Tamaños: el cuerpo de una llamada a `weave.backend` es JSON de **hasta 8 MB**. Los
archivos se mandan en base64 (que ocupa un tercio más): súbelos por trozos de 4 MB
como mucho, una llamada por trozo. Una petición mayor se rechaza con un error 400
que dice el tamaño y el máximo.

Tiempos: la pestaña espera una llamada a `weave.backend` **hasta 15 minutos** (el
resto del puente, 60 s). Si una operación tarda, apaga su botón mientras corre para
que no se lance dos veces. Varias llamadas pueden correr a la vez: con SQLite, no
escribas al abrir en cada petición (el esquema, una vez) y pon `timeout` al conectar,
o lo demás falla con «database is locked» mientras dura una escritura larga.

## Tests

`python correr_tests.py` corre `tests/` (el contrato) y los `tests/` de cada
módulo. Para probar el backend desde un test:

```python
import importlib.util, pathlib, unittest
AQUI = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("backend_mi_modulo", AQUI / "backend.py")
backend = importlib.util.module_from_spec(spec); spec.loader.exec_module(backend)
```

Prueba también lo que se pueda de la pestaña: que `index.html` exista y no cargue
nada de internet, y la lógica que pongas en archivos `.js` aparte si es fácil
comprobarla desde Python (por ejemplo, datos de ejemplo en JSON).
"""

CORRER_TESTS = '''"""Corre los tests: tests/ (el contrato de los módulos) y <módulo>/tests/ de cada uno.

Los tests de un módulo instalado desde el Workshop NO se corren: son código de otra persona, y
correrlos sería ejecutarlo sin que nadie lo haya aprobado. Sus ids están en .workshop-instalados
(uno por línea); si haces tuyo un módulo, quita su id de ahí."""
import sys
import unittest
from pathlib import Path

raiz = Path(__file__).resolve().parent
try:
    ajenos = set((raiz / ".workshop-instalados").read_text(encoding="utf-8").split())
except OSError:
    ajenos = set()
cargador = unittest.TestLoader()
suite = unittest.TestSuite()
suite.addTests(cargador.discover(str(raiz / "tests"), top_level_dir=str(raiz)))
for d in sorted(raiz.iterdir()):
    if (d / "modulo.json").is_file() and (d / "tests").is_dir():
        if d.name in ajenos:
            print(f"{d.name}: es del Workshop; sus tests no se corren.")
            continue
        suite.addTests(cargador.discover(str(d / "tests"), top_level_dir=str(d / "tests")))
r = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(0 if r.wasSuccessful() else 1)
'''

# La versión anterior de correr_tests.py, tal como se generó: si el proyecto aún la tiene sin tocar,
# se cambia por la nueva (corría los tests de los módulos del Workshop sin aprobación de nadie).
CORRER_TESTS_ANTERIOR = '"""Corre los tests: tests/ (el contrato de los módulos) y <módulo>/tests/ de cada uno."""\nimport sys\nimport unittest\nfrom pathlib import Path\n\nraiz = Path(__file__).resolve().parent\ncargador = unittest.TestLoader()\nsuite = unittest.TestSuite()\nsuite.addTests(cargador.discover(str(raiz / "tests"), top_level_dir=str(raiz)))\nfor d in sorted(raiz.iterdir()):\n    if (d / "modulo.json").is_file() and (d / "tests").is_dir():\n        suite.addTests(cargador.discover(str(d / "tests"), top_level_dir=str(d / "tests")))\nr = unittest.TextTestRunner(verbosity=1).run(suite)\nsys.exit(0 if r.wasSuccessful() else 1)\n'
INSTALADOS_WORKSHOP = ".workshop-instalados"
# ids que no puede llevar un módulo: pisarían archivos del proyecto de módulos o del almacén interno
IDS_RESERVADOS = {"tests", "data", "datos", "archivos", "aprobados", "congelados", "caidas"}

# Las cuatro secciones sin las que Weave no funciona: no se pueden desinstalar.
VITALES = {
    "chat": {"nombre": "Chat", "icono": "◆", "descripcion": "Chat de solo texto con un modelo de bajo coste."},
    "code": {"nombre": "Code", "icono": "◆", "descripcion": "Tareas en ramas de tus proyectos, con tests y tu merge."},
    "upgrades": {"nombre": "Upgrades", "icono": "◆", "descripcion": "Mejoras de Weave: núcleo, módulos, workshop y salud."},
    "ajustes": {"nombre": "Ajustes", "icono": "◆", "descripcion": "Modelos, orquestador, proveedores, catálogo e interfaz."},
}
# Módulos integrados: vienen con Weave (su código vive en weave/, no en el proyecto de módulos),
# están instalados de fábrica y se pueden desinstalar y volver a instalar. Desinstalar uno lo
# apaga (pestaña, API y lo que haga por detrás); no borra nada de lo que el usuario hizo con él.
INTEGRADOS = {
    "cine": {"nombre": "Cine", "icono": "◉",
             "descripcion": "Películas con la skill sumi-e-canvas-film: tiquete de producción, filmoteca y estudio."},
}
# Ninguna carpeta del proyecto de módulos puede llamarse como una sección de Weave.
IDS_RESERVADOS |= set(VITALES) | set(INTEGRADOS)
DESINSTALADOS = "desinstalados.json"
AUTOR = "Weave <weave@localhost>"


TEST_CONTRATO = r'''"""El contrato de los módulos (README.md): lo comprueba cada rama antes de fusionarse."""
import ast
import json
import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def modulos():
    return [d for d in sorted(RAIZ.iterdir()) if (d / "modulo.json").is_file()]


class TestContrato(unittest.TestCase):
    def test_cada_modulo_cumple(self):
        for d in modulos():
            with self.subTest(modulo=d.name):
                self.assertRegex(d.name, ID)
                m = json.loads((d / "modulo.json").read_text(encoding="utf-8"))
                self.assertIsInstance(m.get("nombre"), str)
                self.assertTrue(0 < len(m["nombre"]) <= 40)
                self.assertTrue((d / "index.html").is_file(), "falta index.html")
                prueba = d / "tests" / ("test_" + d.name.replace("-", "_") + ".py")
                self.assertTrue(prueba.is_file(), f"faltan sus tests: {prueba.relative_to(RAIZ)}")
                self.assertFalse((d / "tests" / "__init__.py").exists(), "tests/ va sin __init__.py")
                if m.get("backend"):
                    arbol = ast.parse((d / "backend.py").read_text(encoding="utf-8"))
                    nombres = {n.name for n in arbol.body if isinstance(n, ast.FunctionDef)}
                    self.assertIn("manejar", nombres, "backend.py necesita manejar(peticion)")

    def test_nada_de_internet_en_las_pestanas(self):
        for d in modulos():
            html = (d / "index.html").read_text(encoding="utf-8", errors="replace")
            with self.subTest(modulo=d.name):
                self.assertNotRegex(html, r"""<(script|link|img|iframe|audio|video|source)\b[^>]*\b(src|href)\s*=\s*["']?(https?:)?//""")
                self.assertNotRegex(html, r"""@import\s+(url\()?["']?(https?:)?//""")


if __name__ == "__main__":
    unittest.main()
'''

GITIGNORE = "__pycache__/\n*.pyc\n"


def hash_archivo(ruta):
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()


MAX_OTROS_PY = 200


def otros_py(carpeta):
    """[(ruta relativa, Path)] de los .py del módulo que no son backend.py (ni sus tests): lo que
    el backend puede importar. Entran en la aprobación igual que backend.py."""
    carpeta = Path(carpeta)
    out = []
    for p in sorted(carpeta.rglob("*.py")):
        rel = p.relative_to(carpeta)
        if rel.as_posix() == "backend.py" or rel.parts[0] == "tests" or any(x in IGNORAR or x.startswith(".") for x in rel.parts):
            continue
        if p.is_file() and not p.is_symlink():
            out.append((rel.as_posix(), p))
        if len(out) >= MAX_OTROS_PY:
            break
    return out


def hash_backend(carpeta, codigo=None):
    """Lo que el usuario aprueba: backend.py y, si los hay, los demás .py del módulo. Con solo
    backend.py es el sha256 de ese archivo (las aprobaciones de antes siguen valiendo)."""
    carpeta = Path(carpeta)
    codigo = (carpeta / "backend.py").read_bytes() if codigo is None else codigo
    h = hashlib.sha256(codigo).hexdigest()
    otros = otros_py(carpeta)
    if not otros:
        return h
    total = hashlib.sha256(h.encode("ascii"))
    for rel, p in otros:
        total.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return total.hexdigest()


def leer_manifiesto(carpeta):
    """(manifiesto normalizado, error o None)."""
    carpeta = Path(carpeta)
    try:
        m = json.loads((carpeta / "modulo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"modulo.json no se puede leer: {e}"
    if not isinstance(m, dict):
        return None, "modulo.json no es un objeto"
    nombre = m.get("nombre")
    if not isinstance(nombre, str) or not nombre.strip():
        return None, "a modulo.json le falta el nombre"
    icono = m.get("icono") if isinstance(m.get("icono"), str) and m.get("icono").strip() else "◇"
    limpio = {
        "nombre": nombre.strip()[:40],
        "descripcion": str(m.get("descripcion") or "")[:300],
        "icono": icono.strip()[:2],
        "backend": m.get("backend") is True,
    }
    if not (carpeta / "index.html").is_file():
        return limpio, "falta index.html"
    if limpio["backend"] and not (carpeta / "backend.py").is_file():
        return limpio, "dice que tiene backend pero falta backend.py"
    return limpio, None


def firma_carpeta(carpeta, maximo=MAX_ARCHIVOS_FIRMA):
    """Cambia cuando cambia (o aparece o desaparece) cualquier archivo de la carpeta."""
    h = hashlib.sha1()
    n = 0
    for raiz, dirs, archivos in os.walk(carpeta):
        dirs[:] = sorted(d for d in dirs if d not in IGNORAR)
        for a in sorted(archivos):
            p = os.path.join(raiz, a)
            try:
                st = os.stat(p)
            except OSError:
                continue
            h.update(f"{os.path.relpath(p, carpeta)}|{st.st_mtime_ns}|{st.st_size}\n".encode())
            n += 1
            if n >= maximo:
                return h.hexdigest()[:16]
    return h.hexdigest()[:16]


class Modulos:
    """Los módulos de una carpeta (la principal o la de una rama) y lo que Weave guarda de ellos."""

    _cache = {}  # ruta de backend.py -> (hash, módulo cargado): compartido por todo el proceso
    _cerrojo = threading.Lock()
    _cerrojo_datos = threading.Lock()

    def __init__(self, ruta=None, datos=None):
        self.ruta = Path(ruta or RUTA_DEFECTO)
        self.datos = Path(datos or DATOS_DEFECTO)

    # ---------- el proyecto ----------
    def preparado(self):
        return (self.ruta / MARCA).is_file() and (self.ruta / ".git").exists()

    def preparar(self, identidad=None):
        """Crea el proyecto de módulos (carpeta, contrato, tests, git). Solo lo que falte."""
        r = self.ruta
        if r.exists() and any(r.iterdir()) and not (r / MARCA).exists():
            raise ErrorModulo(f"{r} ya existe y no es la carpeta de módulos de Weave.")
        r.mkdir(parents=True, exist_ok=True)
        for rel, texto in ((MARCA, "Carpeta de módulos de Weave. El contrato está en README.md.\n"),
                           ("README.md", CONTRATO), ("correr_tests.py", CORRER_TESTS),
                           ("tests/__init__.py", ""), ("tests/test_contrato.py", TEST_CONTRATO),
                           (".gitignore", GITIGNORE)):
            p = r / rel
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(texto, encoding="utf-8", newline="\n")
        self.poner_al_dia()
        raiz, pasos = _ramas.preparar_repo(r, crear=True, identidad=identidad)
        return Path(raiz), pasos

    def poner_al_dia(self):
        """Cambia el correr_tests.py generado por una versión anterior, si nadie lo tocó. True si lo cambió."""
        p = self.ruta / "correr_tests.py"
        try:
            if p.read_text(encoding="utf-8").replace("\r\n", "\n") != CORRER_TESTS_ANTERIOR:
                return False
            p.write_text(CORRER_TESTS, encoding="utf-8", newline="\n")
        except OSError:
            return False
        return True

    # ---------- listar ----------
    def listar(self, base=None):
        base = Path(base or self.ruta)
        if not base.is_dir():
            return []
        out = []
        for d in sorted(base.iterdir(), key=lambda x: x.name):
            if not d.is_dir() or not (d / "modulo.json").is_file():
                continue
            if not ID_VALIDO.match(d.name) or d.name in IDS_RESERVADOS:
                out.append({"id": d.name, "error": "nombre de carpeta no válido o reservado"})
                continue
            m, error = leer_manifiesto(d)
            item = {"id": d.name, "firma": firma_carpeta(d), "error": error}
            item.update(m or {"nombre": d.name, "descripcion": "", "icono": "◇", "backend": False})
            item["backend_estado"] = self.estado_backend(d.name, base) if item["backend"] else "no"
            item["congelado"] = _salud.congelado(self.datos, d.name) if item["backend"] else None
            out.append(item)
        return out

    def firma(self, base=None):
        return hashlib.sha1(json.dumps([(m["id"], m.get("firma"), m.get("backend_estado"))
                                        for m in self.listar(base)]).encode()).hexdigest()[:16]

    def _validar_id(self, mid):
        if not ID_VALIDO.match(mid or "") or mid in IDS_RESERVADOS:
            raise ErrorModulo("Nombre de módulo no válido o reservado.")

    def carpeta(self, mid, base=None):
        self._validar_id(mid)
        d = Path(base or self.ruta) / mid
        if not (d / "modulo.json").is_file():
            raise ErrorModulo(f"No existe el módulo «{mid}».")
        return d

    def archivo(self, mid, rel, base=None):
        """Un archivo dentro de la carpeta del módulo, o None. Nunca fuera de ella."""
        d = self.carpeta(mid, base).resolve()
        rel = (rel or "").replace("\\", "/").lstrip("/") or "index.html"
        p = (d / rel).resolve()
        if p.is_dir():
            p = (p / "index.html").resolve()
        if p != d and d not in p.parents:
            return None
        rel_real = p.relative_to(d)
        if any(parte in IGNORAR or parte.startswith(".") for parte in rel_real.parts) or _ramas._SECRETO.search(rel_real.as_posix()):
            return None
        return p if p.is_file() else None

    # ---------- instalar y desinstalar ----------
    def desinstalados(self):
        """Los módulos integrados que el usuario desinstaló (de fábrica, ninguno)."""
        try:
            v = json.loads((self.datos / DESINSTALADOS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
        return {x for x in v if x in INTEGRADOS} if isinstance(v, list) else set()

    def _guardar_desinstalados(self, ids):
        self.datos.mkdir(parents=True, exist_ok=True)
        (self.datos / DESINSTALADOS).write_text(json.dumps(sorted(ids)), encoding="utf-8")

    def integrado_instalado(self, mid):
        return mid in INTEGRADOS and mid not in self.desinstalados()

    def integrados(self):
        fuera = self.desinstalados()
        return [dict(info, id=mid, instalado=mid not in fuera) for mid, info in INTEGRADOS.items()]

    def instalar_integrado(self, mid):
        if mid not in INTEGRADOS:
            raise ErrorModulo(f"«{mid}» no es un módulo integrado de Weave.")
        self._guardar_desinstalados(self.desinstalados() - {mid})

    def desinstalar(self, mid, autor=AUTOR):
        """Desinstala un módulo. Un vital (chat, code, upgrades, ajustes), nunca. Un integrado se
        apaga. Uno del proyecto de módulos se quita de `main` con un commit: su código queda en el
        historial de git (antes se guarda lo que tuviera sin guardar) y sus datos no se tocan."""
        if mid in VITALES:
            raise ErrorModulo(f"«{VITALES[mid]['nombre']}» es vital para Weave: no se puede desinstalar.")
        if mid in INTEGRADOS:
            self._guardar_desinstalados(self.desinstalados() | {mid})
            return {"id": mid, "nombre": INTEGRADOS[mid]["nombre"], "integrado": True}
        d = self.carpeta(mid)
        m, _ = leer_manifiesto(d)
        nombre = (m or {}).get("nombre") or mid
        r = self.ruta
        if not (r / ".git").exists():
            raise ErrorModulo("El proyecto de módulos no es un repositorio git: no se desinstala nada que no se pueda recuperar.")
        actual = _ramas.rama_actual(r)
        if actual != "main":
            raise ErrorModulo(f"El proyecto de módulos está en la rama '{actual}', no en 'main'.")
        if _ramas.git("status", "--porcelain", "--", mid, cwd=r).stdout.strip():   # nada se pierde: primero se guarda
            _ramas.git("add", "-A", "--", mid, cwd=r)
            _ramas.git("commit", "-q", "--author", autor, "-m", f"Guarda «{nombre}» antes de desinstalarlo", "--", mid, cwd=r)
        alcance = [mid]
        lista = r / INSTALADOS_WORKSHOP
        if lista.is_file():
            ids = set(lista.read_text(encoding="utf-8").split())
            if mid in ids:
                lista.write_text("".join(f"{i}\n" for i in sorted(ids - {mid})), encoding="utf-8", newline="\n")
                alcance.append(INSTALADOS_WORKSHOP)
        _ramas.git("rm", "-r", "-q", "--ignore-unmatch", "--", mid, cwd=r)
        if len(alcance) > 1:
            _ramas.git("add", "--", INSTALADOS_WORKSHOP, cwd=r)
        if _ramas.git("diff", "--cached", "--quiet", "--", *alcance, cwd=r, check=False).returncode != 0:
            _ramas.git("commit", "-q", "--author", autor, "-m", f"Desinstala el módulo «{nombre}»", "--", *alcance, cwd=r)
        if d.exists():   # lo que git no seguía (cachés de Python y demás ignorados)
            shutil.rmtree(d, ignore_errors=True)
        self.retirar(mid)   # su backend deja de estar aprobado: si vuelve, se revisa otra vez
        with self._cerrojo:
            for clave in [k for k in self._cache if Path(k).parent == d.resolve()]:
                del self._cache[clave]
        return {"id": mid, "nombre": nombre, "integrado": False}

    # ---------- aprobación del backend ----------
    def _aprobados(self):
        try:
            return json.loads((self.datos / "aprobados.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def estado_backend(self, mid, base=None):
        b = Path(base or self.ruta) / mid / "backend.py"
        if not b.is_file():
            return "falta"
        return "aprobado" if hash_backend(b.parent) in self._aprobados().get(mid, []) else "pendiente"

    def backend(self, mid, base=None):
        """Código, hash y estado del backend, para que el usuario lo revise: backend.py y, detrás,
        los demás .py del módulo (lo que puede importar). Se aprueba todo junto."""
        d = self.carpeta(mid, base)
        b = d / "backend.py"
        if not b.is_file():
            raise ErrorModulo(f"«{mid}» no tiene backend.py.")
        crudo = b.read_bytes()
        codigo = crudo.decode("utf-8", errors="replace")
        otros = otros_py(d)
        for rel, p in otros:
            codigo += f"\n\n# ══════ {rel} (otro archivo del módulo; se aprueba con el backend) ══════\n" + \
                      p.read_text(encoding="utf-8", errors="replace")
        return {"codigo": codigo, "hash": hash_backend(d, crudo), "estado": self.estado_backend(mid, base),
                "archivos": ["backend.py"] + [rel for rel, _ in otros]}

    def aprobar(self, mid, h, base=None):
        """Aprueba el backend.py exacto que el usuario vio (por su hash)."""
        actual = self.backend(mid, base)["hash"]
        if h != actual:
            raise ErrorModulo("backend.py cambió desde que lo viste: revísalo otra vez.")
        ap = self._aprobados()
        lista = [x for x in ap.get(mid, []) if x != h] + [h]
        ap[mid] = lista[-10:]
        self.datos.mkdir(parents=True, exist_ok=True)
        (self.datos / "aprobados.json").write_text(json.dumps(ap, indent=1), encoding="utf-8")

    def retirar(self, mid):
        ap = self._aprobados()
        if ap.pop(mid, None) is not None:
            (self.datos / "aprobados.json").write_text(json.dumps(ap, indent=1), encoding="utf-8")

    def llamar_backend(self, mid, peticion, base=None):
        """Corre manejar(peticion) del backend, si está aprobado. Se recarga solo cuando cambia."""
        d = self.carpeta(mid, base)
        m, error = leer_manifiesto(d)
        if error or not m["backend"]:
            raise ErrorModulo(error or f"«{mid}» no tiene backend.")
        b = d / "backend.py"
        codigo = b.read_bytes()   # se aprueba y se ejecuta ESTE texto: una sola lectura
        h = hash_backend(d, codigo)
        if h not in self._aprobados().get(mid, []):
            raise PermissionError(f"El backend de «{mid}» espera tu aprobación (cada cambio se vuelve a aprobar).")
        motivo = _salud.congelado(self.datos, mid)
        if motivo:
            raise PermissionError(f"«{mid}» está congelado y su backend no corre. {motivo}")
        with _salud.EnUso(self.datos, mid):   # si el proceso muere aquí dentro, al volver se sabe qué módulo fue
            return self._correr_backend(mid, peticion, b, h, codigo)

    def _correr_backend(self, mid, peticion, b, h, codigo):
        clave = str(b.resolve())
        with self._cerrojo:
            guardado = self._cache.get(clave)
            if guardado and guardado[0] == h:
                modulo = guardado[1]
            else:
                spec = importlib.util.spec_from_file_location(f"weave_modulo_{mid.replace('-', '_')}_{h[:8]}", b)
                modulo = importlib.util.module_from_spec(spec)
                # No exec_module: usaría __pycache__/backend.*.pyc, que Python da por bueno si coinciden
                # el segundo de modificación y el tamaño del .py. Correría un bytecode que no es el
                # del hash aprobado (una versión anterior del mismo tamaño, o un .pyc puesto a mano).
                exec(compile(codigo, str(b), "exec"), modulo.__dict__)
                self._cache[clave] = (h, modulo)
        manejar = getattr(modulo, "manejar", None)
        if not callable(manejar):
            raise ErrorModulo("backend.py no define manejar(peticion).")
        dd = self.datos / "archivos" / mid
        dd.mkdir(parents=True, exist_ok=True)
        r = manejar(dict(peticion, datos_dir=str(dd)))
        if isinstance(r, tuple) and len(r) == 2 and isinstance(r[0], int):
            return r
        return 200, r

    # ---------- datos propios ----------
    def _archivo_datos(self, mid):
        """Ruta aislada de los datos JSON de un módulo (nunca comparte carpeta con aprobados.json)."""
        self._validar_id(mid)
        return self.datos / "datos" / f"{mid}.json"

    def leer_datos(self, mid):
        nuevo = self._archivo_datos(mid)
        for ruta in (nuevo, self.datos / f"{mid}.json"):   # respaldo para instalaciones anteriores
            try:
                return json.loads(ruta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return None

    def guardar_datos(self, mid, obj):
        destino = self._archivo_datos(mid)
        texto = json.dumps(obj, ensure_ascii=False)
        if len(texto.encode("utf-8")) > MAX_DATOS:
            raise ErrorModulo("Los datos del módulo pasan de 1 MB.")
        destino.parent.mkdir(parents=True, exist_ok=True)
        # Un temporal por escritura y de una en una: con un nombre fijo, dos guardados a la vez
        # (el módulo guarda sus ajustes al cargar y al cambiar algo) se pisaban el temporal y
        # el segundo fallaba con FileNotFoundError.
        tmp = destino.parent / f"{mid}.{uuid.uuid4().hex[:8]}.tmp"
        with self._cerrojo_datos:
            try:
                tmp.write_text(texto, encoding="utf-8")
                for intento in range(10):
                    try:
                        os.replace(tmp, destino)
                        break
                    except PermissionError:  # Windows: alguien lo está leyendo ahora mismo
                        if intento == 9:
                            raise
                        time.sleep(0.05)
            finally:
                tmp.unlink(missing_ok=True)


def define_manejar(codigo):
    """True si el código de un backend define manejar() (sin ejecutarlo)."""
    try:
        return any(isinstance(n, ast.FunctionDef) and n.name == "manejar" for n in ast.parse(codigo).body)
    except SyntaxError:
        return False
