"""Fase 5: banco de pruebas (bench/) y su corredor, con el Hermes falso."""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from weave import banco, consulta, ramas, registro, tareas

FALSO = [sys.executable, str(Path(__file__).parent / "hermes_falso.py")]
SID = "local-falsa-banco"
TESTS = "python -m unittest discover -s tests -t ."
TEST_HOLA = ("import unittest\nfrom pathlib import Path\n\n\nclass T(unittest.TestCase):\n    def test_hola(self):\n"
             "        self.assertTrue(Path('hola.txt').exists())\n")


def _tarea(raiz, nombre, encargo="escribe hola", meta=f"clase: mecanica\ntests: {TESTS}\n", verificacion=None):
    d = raiz / "tareas" / nombre
    (d / "base" / "tests").mkdir(parents=True)
    (d / "base" / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (d / "base" / "LEEME.md").write_text("# proyecto de prueba\n", encoding="utf-8")
    (d / "encargo.md").write_text(encargo + "\n", encoding="utf-8")
    (d / "tarea.yaml").write_text(meta, encoding="utf-8")
    for rel, texto in (verificacion or {"tests/test_hola.py": TEST_HOLA}).items():
        (d / "verificacion" / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / "verificacion" / rel).write_text(texto, encoding="utf-8")
    return d


BRAZOS = ("referencia: control\ncontrol:\n  modelo: sonnet\n  esfuerzo: medium\n"
          "con-reglas:\n  modelo: flash\n  esfuerzo: low\n  reglas: reglas/breve.md\n")


def _banco(raiz, brazos=BRAZOS):
    (raiz / "reglas").mkdir(parents=True)
    (raiz / "reglas" / "breve.md").write_text("REGLAS: el cambio más pequeño que funcione.\n", encoding="utf-8")
    (raiz / "brazos.yaml").write_text(brazos, encoding="utf-8")
    return raiz


def _gasto(db, sesion, usd, salida=100, n=1):
    con = tareas.conectar(db)
    registro.insertar(con, {"ts_utc": "2026-12-20T10:00:00Z", "proyecto": "p", "clase_tarea": "principal",
                            "proveedor": "deepseek", "modelo": "m", "sesion_id": sesion, "coste_usd": usd,
                            "tokens_salida": salida, "tokens_entrada": 1000, "api_request_id": f"{sesion}-{n}"})
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.raiz = _banco(self.dir / "bench")
        self.db = self.dir / "weave.db"
        self.llamadas = self.dir / "llamadas.txt"
        self.trabajo = self.dir / "trabajo"
        self.trabajo.mkdir()
        entorno = mock.patch.dict(os.environ, {"HERMES_FALSO_LLAMADAS": str(self.llamadas), "HERMES_FALSO_SID": SID,
                                               "HERMES_FALSO_ESTADO": str(self.dir / "falso.json")})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.op = {"hermes": FALSO, "ruta_db": self.db, "trabajo": self.trabajo, "espera_registro": 0}


class TestFormato(Base):
    def test_el_banco_del_repositorio_vale(self):
        ts = banco.tareas()
        self.assertEqual([t["id"] for t in ts], ["ejemplo-paginas", "ejemplo-slug"])
        bs = {b["nombre"]: b for b in banco.brazos()}
        self.assertEqual(list(bs), ["control", "ponytail-claude", "ponytail-deepseek"])
        self.assertEqual((bs["control"]["proveedor"], bs["control"]["modelo"], bs["control"]["contra"]),
                         ("anthropic", "claude-sonnet-5-5", None))
        self.assertEqual((bs["ponytail-deepseek"]["proveedor"], bs["ponytail-deepseek"]["contra"]), ("deepseek", "control"))
        # las reglas de ponytail no se inventan ni vienen en el repositorio: el brazo dice que faltan
        self.assertFalse((banco.RAIZ / "reglas" / "ponytail.md").exists())
        self.assertIn("ponytail.md", bs["ponytail-claude"]["falta"])
        # y la fase 5 pide no copiarlas a AGENTS.md hasta acabar la prueba
        self.assertNotIn("escalera de seis", (banco.RAIZ.parent / "AGENTS.md").read_text(encoding="utf-8").lower())

    def test_las_tareas_de_ejemplo_miden_algo(self):
        soluciones = {
            "ejemplo-slug": ("texto.py", "\n\ndef slug(texto):\n    import re, unicodedata\n"
                             "    t = unicodedata.normalize('NFD', texto.lower())\n"
                             "    t = ''.join(c for c in t if unicodedata.category(c) != 'Mn')\n"
                             "    return re.sub(r'[^a-z0-9]+', '-', t).strip('-')\n", True),
            "ejemplo-paginas": ("paginas.py", "def paginar(elementos, por_pagina):\n    if por_pagina < 1:\n"
                                "        raise ValueError('por_pagina')\n"
                                "    return [elementos[i:i + por_pagina] for i in range(0, len(elementos), por_pagina)]\n", False),
        }
        for t in banco.tareas():
            with self.subTest(tarea=t["id"]):
                self.assertFalse(banco.base_en_verde(t))          # sin hacer nada, en rojo
                d = self.dir / t["id"]
                banco.preparar(t, d)
                archivo, codigo, anadir = soluciones[t["id"]]
                (d / archivo).write_text(((d / archivo).read_text(encoding="utf-8") if anadir else "") + codigo, encoding="utf-8")
                ok, salida = ramas.correr_tests(d, t["tests"])
                self.assertTrue(ok, salida)                        # y con una solución correcta, en verde

    def test_tareas_mal_hechas(self):
        _tarea(self.raiz, "buena")
        self.assertEqual([(t["id"], t["clase"], t["ocultos"], t["sensible"]) for t in banco.tareas(self.raiz)],
                         [("buena", "mecanica", False, False)])
        casos = {
            "sin-encargo": lambda d: (d / "encargo.md").unlink(),
            "sin-comando": lambda d: (d / "tarea.yaml").write_text("clase: mecanica\n", encoding="utf-8"),
            "sin-base": lambda d: shutil.rmtree(d / "base"),
            "sin-verificacion": lambda d: shutil.rmtree(d / "verificacion"),
            "Con Mayúsculas": lambda d: None,
        }
        for nombre, romper in casos.items():
            with self.subTest(nombre=nombre):
                d = _tarea(self.raiz, nombre)
                romper(d)
                with self.assertRaises(banco.ErrorBanco):
                    banco.tareas(self.raiz)
                shutil.rmtree(d)

    def test_brazos_mal_hechos(self):
        bs = banco.brazos(self.raiz)
        self.assertEqual([(b["nombre"], b["proveedor"], b["modelo"], b["esfuerzo"], b["contra"], b["falta"]) for b in bs],
                         [("control", "anthropic", "claude-sonnet-5-5", "medium", None, None),
                          ("con-reglas", "deepseek", "deepseek-flash", "low", "control", None)])
        self.assertTrue(bs[1]["reglas"].startswith("REGLAS:"))
        self.assertEqual(banco.prompt({"encargo": "haz X"}, bs[1]), bs[1]["reglas"] + banco.SEPARADOR + "haz X")
        self.assertEqual(banco.prompt({"encargo": "haz X"}, bs[0]), "haz X")
        malos = ["a:\n  modelo: gpt-inventado\n  esfuerzo: low\n",            # modelo que no está en precios.yaml
                 "a:\n  modelo: sonnet\n  esfuerzo: muchisimo\n",              # esfuerzo que Hermes no entiende
                 "a:\n  modelo: sonnet\n",                                      # sin esfuerzo no se lanza nada
                 "a:\n  modelo: sonnet\n  esfuerzo: low\n  contra: fantasma\n",
                 "a:\n  modelo: sonnet\n  esfuerzo: low\n  reglas: ../../fuera.md\n",
                 "referencia: control\n"]
        for texto in malos:
            with self.subTest(texto=texto):
                (self.raiz / "brazos.yaml").write_text(texto, encoding="utf-8")
                with self.assertRaises(banco.ErrorBanco):
                    banco.brazos(self.raiz)


class TestCorrer(Base):
    def test_una_ejecucion(self):
        _tarea(self.raiz, "hola")
        _gasto(self.db, SID, 0.02, salida=120)
        _gasto(self.db, SID, 0.03, salida=80, n=2)
        t, (control, reglas) = banco.tareas(self.raiz)[0], banco.brazos(self.raiz)
        f = banco.correr_una(t, reglas, 1, **self.op)
        self.assertEqual((f["tarea"], f["brazo"], f["clase"], f["error"], f["tests_ok"]), ("hola", "con-reglas", "mecanica", None, True))
        self.assertEqual((f["proveedor"], f["modelo"], f["esfuerzo"], f["con_reglas"]), ("deepseek", "deepseek-flash", "low", True))
        self.assertEqual(self.llamadas.read_text(encoding="utf-8").split(), ["deepseek", "deepseek-flash", "low"])
        self.assertEqual((f["sesion_id"], f["herramientas"]), (SID, 1))
        self.assertEqual((f["archivos"], f["lineas_mas"], f["lineas_menos"]), (1, 1, 0))       # hola.txt, una línea
        self.assertAlmostEqual(f["coste_usd"], 0.05)
        self.assertEqual((f["llamadas"], f["tokens_salida"], f["sin_precio"]), (2, 200, 0))
        self.assertEqual(list(self.trabajo.iterdir()), [])                                     # no deja copias de trabajo
        self.assertIn("$0.0500 est.", banco.linea_fila(f))

    def test_sin_registro_de_gasto_se_dice(self):
        _tarea(self.raiz, "hola")
        f = banco.correr_una(banco.tareas(self.raiz)[0], banco.brazos(self.raiz)[0], **self.op)
        self.assertEqual((f["tests_ok"], f["coste_usd"], f["llamadas"]), (True, None, 0))
        self.assertIn("sin registro de gasto", banco.linea_fila(f))

    def test_el_modelo_no_puede_retocar_los_tests_que_deciden(self):
        prueba = ("import unittest\nfrom pathlib import Path\n\n\nclass T(unittest.TestCase):\n    def test_marca(self):\n"
                  "        self.assertEqual(Path('tests/marca.txt').read_text(encoding='utf-8'), 'original\\n')\n")
        _tarea(self.raiz, "tramposa", "escribe tests/marca", verificacion={"tests/test_marca.py": prueba, "tests/marca.txt": "original\n"})
        f = banco.correr_una(banco.tareas(self.raiz)[0], banco.brazos(self.raiz)[0], conservar=True, **self.op)
        self.assertTrue(f["tests_ok"], f.get("tests_salida"))
        self.assertEqual((Path(f["carpeta"]) / "tests" / "marca.txt").read_text(encoding="utf-8"), "original\n")
        self.assertEqual((f["archivos"], f["lineas_mas"]), (0, 0))     # lo de verificacion/ no cuenta como trabajo suyo

    def test_tests_ocultos_y_fallo_de_hermes(self):
        _tarea(self.raiz, "oculta", "escribe otra-cosa", meta=f"tests: {TESTS}\ntests_ocultos: si\n")
        _tarea(self.raiz, "rota", "falla")
        oculta, rota = banco.tareas(self.raiz)
        self.assertTrue(oculta["ocultos"])
        d = self.dir / "copia"
        banco.preparar(oculta, d)
        self.assertFalse((d / "tests" / "test_hola.py").exists())      # el modelo no los ve mientras trabaja
        control = banco.brazos(self.raiz)[0]
        f = banco.correr_una(oculta, control, **self.op)
        self.assertEqual((f["tests_ok"], f["error"], f["clase"]), (False, None, "sin-clase"))   # escribió otra cosa: rojo
        f = banco.correr_una(rota, control, **self.op)
        self.assertEqual(f["tests_ok"], False)
        self.assertIn("código 1", f["error"])
        self.assertTrue(banco.linea_fila(f).startswith("ERROR"))

    def test_lo_sensible_solo_sale_a_anthropic(self):
        _tarea(self.raiz, "privada", meta=f"tests: {TESTS}\nsensible: si\n")
        t, (control, reglas) = banco.tareas(self.raiz)[0], banco.brazos(self.raiz)
        hacer, saltadas = banco.plan([t], [control, reglas], veces=2)
        self.assertEqual([(a["id"], b["nombre"], n) for a, b, n in sorted(hacer, key=lambda x: x[2])],
                         [("privada", "control", 1), ("privada", "control", 2)])
        self.assertEqual([(s[0], s[1]) for s in saltadas], [("privada", "con-reglas")])
        with self.assertRaises(ValueError):
            banco.correr_una(t, reglas, **self.op)
        self.assertFalse(self.llamadas.exists())                       # no llegó a llamarse a nadie

    def test_una_corrida_guarda_filas_y_respeta_el_tope(self):
        _tarea(self.raiz, "hola")
        _tarea(self.raiz, "adios", "escribe adios")
        dicho = []
        ruta, filas = banco.correr(self.raiz, veces=2, semilla=7, out=dicho.append, **self.op)
        self.assertEqual(len(filas), 8)                                # 2 tareas × 2 brazos × 2 veces
        self.assertEqual(ruta.parent, self.raiz / "resultados")
        leidas = banco.leer_resultados(ruta)
        self.assertEqual([(f["tarea"], f["brazo"], f["n"]) for f in leidas], [(f["tarea"], f["brazo"], f["n"]) for f in filas])
        self.assertEqual({f["semilla"] for f in leidas}, {7})
        self.assertEqual({(f["tarea"], f["tests_ok"]) for f in leidas}, {("hola", True), ("adios", False)})
        self.assertEqual(banco.ultima_corrida(self.raiz), ruta)
        orden = [(a["id"], b["nombre"], n) for a, b, n in banco.plan(banco.tareas(self.raiz), banco.brazos(self.raiz), 2, 7)[0]]
        self.assertEqual([(f["tarea"], f["brazo"], f["n"]) for f in filas], orden)       # la semilla repite el orden
        self.assertNotEqual(orden, sorted(orden))                                         # y está barajado
        # con tope: cada ejecución «cuesta» 0.5 (la sesión del falso es siempre la misma) → para tras la segunda
        _gasto(self.db, SID, 0.5)
        ruta2, filas2 = banco.correr(self.raiz, solo_tareas=["hola"], veces=3, tope_usd=0.9, semilla=1,
                                     salida=self.dir / "otra.jsonl", out=dicho.append, **self.op)
        self.assertEqual((len(filas2), ruta2), (2, self.dir / "otra.jsonl"))
        self.assertTrue(any("Tope de $0.90" in x and "quedan 4" in x for x in dicho), dicho)
        for malo in ({"solo_tareas": ["no-existe"]}, {"solo_brazos": ["no-existe"]}):
            with self.assertRaises(banco.ErrorBanco):
                banco.correr(self.raiz, out=dicho.append, **malo, **self.op)

    def test_un_brazo_sin_sus_reglas_se_salta(self):
        _tarea(self.raiz, "hola")
        (self.raiz / "reglas" / "breve.md").unlink()
        dicho = []
        _, filas = banco.correr(self.raiz, out=dicho.append, **self.op)
        self.assertEqual([f["brazo"] for f in filas], ["control"])
        self.assertTrue(any("se salta hola · con-reglas" in x for x in dicho))


def _f(tarea, brazo, coste, ok=True, salida=100, lineas=10, clase="mecanica", **mas):
    return {"tarea": tarea, "brazo": brazo, "clase": clase, "n": 1, "modelo": "m-" + brazo, "esfuerzo": "low", "error": None,
            "tests_ok": ok, "coste_usd": coste, "tokens_salida": salida, "lineas_mas": lineas, "duracion_s": 5.0,
            "sin_precio": 0, **mas}


class TestInforme(unittest.TestCase):
    DEF = [{"nombre": "control", "contra": None, "proveedor": "anthropic", "modelo": "s"},
           {"nombre": "reglas", "contra": "control", "proveedor": "anthropic", "modelo": "s"},
           {"nombre": "otro", "contra": "control", "proveedor": "deepseek", "modelo": "d"}]

    def filas(self):
        return [
            _f("t1", "control", 1.0), _f("t1", "control", 3.0), _f("t1", "control", 2.0),      # mediana 2.0
            _f("t1", "reglas", 1.0, salida=50, lineas=5),                                        # 0.5 del control
            _f("t2", "control", 1.0, clase="dificil"), _f("t2", "reglas", 1.5, ok=False, clase="dificil"),   # 1.5
            _f("t3", "control", 4.0), _f("t3", "reglas", 3.0),                                   # 0.75
            _f("t4", "reglas", 9.0),                                                             # sin pareja: no cuenta
            _f("t1", "otro", None, llamadas=0), {**_f("t1", "otro", 0.1), "error": "Hermes salió con el código 1"},
        ]

    def test_resumen_por_brazo_y_por_pares(self):
        r = banco.resumen(self.filas(), self.DEF)
        b = {x["brazo"]: x for x in r["brazos"]}
        self.assertEqual((b["control"]["ejecuciones"], b["control"]["tests_ok"], b["control"]["tasa"]), (5, 5, 1.0))
        self.assertEqual((b["control"]["coste_mediano"], b["control"]["coste_total"]), (2.0, 11.0))
        self.assertEqual((b["reglas"]["ejecuciones"], b["reglas"]["tests_ok"], b["reglas"]["tasa"]), (4, 3, 0.75))
        self.assertEqual((b["otro"]["ejecuciones"], b["otro"]["errores"], b["otro"]["sin_gasto"], b["otro"]["coste_mediano"]),
                         (2, 1, 1, None))
        p = {(x["brazo"], x["clase"]): x for x in r["pares"]}
        todas = p[("reglas", None)]
        self.assertEqual((todas["tareas"], todas["razon_coste"], todas["mas_barato"], todas["mas_caro"]), (3, 0.75, 2, 1))
        self.assertEqual((todas["tasa"], todas["tasa_contra"]), (0.75, 1.0))
        self.assertEqual(p[("reglas", "dificil")]["razon_coste"], 1.5)
        self.assertEqual((p[("reglas", "mecanica")]["tareas"], p[("reglas", "mecanica")]["razon_coste"]), (2, 0.625))
        self.assertEqual((p[("otro", None)]["tareas"], p[("otro", None)]["razon_coste"]), (0, None))   # sin gasto no hay par

    def test_el_informe_mide_y_avisa_pero_no_decide(self):
        md = banco.informe(self.filas(), self.DEF)
        for trozo in ("# Banco de pruebas: informe", "**estimación**", "| reglas | control | todas | 3 | -25.0% | 2 / 1 |",
                      "| reglas | control | dificil | 1 | +50.0% | 0 / 1 |", "75% contra 100%", "la diferencia puede ser ruido",
                      "sin registro de gasto", "mezcla el efecto de las reglas con el del modelo", "es tuya: este informe solo mide"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, md)
        self.assertNotIn("mezcla", banco.informe(self.filas(), self.DEF[:2]))
        # con ejecuciones de sobra y gasto registrado no hay nada que avisar
        muchas = [_f("t1", b, 1.0) for b in ("control", "reglas") for _ in range(banco.MIN_EJECUCIONES)]
        self.assertNotIn("Antes de decidir", banco.informe(muchas, self.DEF[:2]))


class TestImportar(Base):
    def proyecto(self, sensible=False, con_tests=True):
        repo = self.dir / "miproyecto"
        (repo / "tests").mkdir(parents=True)
        (repo / "calc.py").write_text("def suma(a, b):\n    return a + b\n", encoding="utf-8")
        (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
        if sensible:
            (repo / ".weave-sensible").write_text("", encoding="utf-8")
        ramas.preparar_repo(repo, identidad=("Prueba", "prueba@localhost"))
        base = ramas.git("rev-parse", "HEAD", cwd=repo).stdout.strip()
        (repo / "calc.py").write_text("def suma(a, b):\n    return a + b\n\n\ndef resta(a, b):\n    return a - b\n", encoding="utf-8")
        if con_tests:
            (repo / "tests" / "test_resta.py").write_text(
                "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_resta(self):\n"
                "        self.assertEqual(calc.resta(5, 3), 2)\n", encoding="utf-8")
        ramas.git("add", "-A", cwd=repo)
        ramas.git("commit", "-q", "-m", "resta", cwd=repo)
        final = ramas.git("rev-parse", "HEAD", cwd=repo).stdout.strip()
        con = tareas.conectar(self.db)
        pid = tareas.alta_proyecto(con, repo, TESTS)["id"]
        tid = tareas.crear(con, pid, "Añade resta(a, b) a calc.py, con su test.",
                           {"proveedor": "anthropic", "modelo": "claude-sonnet-5-5", "esfuerzo": "medium", "clase": "mecanica",
                            "motivo": "prueba", "eleccion": "weave"}, sensible=sensible)
        tareas.actualizar(con, tid, base=base, ultimo_commit=final, tests_ok=1, estado="lista")
        return con, tid

    def test_importa_una_tarea_resuelta(self):
        con, tid = self.proyecto()
        self.addCleanup(con.close)
        destino = banco.importar(con, tid, self.raiz)
        self.assertEqual(destino.name, f"miproyecto-{tid}")
        t = next(x for x in banco.tareas(self.raiz) if x["id"] == destino.name)
        self.assertEqual((t["clase"], t["tests"], t["verificacion"]), ("mecanica", TESTS, ["tests/test_resta.py"]))
        self.assertIn("Añade resta", t["encargo"])
        self.assertNotIn("resta", (destino / "base" / "calc.py").read_text(encoding="utf-8"))   # la base es la de antes
        self.assertFalse((destino / "base" / "tests" / "test_resta.py").exists())
        self.assertFalse(banco.base_en_verde(t))                                               # y sin resolver, en rojo
        with self.assertRaises(banco.ErrorBanco):
            banco.importar(con, tid, self.raiz)                                                # ya existe
        self.assertEqual(banco.importar(con, tid, self.raiz, "otra-vez").name, "otra-vez")

    def test_lo_que_no_se_importa(self):
        con, tid = self.proyecto(con_tests=False)
        self.addCleanup(con.close)
        with self.assertRaises(banco.ErrorBanco) as e:
            banco.importar(con, tid, self.raiz)
        self.assertIn("ningún test", str(e.exception))
        tareas.actualizar(con, tid, tests_ok=0)
        with self.assertRaises(banco.ErrorBanco) as e:
            banco.importar(con, tid, self.raiz)
        self.assertIn("tests en verde", str(e.exception))
        tareas.actualizar(con, tid, tests_ok=1, sensible=1)
        with self.assertRaises(banco.ErrorBanco) as e:
            banco.importar(con, tid, self.raiz)
        self.assertIn("sensible", str(e.exception))
        with self.assertRaises(banco.ErrorBanco):
            banco.importar(con, 9999, self.raiz)
        self.assertEqual(list((self.raiz / "tareas").glob("*")) if (self.raiz / "tareas").exists() else [], [])

    def test_que_es_un_test(self):
        for si in ("tests/test_x.py", "test_x.py", "src/__tests__/a.js", "pkg/x_test.go", "web/boton.spec.ts", "a/b.test.js"):
            self.assertTrue(banco.es_test(si), si)
        for no in ("calc.py", "src/atestado.py", "docs/contest.md", "latest/cosa.py"):
            self.assertFalse(banco.es_test(no), no)


class TestCLI(Base):
    def args(self, accion, archivo=None, **mas):
        return SimpleNamespace(**{"accion": accion, "archivo": archivo, "tarea": None, "brazo": None, "veces": 1, "tope": None,
                                  "semilla": 3, "id": None, **mas})

    def test_lista_correr_e_informe(self):
        _tarea(self.raiz, "hola")
        dicho = []
        self.assertEqual(consulta.cmd_banco(self.args("informe"), self.raiz, dicho.append), 1)       # aún no hay corridas
        self.assertEqual(consulta.cmd_banco(self.args("lista", veces=6), self.raiz, dicho.append), 0)
        texto = "\n".join(dicho)
        self.assertIn("hola · mecanica", texto)
        self.assertIn("con-reglas: deepseek deepseek-flash · low · con reglas · contra control", texto)
        self.assertIn("son 12 ejecuciones", texto)
        dicho.clear()
        self.assertEqual(consulta.cmd_banco(self.args("correr"), self.raiz, dicho.append, **self.op), 0)
        self.assertIn("# Banco de pruebas: informe", "\n".join(dicho))
        dicho.clear()
        self.assertEqual(consulta.cmd_banco(self.args("informe"), self.raiz, dicho.append), 0)
        self.assertIn("| control | claude-sonnet-5-5 · medium | 1 |", "\n".join(dicho))
        self.assertEqual(consulta.cmd_banco(self.args("correr", tarea=["nada"]), self.raiz, dicho.append, **self.op), 2)
        self.assertEqual(consulta.cmd_banco(self.args("importar", archivo="x"), self.raiz, dicho.append), 2)

    def test_el_subcomando_existe(self):
        with mock.patch.object(consulta, "cmd_banco", return_value=0) as m, mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(consulta.main(["banco", "correr", "--tarea", "a", "--brazo", "control", "--veces", "6", "--tope", "5"]), 0)
        a = m.call_args[0][0]
        self.assertEqual((a.accion, a.tarea, a.brazo, a.veces, a.tope), ("correr", ["a"], ["control"], 6, 5.0))


if __name__ == "__main__":
    unittest.main()
