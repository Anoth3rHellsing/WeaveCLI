"""Motor directo: el chat de solo texto contra la API del proveedor, sin Hermes.

Ningún test sale a internet: las peticiones van a un servidor de mentira en este equipo.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from weave import ajustes, directo, ejecutor, proveedores, registro, tareas

CLAVE = "sk-prueba-NO-ES-UNA-CLAVE-123456"
FALSO = [sys.executable, str(Path(__file__).with_name("hermes_falso.py"))]


class Proveedor(BaseHTTPRequestHandler):
    """Imita la API de mensajes de Anthropic y una «chat completions», con respuesta en directo."""
    recibidas = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).recibidas.append({"ruta": self.path, "cabeceras": {k.lower(): v for k, v in self.headers.items()},
                                     "cuerpo": cuerpo})
        ultimo = cuerpo["messages"][-1]["content"]
        if "rechaza" in ultimo:   # un proveedor que devuelve la clave en el error
            dato = json.dumps({"error": {"message": f"invalid key {CLAVE} given"}}).encode()
            self.send_response(401)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(dato)))
            self.end_headers()
            self.wfile.write(dato)
            return
        n = len(cuerpo["messages"])
        if "anthropic" in self.path:
            eventos = [
                {"type": "message_start", "message": {"id": "msg_1", "model": cuerpo["model"], "usage": {
                    "input_tokens": 100, "cache_read_input_tokens": 40, "cache_creation_input_tokens": 10,
                    "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 0}, "output_tokens": 1}}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "no se enseña"}},
                {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "hola, "}},
                {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": f"van {n} mensajes"}},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 25}},
                {"type": "message_stop"}]
        else:
            eventos = [
                {"id": "gen-1", "model": cuerpo["model"], "choices": [{"delta": {"reasoning_content": "no se enseña"}}]},
                {"id": "gen-1", "model": cuerpo["model"], "choices": [{"delta": {"content": "hola, "}}]},
                {"id": "gen-1", "model": cuerpo["model"], "choices": [{"delta": {"content": f"van {n} mensajes"}, "finish_reason": "stop"}]},
                {"id": "gen-1", "model": cuerpo["model"], "choices": [], "usage": {
                    "prompt_tokens": 150, "completion_tokens": 25, "prompt_cache_hit_tokens": 50,
                    "completion_tokens_details": {"reasoning_tokens": 7}}}]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for e in eventos:
            self.wfile.write(f"event: x\ndata: {json.dumps(e)}\n\n".encode())
        if "anthropic" not in self.path:
            self.wfile.write(b"data: [DONE]\n\n")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Proveedor)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.server_close)
        cls.addClassCleanup(cls.srv.shutdown)

    def setUp(self):
        Proveedor.recibidas.clear()
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = self.dir / "weave.db"
        self.sin_env = self.dir / "no-hay.env"
        self.entorno = {directo.PRUEBAS_URL: self.base, "ANTHROPIC_API_KEY": CLAVE, "DEEPSEEK_API_KEY": CLAVE,
                        "OPENROUTER_API_KEY": CLAVE}

    def vuelta(self, texto, proveedor="anthropic", modelo="claude-haiku-5-5", **extra):
        archivo = self.dir / "prompt.md"
        archivo.write_text(texto, encoding="utf-8")
        a = mock.Mock(query_file=str(archivo), provider=proveedor, m=modelo, reasoning=extra.pop("reasoning", "none"),
                      resume=extra.pop("resume", None), db=str(self.db), proyecto="demo",
                      sensible=extra.pop("sensible", False), autorizado=extra.pop("autorizado", []))
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            codigo = directo.vuelta(a, env_file=self.sin_env, entorno=self.entorno)
        lineas = salida.getvalue().splitlines()
        self.assertNotIn(CLAVE, salida.getvalue())            # la clave nunca sale por la salida
        return codigo, lineas, [ejecutor.interpretar(x) for x in lineas]


class TestPeticion(Base):
    def test_que_proveedores_van_sin_hermes(self):
        self.assertEqual(directo.api_de("anthropic"), ("anthropic", "https://api.anthropic.com/v1/messages"))
        self.assertEqual(directo.api_de("deepseek")[0], "openai")
        self.assertEqual(directo.api_de("openrouter")[0], "openai")
        self.assertIsNone(directo.api_de("nous"))             # entra por OAuth: sigue siendo de Hermes
        self.assertIsNone(directo.api_de("no-existe"))
        con = {p["id"]: p["directo"] for p in proveedores.lista(env_file=self.sin_env, entorno={})}
        self.assertEqual((con["anthropic"], con["deepseek"], con["openrouter"], con["nous"]), (True, True, True, False))

    def test_la_peticion_a_anthropic(self):
        cab, cuerpo = directo.peticion("anthropic", "anthropic", "claude-haiku-5-5", [{"role": "user", "content": "x"}], "none", CLAVE)
        self.assertEqual(cab, {"x-api-key": CLAVE, "anthropic-version": "2026-10-21"})
        self.assertEqual(cuerpo["output_config"], {"effort": "low"})        # «none» de Weave: el mínimo que hay
        self.assertTrue(cuerpo["stream"])
        for campo in ("thinking", "temperature", "top_p", "system"):        # nada que la API rechace o que no haga falta
            self.assertNotIn(campo, cuerpo)
        self.assertEqual(directo.peticion("anthropic", "anthropic", "m", [], "xhigh", CLAVE)[1]["output_config"], {"effort": "xhigh"})
        self.assertNotIn("output_config", directo.peticion("anthropic", "anthropic", "m", [], "raro", CLAVE)[1])

    def test_la_peticion_compatible_con_openai(self):
        cab, cuerpo = directo.peticion("openai", "deepseek", "deepseek-flash", [], "high", CLAVE)
        self.assertEqual(cab, {"Authorization": f"Bearer {CLAVE}"})
        self.assertEqual(cuerpo["stream_options"], {"include_usage": True})
        self.assertNotIn("reasoning", cuerpo)                 # no se inventa cómo pedírselo a DeepSeek
        self.assertFalse(directo.esfuerzo_aplicado("openai", "deepseek", "high"))
        self.assertEqual(directo.peticion("openai", "openrouter", "casa/modelo:free", [], "high", CLAVE)[1]["reasoning"], {"effort": "high"})
        self.assertTrue(directo.esfuerzo_aplicado("anthropic", "anthropic", "medium"))

    def test_el_id_de_la_api_sale_de_precios(self):
        self.assertEqual(directo.id_api("claude-haiku-5-5", "anthropic"), "claude-haiku-5-5")
        self.assertEqual(directo.id_api("casa/modelo:free", "openrouter"), "casa/modelo:free")

    def test_el_desvio_de_pruebas_solo_vale_en_este_equipo(self):
        url = "https://api.anthropic.com/v1/messages"
        self.assertEqual(directo._url(url, {directo.PRUEBAS_URL: "http://127.0.0.1:8123"}), "http://127.0.0.1:8123/api.anthropic.com/v1/messages")
        for malo in ("https://malo.example", "http://10.0.0.5:80", "http://127.0.0.1:80@malo.example", "http://localhost:99/x"):
            self.assertEqual(directo._url(url, {directo.PRUEBAS_URL: malo}), url)
        self.assertEqual(directo._url(url, {}), url)

    def test_llamar_lee_el_texto_y_el_uso(self):
        trozos = []
        r = directo.llamar("anthropic", "claude-haiku-5-5", [{"role": "user", "content": "hola"}], "low", trozos.append,
                           env_file=self.sin_env, entorno=self.entorno)
        self.assertEqual((r["texto"], trozos), ("hola, van 1 mensajes", ["hola, ", "van 1 mensajes"]))
        self.assertEqual(r["uso"]["input_tokens"], 100)
        self.assertEqual((r["uso"]["cache_read_tokens"], r["uso"]["cache_write_tokens"], r["uso"]["output_tokens"]), (40, 10, 25))
        self.assertEqual((r["fin"], r["modelo"]), ("end_turn", "claude-haiku-5-5"))
        pet = Proveedor.recibidas[-1]
        self.assertEqual(pet["ruta"], "/api.anthropic.com/v1/messages")
        self.assertEqual(pet["cabeceras"]["x-api-key"], CLAVE)
        r = directo.llamar("deepseek", "deepseek-flash", [{"role": "user", "content": "hola"}], env_file=self.sin_env, entorno=self.entorno)
        self.assertEqual(r["texto"], "hola, van 1 mensajes")
        self.assertEqual((r["uso"]["input_tokens"], r["uso"]["cache_read_tokens"], r["uso"]["output_tokens"], r["uso"]["reasoning_tokens"]),
                         (100, 50, 25, 7))
        self.assertEqual(Proveedor.recibidas[-1]["cabeceras"]["authorization"], f"Bearer {CLAVE}")

    def test_errores_sin_enseñar_la_clave(self):
        with self.assertRaises(directo.ErrorDirecto) as c:
            directo.llamar("anthropic", "claude-haiku-5-5", [{"role": "user", "content": "rechaza"}], env_file=self.sin_env, entorno=self.entorno)
        self.assertIn("ANTHROPIC_API_KEY", str(c.exception))
        self.assertIn("401", str(c.exception))
        self.assertNotIn(CLAVE, str(c.exception))             # el proveedor la devolvió: se tacha
        self.assertIn("***", str(c.exception))
        with self.assertRaises(directo.ErrorDirecto) as c:     # sin clave no hay petición
            directo.llamar("deepseek", "deepseek-flash", [], env_file=self.sin_env, entorno={directo.PRUEBAS_URL: self.base})
        self.assertIn("DEEPSEEK_API_KEY", str(c.exception))
        with self.assertRaises(directo.ErrorDirecto):
            directo.llamar("nous", "x", [], env_file=self.sin_env, entorno=self.entorno)
        self.assertEqual(len(Proveedor.recibidas), 1)

    def test_la_clave_tambien_sale_del_env_de_siempre(self):
        env = self.dir / ".env"
        env.write_text(f"# claves\nexport OTRA=1\nDEEPSEEK_API_KEY='{CLAVE}'\n", encoding="utf-8")
        self.assertEqual(directo.clave("DEEPSEEK_API_KEY", env, {}), CLAVE)
        self.assertIsNone(directo.clave("ANTHROPIC_API_KEY", env, {}))
        self.assertEqual(directo.clave("ANTHROPIC_API_KEY", env, {"ANTHROPIC_API_KEY": " x "}), "x")


class TestVuelta(Base):
    def test_una_vuelta_guarda_la_conversacion_y_apunta_el_uso(self):
        codigo, lineas, ev = self.vuelta("hola")
        self.assertEqual(codigo, 0, lineas)
        self.assertEqual(ev[0][0], "sesion")
        sesion = ev[0][1]
        self.assertTrue(directo.es_sesion(sesion))
        self.assertEqual("".join(t for tipo, t, _ in ev if tipo == "texto"), "hola, van 1 mensajes")
        fin = [e for e in ev if e[0] == "fin"][0]
        self.assertEqual((fin[2]["session_id"], fin[2]["exit_code"]), (sesion, 0))
        self.assertEqual(directo.leer_sesion(self.db, sesion), [{"role": "user", "content": "hola"},
                                                                {"role": "assistant", "content": "hola, van 1 mensajes"}])
        con = registro.conectar(self.db)
        try:
            f = dict(con.execute("SELECT * FROM runs").fetchone())
        finally:
            con.close()
        self.assertEqual((f["proveedor"], f["modelo"], f["proyecto"], f["clase_tarea"], f["sesion_id"]),
                         ("anthropic", "claude-haiku-5-5", "demo", "chat", sesion))
        self.assertEqual((f["tokens_entrada"], f["tokens_cache_lect"], f["tokens_cache_escr_5m"], f["tokens_salida"]), (100, 40, 10, 25))
        self.assertEqual((f["version_hermes"], f["sensible"], f["finish_reason"]), ("directo", 0, "end_turn"))
        self.assertGreater(f["coste_usd"], 0)                 # con los precios de precios.yaml: una estimación
        # la segunda vuelta manda la conversación entera
        codigo, lineas, ev = self.vuelta("¿y ahora?", resume=sesion)
        self.assertEqual(codigo, 0, lineas)
        self.assertEqual("".join(t for tipo, t, _ in ev if tipo == "texto"), "hola, van 3 mensajes")
        self.assertEqual([m["role"] for m in Proveedor.recibidas[-1]["cuerpo"]["messages"]], ["user", "assistant", "user"])
        self.assertEqual(len(directo.leer_sesion(self.db, sesion)), 4)

    def test_un_proyecto_sensible_no_sale_a_quien_no_esta_autorizado(self):
        codigo, lineas, _ = self.vuelta("hola", proveedor="deepseek", modelo="deepseek-flash", sensible=True)
        self.assertEqual(codigo, 1)
        self.assertIn("sensible", "\n".join(lineas))
        self.assertEqual(Proveedor.recibidas, [])             # no llegó a salir nada
        self.assertEqual(self.vuelta("hola", sensible=True)[0], 0)   # Claude por Anthropic, sí
        codigo, lineas, _ = self.vuelta("hola", proveedor="deepseek", modelo="deepseek-flash", sensible=True, autorizado=["deepseek"])
        self.assertEqual(codigo, 0, lineas)                    # lo que el usuario autorizó a mano, también
        con = registro.conectar(self.db)
        try:
            self.assertEqual([r[0] for r in con.execute("SELECT sensible FROM runs")], [1, 1])
        finally:
            con.close()

    def test_errores_de_una_vuelta(self):
        codigo, lineas, _ = self.vuelta("rechaza")
        self.assertEqual(codigo, 1)
        self.assertTrue(lineas[-1].startswith("Motor directo: "), lineas)
        for malo in ("../../etc/passwd", "weave-xyz", "20261220_abcdef"):   # el id acaba en un nombre de archivo
            codigo, lineas, _ = self.vuelta("hola", resume=malo)
            self.assertEqual(codigo, 1, malo)
        self.assertEqual(self.vuelta("hola", modelo="--help")[0], 1)
        self.assertEqual(self.vuelta("hola", resume="weave-" + "0" * 32)[0], 1)   # una sesión que no existe
        self.assertFalse((self.dir / "directo").exists() and list((self.dir / "directo").iterdir()))

    def test_avisa_si_el_esfuerzo_no_viaja(self):
        _, lineas, ev = self.vuelta("hola", proveedor="deepseek", modelo="deepseek-flash", reasoning="high")
        self.assertTrue(any(tipo == "sistema" and "no se aplica" in t for tipo, t, _ in ev), lineas)
        _, lineas, ev = self.vuelta("hola", reasoning="high")
        self.assertFalse(any("no se aplica" in (t or "") for _, t, _ in ev))


class TestEnElEjecutor(Base):
    def setUp(self):
        super().setUp()
        repo = self.dir / "repo"
        repo.mkdir()
        for orden in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "inicio"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *orden], cwd=repo, check=True, capture_output=True)
        self.llamadas = self.dir / "llamadas-hermes.txt"
        parche = mock.patch.dict(os.environ, dict(self.entorno, HERMES_FALSO_LLAMADAS=str(self.llamadas)))
        parche.start()
        self.addCleanup(parche.stop)
        self.ej = ejecutor.Ejecutor(self.db, hermes=FALSO)
        con = tareas.conectar(self.db)
        self.pid = tareas.alta_proyecto(con, repo, "python -c \"print('ok')\"")["id"]
        con.close()

    def tarea(self, tid):
        con = tareas.conectar(self.db)
        try:
            return dict(tareas.tarea(con, tid)), [dict(e) for e in tareas.eventos(con, tid)]
        finally:
            con.close()

    def test_toca(self):
        t = {"tipo": "chat", "proveedor": "deepseek", "sesion_id": None}
        self.assertFalse(directo.toca(t, {"motor_chat": "hermes"}))
        self.assertTrue(directo.toca(t, {"motor_chat": "directo"}))
        self.assertFalse(directo.toca(t, {"motor_chat": "directo"}, imagen="captura.png"))
        self.assertFalse(directo.toca(dict(t, tipo=None), {"motor_chat": "directo"}))          # CODE es de Hermes
        self.assertFalse(directo.toca(dict(t, proveedor="nous"), {"motor_chat": "directo"}))
        # una conversación sigue con el motor con el que empezó, diga lo que diga el ajuste
        self.assertFalse(directo.toca(dict(t, sesion_id="20261220_101010_abc"), {"motor_chat": "directo"}))
        self.assertTrue(directo.toca(dict(t, sesion_id="weave-" + "a" * 32), {"motor_chat": "hermes"}))

    def test_el_ajuste(self):
        self.assertEqual(ajustes.leer(self.db)["motor_chat"], "hermes")
        self.assertEqual(ajustes.guardar({"motor_chat": "directo"}, self.db)["motor_chat"], "directo")
        with self.assertRaises(ValueError):
            ajustes.guardar({"motor_chat": "otro"}, self.db)

    def test_un_chat_entero_sin_hermes(self):
        ajustes.guardar({"motor_chat": "directo"}, self.db)
        tid = self.ej.nueva(self.pid, "hola", tipo="chat", esperar=True)
        t, ev = self.tarea(tid)
        self.assertEqual((t["estado"], t["error"]), ("lista", None), ev)
        self.assertTrue(directo.es_sesion(t["sesion_id"]))
        self.assertIn("hola, van 1 mensajes", "".join(e["texto"] or "" for e in ev if e["tipo"] == "texto"))
        self.assertEqual(Proveedor.recibidas[-1]["ruta"], "/api.deepseek.com/chat/completions")   # el barato de siempre
        self.assertIn("[Weave] Esto es un chat de solo texto", Proveedor.recibidas[-1]["cuerpo"]["messages"][0]["content"])
        self.ej.continuar(tid, "sigue", esperar=True)
        t, ev = self.tarea(tid)
        self.assertEqual((t["estado"], t["vueltas"]), ("lista", 2), ev)
        self.assertEqual(len(Proveedor.recibidas[-1]["cuerpo"]["messages"]), 3)
        self.assertFalse(self.llamadas.exists())              # Hermes no se llamó ni una vez
        con = registro.conectar(self.db)
        try:
            filas = con.execute("SELECT sesion_id, version_hermes, proveedor FROM runs").fetchall()
        finally:
            con.close()
        self.assertEqual([tuple(f) for f in filas], [(t["sesion_id"], "directo", "deepseek")] * 2)
        for e in ev:
            self.assertNotIn(CLAVE, json.dumps(e, ensure_ascii=False, default=str))

    def test_un_error_del_proveedor_se_cuenta_tal_cual(self):
        ajustes.guardar({"motor_chat": "directo"}, self.db)
        tid = self.ej.nueva(self.pid, "rechaza", tipo="chat", esperar=True)
        t, ev = self.tarea(tid)
        self.assertEqual(t["estado"], "error")
        self.assertIn("El motor directo terminó", t["error"])
        textos = " ".join(e["texto"] or "" for e in ev)
        self.assertIn("rechazó la clave DEEPSEEK_API_KEY", textos)
        self.assertNotIn(CLAVE, textos)

    def test_de_fabrica_el_chat_sigue_yendo_por_hermes(self):
        tid = self.ej.nueva(self.pid, "hola", tipo="chat", esperar=True)
        t, _ = self.tarea(tid)
        self.assertEqual(t["estado"], "lista")
        self.assertFalse(directo.es_sesion(t["sesion_id"]))
        self.assertEqual(Proveedor.recibidas, [])
        self.assertTrue(self.llamadas.exists())


if __name__ == "__main__":
    unittest.main()
