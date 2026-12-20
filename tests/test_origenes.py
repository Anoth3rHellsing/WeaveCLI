"""El reparto de puertos del contenido: un puerto (un origen) por ámbito."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from weave import origenes


class Escucha:
    """Lo que devuelve `abrir`: de mentira, sin sockets."""

    def __init__(self, puerto, ambito):
        self.puerto, self.ambito, self.cerrado = puerto, ambito, False
        self.usado, self.limpiar, self.al_limpiar = 0.0, False, None

    def cerrar(self):
        self.cerrado = True


class TestOrigenes(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.archivo = self.dir / "data" / "origenes.json"
        self.ocupados = set()      # puertos que tiene «otro programa»
        self.abiertos = {}         # puerto -> Escucha
        self.ahora = 1000.0

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def abrir(self, puerto, ambito, esperar=0):
        vivo = self.abiertos.get(puerto)
        if puerto in self.ocupados or (vivo and not vivo.cerrado):
            return None
        self.abiertos[puerto] = Escucha(puerto, ambito)
        return self.abiertos[puerto]

    def nuevo(self, **kw):
        kw.setdefault("cuantos", 4)
        return origenes.Origenes(9001, self.abrir, self.archivo, reloj=lambda: self.ahora, **kw)

    def test_ambitos_validos(self):
        for a in ("m/gasto-semanal", "mt/7/gasto-semanal", "v/p3", "v/t12"):
            self.assertTrue(origenes.valido(a), a)
        for a in ("", "m/", "m/Mayus", "m/a/b", "m/../x", "mt/7", "mt/0/a", "v/p", "v/p03", "v/x3", "v/p3/web",
                  "/m/a", "m/a ", "api/tareas", None, 7):
            self.assertFalse(origenes.valido(a), a)

    def test_la_ruta_tiene_que_ser_del_ambito(self):
        self.assertTrue(origenes.contiene("m/a", "/m/a"))
        self.assertTrue(origenes.contiene("m/a", "/m/a/js/app.js"))
        self.assertTrue(origenes.contiene("v/p1", "/v/p1/"))
        for ambito, ruta in (("m/a", "/m/ab/"), ("m/a", "/m/b/"), ("m/a", "/mt/1/a/"), ("v/p1", "/v/p12/x"),
                             ("v/p1", "/v/t1/x"), ("v/p1", "/m/a/"), ("mt/1/a", "/mt/11/a/"), ("m/a", "/")):
            self.assertFalse(origenes.contiene(ambito, ruta), (ambito, ruta))

    def test_cada_ambito_tiene_su_puerto_y_lo_conserva(self):
        o = self.nuevo()
        a, b, c = o.puerto("m/a"), o.puerto("m/b"), o.puerto("v/p1")
        self.assertEqual(len({a, b, c}), 3)
        self.assertTrue(all(9001 <= p < 9005 for p in (a, b, c)))
        self.assertEqual(o.puerto("m/a"), a)                       # pedirlo otra vez no abre otro
        self.assertEqual(o.vivos(), {"m/a": a, "m/b": b, "v/p1": c})
        self.assertEqual(self.abiertos[b].ambito, "m/b")
        with self.assertRaises(ValueError):
            o.puerto("m/../b")
        # otro arranque: el mismo reparto (mismo origen, mismo localStorage)
        o.cerrar()
        self.assertTrue(all(e.cerrado for e in self.abiertos.values()))
        o2 = self.nuevo()
        self.assertEqual(o2.vivos(), {})                           # nada escucha hasta que se pide
        self.assertEqual((o2.puerto("v/p1"), o2.puerto("m/b"), o2.puerto("m/a")), (c, b, a))

    def test_se_cierra_lo_que_no_se_usa_y_se_renueva_al_pedirlo(self):
        o = self.nuevo(vida=100)
        a, b = o.puerto("m/a"), o.puerto("m/b")
        self.ahora += 90
        o.puerto("m/a")                          # el panel renueva el que tiene abierto
        self.abiertos[b].usado = self.ahora      # y este acaba de servir una petición
        self.ahora += 90
        self.assertEqual(o.barrer(), [])
        self.ahora += 20
        self.assertEqual(o.barrer(), ["m/a", "m/b"])
        self.assertTrue(self.abiertos[a].cerrado and self.abiertos[b].cerrado)
        self.assertEqual(o.vivos(), {})
        self.assertEqual(o.puerto("m/a"), a)     # al volver, el suyo de siempre
        self.assertFalse(self.abiertos[a].cerrado)

    def test_un_puerto_ocupado_se_salta(self):
        self.ocupados = {9001, 9002}
        o = self.nuevo()
        self.assertEqual(o.puerto("m/a"), 9003)
        o.cerrar()
        self.ocupados = {9003}                   # ahora otro programa tiene el suyo: se le da uno nuevo
        o = self.nuevo()
        self.assertEqual(o.puerto("m/a"), 9001)
        self.assertTrue(self.abiertos[9001].limpiar)
        self.assertEqual(json.loads(self.archivo.read_text())["ambitos"]["m/a"]["puerto"], 9001)

    def test_sin_puertos_libres_no_hay_origen(self):
        o = self.nuevo(cuantos=2)
        self.assertTrue(o.puerto("m/a") and o.puerto("m/b"))
        self.assertIsNone(o.puerto("m/c"))       # los dos escuchan: no se le quita el puerto a nadie en uso
        self.assertEqual(sorted(o.vivos()), ["m/a", "m/b"])

    def test_un_puerto_que_cambia_de_dueno_se_vacia(self):
        o = self.nuevo(cuantos=2, vida=10)
        a = o.puerto("m/a")
        self.assertTrue(self.abiertos[a].limpiar)        # recién repartido: a saber qué guardó ahí el navegador
        self.abiertos[a].al_limpiar()                    # el servidor ya mandó Clear-Site-Data
        b = o.puerto("m/b")
        self.ahora += 5
        o.barrer(todos=True)
        self.assertFalse(o.puerto("m/a") != a or self.abiertos[a].limpiar)   # el mismo dueño: no se vacía otra vez
        self.ahora += 60
        self.assertEqual(o.barrer(), ["m/a"])
        # no queda ninguno sin dueño: se da el del ámbito que lleva más tiempo sin usarse
        self.assertEqual(o.puerto("v/p9"), b)
        self.assertTrue(self.abiertos[b].limpiar)
        tabla = json.loads(self.archivo.read_text())["ambitos"]
        self.assertEqual(sorted(tabla), ["m/a", "v/p9"])                     # m/b perdió su puerto
        self.assertEqual((tabla["v/p9"]["limpiar"], tabla["m/a"]["limpiar"]), (True, False))
        o.cerrar()
        self.assertEqual(self.nuevo(cuantos=2).puerto("m/b"), a)             # y ahora le toca el más viejo: el de m/a
        self.assertTrue(self.abiertos[a].limpiar)

    def test_un_reparto_ilegible_o_de_otro_puerto_no_vale(self):
        o = self.nuevo()
        a = o.puerto("m/a")
        o.cerrar()
        self.assertEqual(origenes.Origenes(9101, self.abrir, self.archivo, cuantos=4).puerto("m/a"), 9101)
        self.archivo.write_text("{no es json")
        o = self.nuevo()
        self.assertEqual(o.puerto("m/z"), a)
        o.cerrar()
        self.archivo.write_text(json.dumps({"primero": 9001, "ambitos": {
            "m/a": {"puerto": 9002}, "m/b": {"puerto": 9002}, "m/c": {"puerto": 80}, "../x": {"puerto": 9003},
            "m/d": {"puerto": "9004"}, "m/e": 3}}))
        o = self.nuevo()
        self.assertEqual(o.puerto("m/a"), 9002)                    # el único que se cree
        self.assertEqual(o.puerto("m/b"), 9001)

    def test_sin_archivo_tambien_funciona(self):
        o = origenes.Origenes(9001, self.abrir, None, cuantos=2)
        self.assertEqual(o.puerto("m/a"), 9001)
        o.vigilar(cada=0.01)
        o.cerrar()
        self.assertTrue(self.abiertos[9001].cerrado)


if __name__ == "__main__":
    unittest.main()
