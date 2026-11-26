"""Mostrar/ocultar pestañas de módulos en el panel (lógica JS probada con node)."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")


def _bloque():
    texto = HTML.read_text(encoding="utf-8")
    ini = texto.index("/*ocultos:ini*/")
    fin = texto.index("/*ocultos:fin*/")
    return texto[ini:fin]


class TestConexion(unittest.TestCase):
    def test_el_panel_usa_el_filtro_y_el_selector(self):
        t = HTML.read_text(encoding="utf-8")
        self.assertIn("todos.filter(m=>visibleEnBarra(m,act))", t)
        self.assertIn("data-tab=\"${esc(k)}\"", t)
        self.assertIn("b('mostrar'", t)
        self.assertIn("k==='mostrar')elegirModulos()", t)
        self.assertIn("async function elegirModulos", t)


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def _correr(self, guardado, cuerpo):
        js = (
            "const _s={};if(%s!==null)_s['weave-mod-ocultos']=%s;\n"
            "const localStorage={getItem:k=>k in _s?_s[k]:null,setItem:(k,v)=>{_s[k]=v}};\n"
            "%s\n%s\n"
        ) % (json.dumps(guardado), json.dumps(guardado), _bloque(), cuerpo)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "t.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_nada_oculto_por_defecto(self):
        r = self._correr(None, "console.log(JSON.stringify([OCULTOS.size,visibleEnBarra({id:'a'},null)]))")
        self.assertEqual(r, [0, True])

    def test_oculto_no_sale_salvo_que_este_abierto(self):
        r = self._correr('["a"]', "console.log(JSON.stringify([visibleEnBarra({id:'a'},null),"
                                  "visibleEnBarra({id:'a'},'m:a'),visibleEnBarra({id:'b'},null)]))")
        self.assertEqual(r, [False, True, True])

    def test_guardado_corrupto_no_rompe(self):
        for malo in ("{no json", '{"a":1}', '[1,2,"x"]'):
            r = self._correr(malo, "console.log(JSON.stringify([...OCULTOS]))")
            self.assertIn(r, ([], ["x"]))

    def test_guardar_y_releer(self):
        r = self._correr(None, "OCULTOS.add('z');guardarOcultos();console.log(localStorage.getItem('weave-mod-ocultos'))")
        self.assertEqual(r, ["z"])


if __name__ == "__main__":
    unittest.main()
