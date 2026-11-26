"""El mensaje final del agente en el panel: entero, con sus saltos de línea y a la vista (lógica JS con node)."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")

# Caso real (tarea 15): Hermes mandó el texto con dos saltos de línea perdidos y el «fin» lo traía bien.
BIEN = ("Antes de programar necesito cerrar tres puntos.\n\n1. **Chat de solo texto.** ¿Te sirve?\n"
        "   - Cada chat tendría su historial propio, separado del de Code.\n2. **Proyecto del chat.** ¿Libre o a elegir?\n\n"
        "Esto sí lo doy por hecho, salvo que me digas lo contrario:\n- Al arrancar se abre Chat.\n\n"
        "Contéstame a 1 y 2 y sigo.")
ROTO = "\n\n" + BIEN.replace("Code.\n2.", "Code.2.").replace("contrario:\n- Al", "contrario:- Al")


def ev(tipo, texto="", **datos):
    return {"tipo": tipo, "texto": texto, "datos": datos or None, "ts": "2026-11-26T03:16:48+00:00"}


TAREA15 = [ev("usuario", "Mejoremos el núcleo…"), ev("sistema", "init · claude-sonnet-5-5"),
           ev("herramienta", "terminal", input={"command": "ls"}), ev("resultado", "terminal", output="…"),
           ev("texto", ROTO[:400]), ev("texto", ROTO[400:]), ev("fin", BIEN, tokens={"input": 1, "output": 2}),
           ev("tests", "Tests en verde", ok=True)]


def _bloque():
    texto = HTML.read_text(encoding="utf-8")
    return texto[texto.index("/*mensajes:ini*/"):texto.index("/*mensajes:fin*/")]


class TestConexion(unittest.TestCase):
    def test_el_panel_usa_la_logica(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ("for(const e of agruparTexto(S.evs)){",                      # el chat junta los trozos
                      "const evs=agruparTexto(S.evs)",                             # el registro de la vista code también
                      "'EDITOR :: mensaje del agente'",                            # el mensaje se lee entero en el editor
                      "&&!S.verMsg&&!soloMensaje(tt,S.evs);",                      # sin cambios no sale «lista para revisar»
                      '<button data-a="l">[L] leer el mensaje del agente</button>',
                      "if(k==='l'){", "'tvmxel'.includes(k)", "'tvxel'.includes(k)",
                      "'ESPERA TU RESPUESTA'"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def js(self, cuerpo, **datos):
        codigo = "const abierta=e=>e==='preparando'||e==='trabajando';\n%s\nconst D=%s;\nconsole.log(JSON.stringify(%s))\n" % (
            _bloque(), json.dumps(datos, ensure_ascii=False), cuerpo)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "t.js"
            ruta.write_text(codigo, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_los_trozos_se_juntan_y_el_fin_devuelve_los_saltos(self):
        g = self.js("agruparTexto(D.evs)", evs=TAREA15)
        self.assertEqual([e["tipo"] for e in g], ["usuario", "sistema", "herramienta", "resultado", "texto", "fin", "tests"])
        self.assertEqual(g[4]["texto"], BIEN)
        self.assertIn("Code.\n2. **Proyecto", g[4]["texto"])

    def test_un_fin_distinto_no_pisa_el_texto(self):
        evs = [ev("texto", "He cambiado tres archivos.\n"), ev("fin", "Resumen: listo.")]
        self.assertEqual(self.js("agruparTexto(D.evs)", evs=evs)[0]["texto"], "He cambiado tres archivos.\n")
        evs = [ev("texto", "uno"), ev("fin", "")]
        self.assertEqual(self.js("agruparTexto(D.evs)", evs=evs)[0]["texto"], "uno")

    def test_una_herramienta_separa_dos_mensajes(self):
        evs = [ev("texto", "Miro el código."), ev("herramienta", "read_file"), ev("resultado", "read_file"),
               ev("texto", "Hecho"), ev("texto", ": cambié panel.html.")]
        g = self.js("agruparTexto(D.evs)", evs=evs)
        self.assertEqual([e["texto"] for e in g if e["tipo"] == "texto"], ["Miro el código.", "Hecho: cambié panel.html."])
        self.assertEqual(len(evs[3]["texto"]), 5)      # (y no toca los eventos que recibe)

    def test_mensaje_final(self):
        casos = {
            "con fin": (TAREA15, BIEN),
            "sin fin (vuelta cortada): los trozos": ([ev("usuario", "x"), ev("texto", "\n\nvoy "), ev("texto", "por aquí"), ev("error", "se paró")], "voy por aquí"),
            "ya contestó el usuario": (TAREA15 + [ev("usuario", "1 sí, 2 libre")], ""),
            "weave le mandó los tests rojos": (TAREA15 + [ev("usuario", "los tests fallan", automatico=True)], ""),
            "acabó en una herramienta": ([ev("texto", "voy"), ev("herramienta", "terminal")], ""),
            "nada": ([], ""),
        }
        for nombre, (evs, esperado) in casos.items():
            with self.subTest(nombre):
                self.assertEqual(self.js("mensajeFinal(D.evs)", evs=evs), esperado)

    def test_solo_mensaje_es_una_vuelta_sin_cambios(self):
        base = {"estado": "lista", "trabajando": False, "rama": "weave/t15", "diff_mas": 0, "diff_menos": 0}
        casos = {
            "preguntó sin tocar nada": (base, TAREA15, True),
            "con cambios hay algo que revisar": (dict(base, diff_mas=12), TAREA15, False),
            "diff sin calcular no se da por vacío": (dict(base, diff_mas=None, diff_menos=None), TAREA15, False),
            "sin rama (solo conversación)": (dict(base, rama=None, diff_mas=None, diff_menos=None), TAREA15, True),
            "trabajando": (dict(base, trabajando=True), TAREA15, False),
            "en error": (dict(base, estado="error"), TAREA15, False),
            "sin mensaje": (base, [ev("usuario", "x")], False),
            "sin tarea": (None, TAREA15, False),
        }
        for nombre, (t, evs, esperado) in casos.items():
            with self.subTest(nombre):
                self.assertIs(self.js("soloMensaje(D.t,D.evs)", t=t, evs=evs), esperado)

    def test_pregunta_algo(self):
        r = self.js("D.m.map(preguntaAlgo)", m=[BIEN, "Listo. Cambié dos archivos y los tests pasan.", "¿Sigo?", "Hecho.\n¿Lo fusiono?\n", "", None])
        self.assertEqual(r, [True, False, True, True, False, False])


if __name__ == "__main__":
    unittest.main()
