"""Secciones del panel (chat, code, upgrades): lógica pura con node y conexión con el HTML."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")


def _texto():
    return HTML.read_text(encoding="utf-8")


def _bloque():
    t = _texto()
    return t[t.index("/*secciones:ini*/"):t.index("/*secciones:fin*/")]


def _node(js):
    with tempfile.TemporaryDirectory() as d:
        ruta = Path(d) / "t.js"
        ruta.write_text(js, encoding="utf-8")
        return subprocess.run([NODE, str(ruta)], capture_output=True, text=True, timeout=30)


class TestConexion(unittest.TestCase):
    def test_tres_secciones_en_la_barra_y_ninguna_opcion_weave_en_el_selector(self):
        t = _texto()
        for s in ("chat", "code", "upgrades"):
            self.assertIn(f'<button data-s="{s}">', t)
        self.assertNotIn('<option value="weave">', t)
        self.assertNotIn("setModo", t)
        self.assertNotIn("weave-modo-", t)  # la vista de una tarea ya no se guarda aparte: sale de su sección

    def test_arranca_en_chat_y_en_una_tarea_nueva(self):
        t = _texto()
        self.assertIn("sec:'chat'", t)
        boot = t[t.index("async function boot()"):]
        self.assertIn("ruta('');show();await recargarTareas()", boot)
        self.assertNotIn("await seguirHash()", boot)  # no reabre la última tarea por el hash

    def test_cada_pestana_abre_tarea_nueva(self):
        t = _texto()
        self.assertIn("const irSeccion=s=>nueva(s);", t)
        self.assertIn("irSeccion(b.dataset.s)", t)
        nueva = t[t.index("function nueva(sec)"):].split("\n", 1)[0]
        self.assertIn("S.act=null;S.t=null", nueva)

    def test_el_chat_se_crea_como_tipo_chat_sin_enrutar(self):
        t = _texto()
        i = t.index("if(!tt&&S.sec==='chat')")
        trozo = t[i:t.index("const weave=!tt&&esWeave()")]
        self.assertIn("api('POST','/api/tareas',{tipo:'chat'", trozo)
        # no pasa por la tabla de enrutado: solo pregunta, como chat, si su modelo está en hora pico
        self.assertEqual(trozo.count("/api/enrutar"), 1)
        self.assertIn("api('POST','/api/enrutar',{tipo:'chat'", trozo)

    def test_las_listas_piden_su_seccion(self):
        t = _texto()
        self.assertNotIn("api('GET','/api/tareas')", t)
        self.assertIn("qs=new URLSearchParams({seccion:S.sec})", t)

    def test_un_chat_no_dice_programando_ni_revisar(self):
        t = _texto()
        lbl = re.search(r"const LBL_CHAT=(\{[^}]*\})", t).group(1)
        self.assertNotIn("PROGRAMANDO", lbl)
        self.assertNotIn("REVISAR", lbl)
        for k in ("modelo:", "ok:"):   # «modelo»: delante va quién responde (CLAUDE, DEEPSEEK, GEMINI…)
            self.assertIn(k, lbl)
        # la cabecera y el estado de la vista code salen de la misma función
        self.assertIn("S.vista==='sesion'?etiqueta(S.t,st)", t)
        self.assertIn("&gt;&gt; ${etiqueta(tt,st)}", t)

    @unittest.skipUnless(NODE, "node no está instalado")
    def test_etiqueta_de_chat_y_de_code(self):
        t = _texto()
        trozos = [re.search(r"const LBL=\{[^}]*\};", t).group(0), re.search(r"const LBL_CHAT=\{[^}]*\};", t).group(0),
                  t[t.index("/*colores:ini*/"):t.index("/*colores:fin*/")],
                  "const abierta=e=>e==='preparando'||e==='trabajando';",
                  t[t.index("/*mensajes:ini*/"):t.index("/*mensajes:fin*/")],
                  re.search(r"function etiqueta\(t,st\)\{.*\}", t).group(0)]
        evs = [{"tipo": "usuario", "texto": "hola"}, {"tipo": "texto", "texto": "¿Sigo?"}]
        casos = [({"tipo": "chat", "estado": "lista", "trabajando": False, "rama": None}, "ok", "LISTO"),
                 ({"tipo": "chat", "estado": "trabajando", "trabajando": True, "rama": None,
                   "proveedor": "deepseek", "modelo": "deepseek-flash"}, "modelo", "DEEPSEEK RESPONDE"),
                 ({"tipo": "chat", "estado": "trabajando", "trabajando": True, "rama": None,
                   "proveedor": "openrouter", "modelo": "google/gemini-3:free"}, "modelo", "GEMINI RESPONDE"),
                 ({"tipo": "chat", "estado": "error", "trabajando": False, "rama": None}, "decision", "REQUIERE DECISION"),
                 ({"tipo": None, "estado": "lista", "trabajando": False, "rama": "weave/t1", "diff_mas": 0, "diff_menos": 0},
                  "ok", "ESPERA TU RESPUESTA"),
                 ({"tipo": None, "estado": "lista", "trabajando": False, "rama": "weave/t1", "diff_mas": 3, "diff_menos": 0},
                  "ok", "LISTA PARA REVISAR"),
                 ({"tipo": None, "estado": "trabajando", "trabajando": True, "rama": "weave/t1",
                   "proveedor": "anthropic", "modelo": "claude-opus-5-5"}, "modelo", "CLAUDE PROGRAMANDO"),
                 ({"tipo": None, "estado": "trabajando", "trabajando": True, "rama": "weave/t1",
                   "proveedor": "alibaba", "modelo": "qwen-max"}, "modelo", "QWEN PROGRAMANDO")]
        js = "\n".join(trozos) + f"\nconst S={{evs:{json.dumps(evs)}}};\nconst C={json.dumps(casos)};\n" \
             "console.log(JSON.stringify(C.map(([t,st])=>etiqueta(t,st))))\n"
        r = _node(js)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [c[2] for c in casos])


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def test_el_script_del_panel_compila(self):
        t = _texto()
        js = re.search(r"<script>(.*)</script>", t, re.S).group(1)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "panel.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, "--check", str(ruta)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def _correr(self, estado, cuerpo):
        r = _node(f"const S={json.dumps(estado)};\n{_bloque()}\n{cuerpo}\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_modo_sale_de_la_seccion_de_la_tarea(self):
        m = "console.log(JSON.stringify(modo()))"
        self.assertEqual(self._correr({"sec": "chat", "t": None}, m), "chat")
        self.assertEqual(self._correr({"sec": "code", "t": None}, m), "code")
        self.assertEqual(self._correr({"sec": "upgrades", "t": None}, m), "code")
        self.assertEqual(self._correr({"sec": "code", "t": {"seccion": "chat"}}, m), "chat")
        self.assertEqual(self._correr({"sec": "chat", "t": {"seccion": "upgrades"}}, m), "code")

    def test_url_de_tareas_lleva_la_seccion(self):
        r = self._correr({"sec": "upgrades"}, "console.log(JSON.stringify([urlTareas(),urlTareas({q:'a b'})]))")
        self.assertEqual(r, ["/api/tareas?seccion=upgrades", "/api/tareas?seccion=upgrades&q=a+b"])

    def test_ciclo_de_secciones(self):
        r = self._correr({}, "console.log(JSON.stringify(['chat','code','upgrades','cine'].map(s=>siguienteSec(s,['cine']))))")
        self.assertEqual(r, ["code", "upgrades", "cine", "chat"])     # las tres fijas y, si está instalado, el módulo cine
        r = self._correr({}, "console.log(JSON.stringify(['chat','code','upgrades','cine'].map(s=>siguienteSec(s))))")
        self.assertEqual(r, ["code", "upgrades", "chat", "chat"])     # cine desinstalado: el ciclo no pasa por él


if __name__ == "__main__":
    unittest.main()
