"""Cortar una vuelta de Hermes a media respuesta.

La marca de parada (weave/vida.py) solo actúa en la siguiente herramienta: una respuesta
larga sigue generándose, y cobrándose, hasta que acaba. El gateway de Hermes sí admite
cortar una vuelta en el acto, pero solo por su WebSocket:

1. `hermes gateway attach --json` da la URL y un tique de un solo uso (caduca a los 30 s).
2. Se abre el WebSocket `/api/ws` con los subprotocolos `hermes-gateway-v1` y el del tique.
3. Por cada admisión viva de la sesión (tabla `session_admissions` del state.db) se manda
   `prompt.cancel {session_id, admission_id}`: el gateway interrumpe esa vuelta.

Es la interfaz que usan los propios clientes de Hermes 0.23 (hermes_cli/gateway_client.py):
no se toca su núcleo. Cliente WebSocket mínimo con la librería estándar (RFC 6455, sin
extensiones). Si algo falla, no pasa nada grave: queda la marca de parada, que hace que la
vuelta termine en su siguiente herramienta.

El tique es una credencial: nunca se escribe en registros, eventos ni mensajes de error.
"""

import base64
import hashlib
import json
import os
import socket
import sqlite3
import ssl
import struct
import subprocess
import time
from urllib.parse import urlsplit

from weave import vida as _vida

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PROTOCOLO = "hermes-gateway-v1"
MAX_MENSAJE = 16 * 1024 * 1024


class ErrorCorte(RuntimeError):
    pass


def tique(hermes, timeout=20):
    """(url, [subprotocolos]) del gateway en marcha, o ErrorCorte. No arranca ningún gateway:
    si no hay uno, tampoco hay vuelta que cortar."""
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    try:
        r = subprocess.run([*base, "gateway", "attach", "--json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ErrorCorte(f"no pude pedir acceso al gateway ({type(e).__name__})")
    if r.returncode != 0:
        raise ErrorCorte(f"el gateway no dio acceso (código {r.returncode})")
    try:
        d = json.loads(r.stdout)
        url, protocolos = d["url"], [str(p) for p in d["protocols"]]
    except (ValueError, KeyError, TypeError):
        raise ErrorCorte("no entendí la respuesta de `hermes gateway attach`")
    if d.get("state") not in (None, "ready") or not protocolos:
        raise ErrorCorte(f"el gateway no está listo ({d.get('state')})")
    return url, protocolos


class WebSocket:
    """Lo justo de RFC 6455 para un cliente: textos enteros, ping/pong y cierre."""

    def __init__(self, url, protocolos, timeout=10):
        u = urlsplit(url)
        if u.scheme not in ("ws", "wss") or not u.hostname:
            raise ErrorCorte("URL de gateway no válida")
        puerto = u.port or (443 if u.scheme == "wss" else 80)
        try:
            self.sock = socket.create_connection((u.hostname, puerto), timeout=timeout)
            if u.scheme == "wss":
                self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=u.hostname)
        except OSError as e:
            raise ErrorCorte(f"no pude conectar con el gateway ({type(e).__name__})")
        self.resto = b""
        clave = base64.b64encode(os.urandom(16)).decode()
        ruta = (u.path or "/") + (f"?{u.query}" if u.query else "")
        pedido = (f"GET {ruta} HTTP/1.1\r\nHost: {u.hostname}:{puerto}\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Key: {clave}\r\nSec-WebSocket-Version: 13\r\n"
                  f"Sec-WebSocket-Protocol: {', '.join(protocolos)}\r\n\r\n")
        try:
            self.sock.sendall(pedido.encode("ascii"))
            cabecera = self._hasta(b"\r\n\r\n").decode("latin-1")
        except OSError as e:
            self.cerrar()
            raise ErrorCorte(f"el gateway cortó el saludo ({type(e).__name__})")
        lineas = cabecera.split("\r\n")
        campos = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lineas[1:]) if _}
        esperado = base64.b64encode(hashlib.sha1((clave + _GUID).encode()).digest()).decode()
        if " 101 " not in lineas[0] + " " or campos.get("sec-websocket-accept") != esperado:
            self.cerrar()
            raise ErrorCorte(f"el gateway rechazó la conexión ({lineas[0][:60]})")
        self.protocolo = campos.get("sec-websocket-protocol")

    def _hasta(self, marca):
        while marca not in self.resto:
            trozo = self.sock.recv(65536)
            if not trozo:
                raise OSError("conexión cerrada")
            self.resto += trozo
            if len(self.resto) > 65536:
                raise OSError("cabecera demasiado larga")
        cab, _, self.resto = self.resto.partition(marca)
        return cab

    def _leer(self, n):
        while len(self.resto) < n:
            trozo = self.sock.recv(max(65536, n - len(self.resto)))
            if not trozo:
                raise OSError("conexión cerrada")
            self.resto += trozo
        datos, self.resto = self.resto[:n], self.resto[n:]
        return datos

    def _trama(self, opcode, datos=b""):
        mascara = os.urandom(4)
        n = len(datos)
        cab = bytes([0x80 | opcode])
        if n < 126:
            cab += bytes([0x80 | n])
        elif n < 65536:
            cab += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            cab += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(cab + mascara + bytes(b ^ mascara[i % 4] for i, b in enumerate(datos)))

    def enviar(self, texto):
        self._trama(0x1, texto.encode("utf-8"))

    def recibir(self):
        """El siguiente mensaje de texto entero. Contesta los ping; OSError si se cierra."""
        partes, total = [], 0
        while True:
            b0, b1 = self._leer(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._leer(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._leer(8))[0]
            mascara = self._leer(4) if b1 & 0x80 else None
            total += n
            if total > MAX_MENSAJE:
                raise OSError("mensaje demasiado grande")
            datos = self._leer(n)
            if mascara:
                datos = bytes(b ^ mascara[i % 4] for i, b in enumerate(datos))
            opcode = b0 & 0x0F
            if opcode == 0x8:
                raise OSError("el gateway cerró la conexión")
            if opcode == 0x9:
                self._trama(0xA, datos)
                total -= n
                continue
            if opcode == 0xA:
                total -= n
                continue
            partes.append(datos)
            if b0 & 0x80:  # FIN
                return b"".join(partes).decode("utf-8", errors="replace")

    def cerrar(self):
        try:
            self._trama(0x8, struct.pack(">H", 1000))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def rpc(ws, numero, metodo, params, timeout=15):
    """Una petición JSON-RPC y su respuesta (se saltan los eventos que lleguen entre medias).
    Devuelve (resultado, None) o (None, motivo del rechazo)."""
    ws.enviar(json.dumps({"jsonrpc": "2.0", "id": numero, "method": metodo, "params": params}))
    fin = time.monotonic() + timeout
    while True:
        queda = fin - time.monotonic()
        if queda <= 0:
            raise OSError("el gateway no contestó a tiempo")
        ws.sock.settimeout(queda)
        try:
            trama = json.loads(ws.recibir())
        except ValueError:
            continue
        if not isinstance(trama, dict) or trama.get("id") != numero:
            continue
        if "error" in trama:
            error = trama["error"] if isinstance(trama["error"], dict) else {}
            motivo = error.get("message") or (error.get("data") or {}).get("reason") or "rechazada"
            return None, str(motivo)[:80]
        return trama.get("result", {}), None


def cortar(sesion_id, hermes, state_db=None):
    """Interrumpe ya la vuelta en curso (y lo que haya en cola) de esa sesión.

    Devuelve (True, detalle) si el gateway aceptó el corte de alguna admisión, (False, motivo)
    si no había nada que cortar o no se pudo. Nunca lanza: es un extra sobre la marca de parada."""
    try:
        vivas = _vida.admisiones_vivas(sesion_id, state_db)
        if not vivas:
            return False, "no hay ninguna vuelta viva que cortar"
        url, protocolos = tique(hermes)
        ws = WebSocket(url, protocolos)
        try:
            if ws.protocolo != PROTOCOLO:
                return False, "el gateway habla otro protocolo"
            cortadas, motivos = 0, []
            for i, (admision, estado) in enumerate(vivas, 1):
                resultado, motivo = rpc(ws, i, "prompt.cancel", {"session_id": sesion_id, "admission_id": admision})
                if motivo is None:
                    cortadas += 1
                elif motivo != "stale_generation":  # stale: esa vuelta ya había terminado
                    motivos.append(motivo)
            if cortadas:
                return True, f"{cortadas} vuelta(s) interrumpida(s)"
            return False, "el gateway no aceptó el corte: " + (", ".join(motivos) or "ya había terminado")
        finally:
            ws.cerrar()
    except ErrorCorte as e:
        return False, str(e)
    except sqlite3.Error:
        return False, "no pude leer el estado de Hermes"
    except (OSError, ValueError) as e:
        return False, f"fallo de conexión con el gateway ({type(e).__name__})"
