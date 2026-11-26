"""La vista de ajustes del panel: buscar actualizaciones a mano (lógica JS probada con node)."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")


class TestConexion(unittest.TestCase):
    def test_el_panel_tiene_la_vista_y_como_llegar(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ('<button data-h=",">[,] ajustes</button>', "else if(k===',')otraVista('ajustes')",
                      "v==='ajustes'?await vistaAjustes()", "else if(h==='#/ajustes')",
                      '<button id="aj-buscar"', "await mirarActualizacion(true)",      # el botón pregunta a GitHub ya, sin esperar las 6 h
                      "$('aj-poner').onclick=actualizarWeave",                          # y, si hay versión nueva, se pone desde ahí
                      "nunca con tareas trabajando"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def js(self, expresion, **datos):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*ajustes:ini*/"):t.index("/*ajustes:fin*/")]
        codigo = "%s\nconst D=%s;\nconsole.log(JSON.stringify(%s))\n" % (bloque, json.dumps(datos, ensure_ascii=False), expresion)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "a.js"
            ruta.write_text(codigo, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_hace_cuanto(self):
        ahora = 1_000_000
        casos = [(None, "nunca"), (0, "nunca"), (ahora, "hace un momento"), (ahora - 60, "hace un momento"),
                 (ahora - 600, "hace 10 min"), (ahora - 3 * 3600, "hace 3 h"), (ahora - 5 * 86400, "hace 5 días"),
                 (ahora + 50, "hace un momento")]                      # un reloj adelantado no da tiempos negativos
        r = self.js("D.c.map(x=>haceCuanto(x,D.ahora))", c=[c for c, _ in casos], ahora=ahora)
        self.assertEqual(r, [esperado for _, esperado in casos])

    def test_lo_que_dice_de_las_actualizaciones(self):
        casos = {
            "al día": ({"local": "0.2.0", "ultima": "0.2.0", "hay": False, "comprobado": 5, "error": None}, "okc", "estás al día"),
            "hay nueva": ({"local": "0.2.0", "ultima": "0.3.0", "hay": True, "comprobado": 5, "error": None}, "aviso", "hay una versión nueva: 0.3.0"),
            "sin acceso": ({"local": "0.2.0", "ultima": None, "hay": False, "comprobado": 5, "error": "GitHub no dio acceso"}, "aviso", "GitHub no dio acceso"),
            "sin versiones": ({"local": "0.2.0", "ultima": None, "hay": False, "comprobado": 5, "error": None}, "dim", "ninguna versión publicada"),
            "nunca se miró": ({"local": "0.2.0", "ultima": None, "hay": False, "comprobado": None, "error": None}, "dim", "todavía no se ha mirado"),
            "sin respuesta": (None, "dim", "no pude preguntar"),
        }
        for nombre, (e, clase, trozo) in casos.items():
            with self.subTest(nombre):
                c, frase = self.js("textoActualizacion(D.e)", e=e)
                self.assertEqual(c, clase)
                self.assertIn(trozo, frase)


if __name__ == "__main__":
    unittest.main()
