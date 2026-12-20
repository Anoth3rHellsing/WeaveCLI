"""La sección CINE del panel: enganches y lógica JS (con node)."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")


class TestConexion(unittest.TestCase):
    def test_la_seccion_esta_enganchada(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ("['cine','CINE','películas','nueva película']",                 # cuarta sección, con su historial
                      '<canvas id="kcv" aria-hidden="true"></canvas>', '<section class="v" id="cinev"',
                      "cineFondo(cn||(S.vista==='sesion'&&S.sec==='cine'))",          # fondo propio en toda la sección
                      "if(S.sec==='cine')codeFondo(false)",                           # y no el de CODE
                      "if(S.sec==='cine'&&!S.act&&!v.startsWith('/'))return cineTiquete({logline:v})",
                      "api('POST','/api/cine/nueva',{tiquete})", "api('POST','/api/cine/importar'",
                      "api('POST','/api/cine/titulos'", "/miniatura`,{nombre:p.nombre,imagen})",
                      "cinePedir('fotograma',{t:CN.t}", "cinePedir('saltar',{t})", "cinePedir('ficha'",
                      "e.source!==f.contentWindow",                                    # solo se escucha a la película en pantalla
                      '<button data-a="cine">[◉] ver la película</button>',
                      "cineAbrir('t'+tt.id,null,null)",                               # la miniatura lleva el título de la película, no el de la tarea
                      "const est=S.vista==='cine'&&CN.ver;",                          # el botón CINE vuelve a la sala aunque hubiera un estudio abierto
                      "gasta bastante más saldo que una tarea normal"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    def test_el_fondo_respeta_quien_no_quiere_movimiento(self):
        t = HTML.read_text(encoding="utf-8")
        cuerpo = t[t.index("function dibujarCine(now){"):t.index("function cineFondo(on){")]
        self.assertIn("RM?1000:42", cuerpo)            # con «reducir movimiento», un cuadro por segundo
        self.assertIn("t<2.4&&!RM", cuerpo)            # y sin la cuenta atrás


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def js(self, expresion, **datos):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*cine:ini*/"):t.index("/*cine:fin*/")]
        codigo = "%s\nconst D=%s;\nconsole.log(JSON.stringify(%s))\n" % (bloque, json.dumps(datos, ensure_ascii=False), expresion)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "c.js"
            ruta.write_text(codigo, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_tiempos(self):
        self.assertEqual(self.js("D.s.map(cineTiempo)", s=[0, 9.4, 75.4, 599.6, 3725, -3, None, "x"]),
                         ["0:00", "0:09", "1:15", "10:00", "1:02:05", "0:00", "0:00", "0:00"])

    def test_la_ficha_que_contesta_la_pelicula_no_trae_html(self):
        # la película es HTML de un agente: su ficha se pintaba tal cual en el panel (XSS)
        malo = {"dur": "12<img src=x onerror=alert(1)>", "ancho": '"><script>x</script>', "alto": 1080.4, "prueba": 1,
                "capitulos": [['3" onmouseover="alert(1)', "<b>uno</b>"], "roto", [7, None], [None, 5]]}
        r = self.js("cineFicha(D.m)", m=malo)
        self.assertEqual(r, {"dur": 0, "ancho": 0, "alto": 1080, "prueba": True,
                             "capitulos": [[0, "<b>uno</b>"], [7, ""], [0, "5"]]})   # el nombre se escapa al pintarlo
        self.assertEqual(self.js("[cineFicha(null),cineFicha('x')]")[0], {"dur": 0, "ancho": 0, "alto": 0, "prueba": False, "capitulos": []})
        t = HTML.read_text(encoding="utf-8")
        self.assertIn("cineFicha(await cinePedir('ficha'", t)
        self.assertIn('data-kc="${+t||0}"', t)
        self.assertNotIn('data-kc="${t}"', t)

    def test_la_direccion_de_la_pelicula(self):
        r = self.js("[cineUrl('http://127.0.0.1:8766','t7','la cerilla/dist/la cerilla.html'),cineUrl('http://x','p3','peliculas/a.html',12.345),cineUrl('http://x','p3','a.html',0)]")
        self.assertEqual(r, ["http://127.0.0.1:8766/v/t7/la%20cerilla/dist/la%20cerilla.html",
                             "http://x/v/p3/peliculas/a.html?t=12.35", "http://x/v/p3/a.html?t=0.00"])

    def test_el_fotograma_llena_la_miniatura_sin_deformarse(self):
        casos = [((1920, 1080, 1280, 720), [0, 0, 1920, 1080]),                 # misma proporción: entero
                 ((1920, 1080, 720, 1280), [656.25, 0, 607.5, 1080]),           # a vertical: se recorta por los lados
                 ((1080, 1920, 1280, 720), [0, 656.25, 1080, 607.5])]           # de vertical a horizontal: por arriba y abajo
        for args, esperado in casos:
            with self.subTest(args=args):
                self.assertEqual(self.js("cineEncaje(...D.a)", a=list(args)), esperado)

    def test_el_titulo_se_parte_por_palabras(self):
        self.assertEqual(self.js("cineLineas('Vive y deja arder',18)"), ["Vive y deja arder"])
        self.assertEqual(self.js("cineLineas('Vive y deja arder',12)"), ["Vive y deja", "arder"])
        self.assertEqual(self.js("cineLineas('  ',12)"), [])
        self.assertEqual(len(self.js("cineLineas('uno dos tres cuatro cinco seis siete ocho nueve diez',4)")), 4)   # como mucho cuatro líneas

    def test_el_formulario_se_convierte_en_fichas_del_tiquete(self):
        self.assertEqual(self.js("cineFichas(D.t,'personajes')", t="Ramiro: alto, pelo negro, lleva un farol\n\nEl Octavo"),
                         [{"nombre": "Ramiro", "quien": "alto, pelo negro, lleva un farol"}, {"nombre": "El Octavo", "quien": ""}])
        self.assertEqual(self.js("cineFichas(D.t,'lugares')", t="La plaza: de noche, con nieve"), [{"nombre": "La plaza", "como": "de noche, con nieve"}])
        b = self.js("cineFichas(D.t,'bloques')", t="0:00-0:30 Apertura | la plaza vacía | viento | grúa\n1:05 – 2:00 | sube al árbol | campanas\nuna idea suelta")
        self.assertEqual(b[0], {"desde": "0:00", "hasta": "0:30", "titulo": "Apertura", "ve": "la plaza vacía", "oye": "viento", "camara": "grúa"})
        self.assertEqual((b[1]["desde"], b[1]["hasta"], b[1]["ve"], b[1]["oye"]), ("1:05", "2:00", "sube al árbol", "campanas"))
        self.assertEqual(b[2]["titulo"], "una idea suelta")


if __name__ == "__main__":
    unittest.main()
