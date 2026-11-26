"""Reiniciar el cliente (automejora): cómo se lanza el nuevo, la espera del puerto y la API."""

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from weave import ejecutor, reinicio, servidor, tareas
from tests.test_ejecutor import FALSO
from tests.test_ramas import _repo

XML = ('<?xml version="1.0" encoding="UTF-16"?><Task><Settings>'
       '<MultipleInstancesPolicy>{}</MultipleInstancesPolicy></Settings></Task>')


class _Resultado:
    def __init__(self, codigo=0, salida=b""):
        self.returncode, self.stdout = codigo, salida


class TestLanzar(unittest.TestCase):
    def test_tarea_en_cola(self):
        for politica, esperado in (("Queue", True), ("IgnoreNew", False)):
            with self.subTest(politica=politica), mock.patch.object(
                    reinicio.subprocess, "run",
                    return_value=_Resultado(0, b"\xff\xfe" + XML.format(politica).encode("utf-16-le"))):
                self.assertEqual(reinicio._tarea_en_cola(), esperado)
        with mock.patch.object(reinicio.subprocess, "run", return_value=_Resultado(1)):
            self.assertFalse(reinicio._tarea_en_cola())  # no hay tarea programada

    def test_con_tarea_en_cola_la_usa(self):
        with mock.patch.object(reinicio.os, "name", "nt"), \
                mock.patch.object(reinicio, "_tarea_en_cola", return_value=True), \
                mock.patch.object(reinicio.subprocess, "run", return_value=_Resultado(0)) as run, \
                mock.patch.object(reinicio, "_suelto") as suelto:
            self.assertEqual(reinicio.lanzar_nuevo(8765), "tarea programada (en cola)")
        self.assertEqual(run.call_args[0][0], ["schtasks", "/run", "/tn", reinicio.TAREA])
        suelto.assert_not_called()

    def test_sin_tarea_lanza_un_proceso_que_espera(self):
        with mock.patch.object(reinicio, "_tarea_en_cola", return_value=False), \
                mock.patch.object(reinicio.sys, "platform", "win32"), \
                mock.patch.object(reinicio.subprocess, "Popen") as popen, \
                mock.patch.object(reinicio.Path, "home", return_value=Path(tempfile.mkdtemp())):
            self.assertEqual(reinicio.lanzar_nuevo(9123), "proceso suelto")
        cmd = popen.call_args[0][0]
        # Siempre por el guardián: si el cliente nuevo no arranca, lo levanta en modo seguro o con una copia de rescate.
        self.assertEqual(cmd[-6:], [str(reinicio.RAIZ / "guardian.py"), "panel", "--puerto", "9123", "--esperar", str(reinicio.ESPERA)])
        self.assertEqual(Path(popen.call_args[1]["cwd"]), reinicio.RAIZ)

    def test_desde_una_copia_de_rescate_se_arranca_la_instalacion_de_verdad(self):
        rota = Path(tempfile.mkdtemp())
        (rota / "guardian.py").write_text("# el de la instalación que se repara\n", encoding="utf-8")
        with mock.patch.dict(reinicio.os.environ, {"WEAVE_REPARAR": str(rota)}):
            raiz, orden = reinicio.orden_de_arranque(8765, 20, "python")
        self.assertEqual((raiz, orden), (rota, ["python", "-X", "utf8", "-u", str(rota / "guardian.py"), "panel", "--puerto", "8765", "--esperar", "20"]))
        sin = Path(tempfile.mkdtemp())            # una instalación anterior al guardián: como antes
        with mock.patch.dict(reinicio.os.environ, {"WEAVE_REPARAR": str(sin)}):
            self.assertEqual(reinicio.orden_de_arranque(8765, 0, "python")[1][4:7], ["-m", "weave", "panel"])


class TestEnlazar(unittest.TestCase):
    def test_espera_a_que_se_libere_el_puerto(self):
        viejo = servidor.Servidor(("127.0.0.1", 0), servidor.Manejador)
        puerto = viejo.server_address[1]
        self.assertIsNone(servidor.enlazar(puerto, 0))  # ocupado y sin esperar
        threading.Timer(1.0, viejo.server_close).start()  # el viejo lo suelta al segundo
        t0 = time.monotonic()
        nuevo = servidor.enlazar(puerto, 5)
        try:
            self.assertIsNotNone(nuevo)
            self.assertGreater(time.monotonic() - t0, 0.8)
        finally:
            nuevo.server_close()


class TestAPI(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.db = self.dir / "weave.db"
        self.apagados = []
        prueba = self

        class M(servidor.Manejador):
            ruta_db = self.db
            ejecutor = ejecutor.Ejecutor(self.db, hermes=FALSO)

            def _apagar_luego(self, espera=0.8):
                prueba.apagados.append(espera)  # en la prueba no se apaga nada

        self.srv = servidor.Servidor(("127.0.0.1", 0), M)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def reiniciar(self):
        req = urllib.request.Request(self.url + "/api/reiniciar", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-Weave": "1"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            cuerpo = json.loads(e.read())
            e.close()
            return e.code, cuerpo

    def test_no_reinicia_con_tareas_trabajando(self):
        con = tareas.conectar(self.db)
        pid = tareas.alta_proyecto(con, str(_repo(self.dir)))["id"]
        tid = tareas.crear(con, pid, "algo", {"proveedor": "anthropic", "modelo": "x", "esfuerzo": "low"})
        tareas.actualizar(con, tid, estado="trabajando")
        with mock.patch.object(servidor._reinicio, "lanzar_nuevo") as lanzar:
            st, r = self.reiniciar()
            self.assertEqual(st, 400)
            self.assertIn(f"#{tid}", r["error"])
            lanzar.assert_not_called()
            tareas.actualizar(con, tid, estado="lista")
            lanzar.return_value = "proceso suelto"
            st, r = self.reiniciar()
        con.close()
        self.assertEqual((st, r["como"]), (200, "proceso suelto"))
        lanzar.assert_called_once_with(self.srv.server_address[1])
        self.assertEqual(len(self.apagados), 1)

    def test_comando_reiniciar(self):
        from weave import consulta
        with mock.patch.object(servidor._reinicio, "lanzar_nuevo", return_value="proceso suelto"):
            self.assertEqual(consulta.main(["reiniciar", "--puerto", str(self.srv.server_address[1])]), 0)
        self.assertEqual(len(self.apagados), 1)


if __name__ == "__main__":
    unittest.main()
