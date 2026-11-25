"""Cortar una vuelta a media respuesta (weave/cortar.py), contra un gateway de mentira."""

import base64
import hashlib
import json
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from weave import cortar
from tests.test_ejecutor import FALSO
from tests.test_vida import EPOCA, state_db

TIQUE = "hermes-gateway-ticket.SECRETO-DE-PRUEBA"


class GatewayFalso(threading.Thread):
    """Un servidor WebSocket mínimo que habla como el gateway de Hermes: acepta el saludo, manda
    un evento y un ping antes de contestar, y responde a cada petición JSON-RPC con `respuesta`
    (partida en dos tramas, para probar que el cliente las junta)."""

    def __init__(self, respuesta=None, estado_http="101 Switching Protocols"):
        super().__init__(daemon=True)
        self.respuesta = respuesta or (lambda pedido: {"result": {"status": "terminal", "outcome": "interrupted"}})
        self.estado_http = estado_http
        self.servidor = socket.socket()
        self.servidor.bind(("127.0.0.1", 0))
        self.servidor.listen(1)
        self.url = f"ws://127.0.0.1:{self.servidor.getsockname()[1]}/api/ws"
        self.cabeceras, self.pedidos, self.pong = {}, [], None
        self.start()

    @staticmethod
    def _leer(con, n):
        datos = b""
        while len(datos) < n:
            trozo = con.recv(n - len(datos))
            if not trozo:
                raise OSError("cerrado")
            datos += trozo
        return datos

    def _trama(self, con):
        b0, b1 = self._leer(con, 2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._leer(con, 2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._leer(con, 8))[0]
        assert b1 & 0x80, "el cliente tiene que enmascarar sus tramas"
        m = self._leer(con, 4)
        return b0 & 0x0F, bytes(b ^ m[i % 4] for i, b in enumerate(self._leer(con, n)))

    @staticmethod
    def _enviar(con, opcode, datos, fin=True):
        cab = bytes([(0x80 if fin else 0) | opcode])
        cab += bytes([len(datos)]) if len(datos) < 126 else bytes([126]) + struct.pack(">H", len(datos))
        con.sendall(cab + datos)

    def run(self):
        try:
            con, _ = self.servidor.accept()
        except OSError:
            return
        with con:
            crudo = b""
            while b"\r\n\r\n" not in crudo:
                crudo += con.recv(4096)
            lineas = crudo.decode("latin-1").split("\r\n")
            self.cabeceras = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lineas[1:]) if _}
            acepta = base64.b64encode(hashlib.sha1(
                (self.cabeceras.get("sec-websocket-key", "") + cortar._GUID).encode()).digest()).decode()
            con.sendall((f"HTTP/1.1 {self.estado_http}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         f"Sec-WebSocket-Accept: {acepta}\r\nSec-WebSocket-Protocol: {cortar.PROTOCOLO}\r\n\r\n").encode())
            if not self.estado_http.startswith("101"):
                return
            try:
                while True:
                    opcode, datos = self._trama(con)
                    if opcode == 0x8:
                        return
                    if opcode == 0xA:
                        self.pong = datos
                        continue
                    pedido = json.loads(datos)
                    self.pedidos.append(pedido)
                    self._enviar(con, 0x1, json.dumps({"jsonrpc": "2.0", "method": "event", "params": {"type": "message.delta"}}).encode())
                    self._enviar(con, 0x9, b"sigues-ahi")
                    cuerpo = json.dumps(dict(self.respuesta(pedido), jsonrpc="2.0", id=pedido["id"])).encode()
                    self._enviar(con, 0x1, cuerpo[:10], fin=False)  # partida en dos tramas
                    self._enviar(con, 0x0, cuerpo[10:])
            except OSError:
                return

    def cerrar(self):
        self.servidor.close()


class TestCortar(unittest.TestCase):
    SID = "local-sesion-viva"

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.state = state_db(self.dir / "state.db", [(self.SID, "started", EPOCA)])

    def gateway(self, **kw):
        g = GatewayFalso(**kw)
        self.addCleanup(g.cerrar)
        parche = mock.patch.object(cortar, "tique", return_value=(g.url, [cortar.PROTOCOLO, TIQUE]))
        parche.start()
        self.addCleanup(parche.stop)
        return g

    def test_corta_la_vuelta_viva(self):
        g = self.gateway()
        ok, detalle = cortar.cortar(self.SID, "hermes", self.state)
        self.assertEqual((ok, detalle), (True, "1 vuelta(s) interrumpida(s)"))
        g.join(5)
        self.assertEqual(g.cabeceras["sec-websocket-protocol"], f"{cortar.PROTOCOLO}, {TIQUE}")
        self.assertEqual(g.cabeceras["upgrade"], "websocket")
        self.assertEqual(g.pedidos, [{"jsonrpc": "2.0", "id": 1, "method": "prompt.cancel",
                                      "params": {"session_id": self.SID, "admission_id": f"adm-{self.SID}"}}])
        self.assertEqual(g.pong, b"sigues-ahi")  # contestó al ping que llegó entre medias

    def test_rechazos(self):
        casos = (({"error": {"code": -32000, "message": "stale_generation"}}, "ya había terminado"),
                 ({"error": {"code": -32000, "message": "forbidden"}}, "forbidden"),
                 ({"error": {"message": "x" * 500}}, "x" * 80))
        for respuesta, esperado in casos:
            with self.subTest(esperado=esperado[:20]):
                self.gateway(respuesta=lambda pedido, r=respuesta: r)
                ok, detalle = cortar.cortar(self.SID, "hermes", self.state)
                self.assertFalse(ok)
                self.assertIn(esperado, detalle)
                self.assertNotIn("SECRETO", detalle)

    def test_sin_vuelta_viva_no_llama_al_gateway(self):
        state_db(self.state, [(self.SID, "terminal", EPOCA)])
        with mock.patch.object(cortar, "tique") as tique:
            self.assertEqual(cortar.cortar(self.SID, "hermes", self.state), (False, "no hay ninguna vuelta viva que cortar"))
        tique.assert_not_called()
        self.assertFalse(cortar.cortar(self.SID, "hermes", self.dir / "no-existe.db")[0])

    def test_gateway_que_rechaza_el_saludo(self):
        self.gateway(estado_http="403 Forbidden")
        ok, detalle = cortar.cortar(self.SID, "hermes", self.state)
        self.assertFalse(ok)
        self.assertIn("rechazó la conexión", detalle)
        self.assertNotIn("SECRETO", detalle)

    def test_sin_gateway_o_sin_tique_no_lanza(self):
        with mock.patch.object(cortar, "tique", return_value=("ws://127.0.0.1:9/api/ws", [cortar.PROTOCOLO, TIQUE])):
            ok, detalle = cortar.cortar(self.SID, "hermes", self.state)  # el puerto 9 no escucha
        self.assertFalse(ok)
        self.assertNotIn("SECRETO", detalle)
        ok, detalle = cortar.cortar(self.SID, FALSO, self.state)  # el Hermes falso no sabe dar tiques
        self.assertFalse(ok)
        self.assertIn("gateway", detalle)

    def test_tique(self):
        salida = json.dumps({"state": "ready", "url": "ws://127.0.0.1:1/api/ws", "protocols": [cortar.PROTOCOLO, TIQUE]})
        with mock.patch.object(cortar.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=salida)) as run:
            self.assertEqual(cortar.tique("hermes.exe"), ("ws://127.0.0.1:1/api/ws", [cortar.PROTOCOLO, TIQUE]))
        self.assertEqual(run.call_args[0][0], ["hermes.exe", "gateway", "attach", "--json"])  # sin --start
        for mala in ("no es json", json.dumps({"state": "starting", "url": "x", "protocols": ["a"]}), "{}"):
            with mock.patch.object(cortar.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=mala)), \
                    self.assertRaises(cortar.ErrorCorte):
                cortar.tique("hermes.exe")
        with mock.patch.object(cortar.subprocess, "run", return_value=mock.Mock(returncode=7, stdout="")), \
                self.assertRaises(cortar.ErrorCorte):
            cortar.tique("hermes.exe")


if __name__ == "__main__":
    unittest.main()
