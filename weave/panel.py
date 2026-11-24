"""Panel local de Weave: python -m weave panel [--puerto 8765] [--peliculas DIR]

Servidor con la librería estándar, solo en 127.0.0.1. La fuente de verdad es
data/weave.db; la página (weave/vista/panel.html) es solo una vista.

Rutas:
  GET  /                    la página
  GET  /api/resumen         datos en JSON (?excluir=a,b deja proyectos fuera del informe sombra)
  GET  /peli/<proyecto>     dist/pelicula.html de <peliculas>/<proyecto>, si existe
  POST /api/paquete         guarda bugs y valoraciones en un único paquete Markdown en bugs/
"""

import json
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from weave import consulta as _consulta
from weave import precios as _precios
from weave import registro as _registro

RAIZ = Path(__file__).resolve().parent.parent
VISTA = Path(__file__).resolve().parent / "vista" / "panel.html"
DIR_BUGS = RAIZ / "bugs"
DIR_PELICULAS = Path("E:/Weave-comparativa")
NOMBRE_VALIDO = re.compile(r"^[\w.-]+$")


def _f(x):
    return float(x) if x is not None else None


def resumen(con, excluir=(), dir_peliculas=DIR_PELICULAS, ahora=None, hoy=None):
    """Todo lo que pinta el panel, como dict serializable."""
    ahora = ahora or datetime.now()
    desde_hoy = _consulta._iso(_consulta.inicio_del_dia_local(0, ahora))
    desde_semana = _consulta._iso(_consulta.inicio_del_dia_local(6, ahora))

    hoy_filas = [dict(r) for r in _registro.gasto(con, desde_hoy)]
    semana = [dict(r) for r in _registro.gasto(con, desde_semana)]

    sombra = [dict(r) for r in _registro.sombra_por_clase(con, desde_semana, excluir=excluir)]
    real = sum(r["real"] for r in sombra)
    somb = sum(r["sombra"] for r in sombra)
    fuera = _registro.sin_sombra(con, desde_semana, excluir=excluir)

    proyectos = []
    for r in con.execute(
            """SELECT proyecto,
                      GROUP_CONCAT(DISTINCT modelo) AS modelos,
                      COUNT(*) AS llamadas,
                      COUNT(DISTINCT CASE WHEN sesion_madre IS NULL THEN turno_id END) AS tareas,
                      SUM(COALESCE(tokens_entrada, 0)) AS entrada,
                      SUM(COALESCE(tokens_cache_lect, 0)) AS cache_lect,
                      SUM(COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0)) AS cache_escr,
                      SUM(COALESCE(tokens_salida, 0)) AS salida,
                      SUM(COALESCE(tokens_razon, 0)) AS razon,
                      SUM(coste_usd) AS coste,
                      SUM(coste_sombra) AS coste_sombra,
                      MIN(ts_utc) AS inicio, MAX(ts_utc) AS fin
               FROM runs WHERE ts_utc >= ? GROUP BY proyecto ORDER BY coste DESC""",
            (desde_semana,)):
        p = dict(r)
        ini = datetime.fromisoformat(p["inicio"])
        fin = datetime.fromisoformat(p["fin"])
        p["minutos"] = round((fin - ini).total_seconds() / 60, 1)
        total_in = p["entrada"] + p["cache_lect"] + p["cache_escr"]
        p["acierto_cache"] = round(p["cache_lect"] / total_in, 3) if total_in else None
        nombre = p["proyecto"]
        p["pelicula"] = bool(NOMBRE_VALIDO.match(nombre or "")) and \
            (Path(dir_peliculas) / nombre / "dist" / "pelicula.html").is_file()
        proyectos.append(p)

    saldo = _registro.ultimo_saldo(con, "deepseek", "USD")
    datos_precios = _precios.leer()
    return {
        "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "aviso_precios": _consulta.aviso_precios(datos_precios, hoy),
        "version_precios": str(datos_precios.get("version")),
        "hoy": {"total": sum(r["coste_usd"] or 0 for r in hoy_filas), "filas": hoy_filas},
        "semana": {"total": sum(r["coste_usd"] or 0 for r in semana)},
        "saldo": {"total": saldo["total"], "ts": saldo["ts_utc"]} if saldo else None,
        "sombra": {"filas": sombra, "real": real, "sombra": somb, "ahorro": real - somb,
                   "fuera": {"llamadas": fuera[0], "coste": fuera[1]}, "excluidos": list(excluir)},
        "proyectos": proyectos,
        "fugas": [dict(f) for f in _registro.fugas_sensibles(con, desde_semana)],
        "paquetes": len(list(DIR_BUGS.glob("paquete-*.md"))) if DIR_BUGS.exists() else 0,
    }


def _limpio(texto, largo=4000):
    return str(texto or "").replace("\r", "").strip()[:largo]


def escribir_paquete(datos, dir_bugs=DIR_BUGS, ahora=None):
    """Un único Markdown con todos los bugs y valoraciones del envío. Devuelve la ruta."""
    ahora = ahora or datetime.now()
    dir_bugs = Path(dir_bugs)
    dir_bugs.mkdir(parents=True, exist_ok=True)
    ruta = dir_bugs / f"paquete-{ahora:%Y%m%d-%H%M%S}.md"
    bugs = [b for b in (datos.get("bugs") or []) if _limpio(b.get("que"))]
    lineas = [f"# Paquete de bugs · {ahora:%d-%m-%Y %H:%M}", "",
              f"Enviado desde el panel de Weave. Bugs: {len(bugs)}.", ""]
    if bugs:
        lineas.append("## Bugs")
        for i, b in enumerate(bugs, 1):
            lineas += ["", f"### {i}. {_limpio(b.get('que'), 200).splitlines()[0]}",
                       f"- Gravedad: {_limpio(b.get('gravedad'), 20) or 'sin indicar'}",
                       f"- Dónde: {_limpio(b.get('donde'), 200) or 'sin indicar'}"]
            detalle = _limpio(b.get("que"))
            if "\n" in detalle:
                lineas += ["", detalle]
    else:
        lineas.append("Sin bugs: el usuario dijo que no vio ninguno.")
    valoradas = []
    for proyecto, v in (datos.get("valoraciones") or {}).items():
        if not NOMBRE_VALIDO.match(proyecto):
            continue
        nota = str(v.get("nota") or "")
        nota = int(nota) if nota.isdigit() and 1 <= int(nota) <= 5 else None
        comentario = _limpio(v.get("comentario"), 600)
        if nota or comentario:  # una valoración vacía no se escribe
            valoradas.append(f"- **{proyecto}**: {f'{nota}/5' if nota else 'sin nota'}."
                             f"{' ' + comentario if comentario else ''}")
    preferida = _limpio(datos.get("preferida"), 80)
    if valoradas or preferida:
        lineas += ["", "## Valoración de calidad", *valoradas]
        if preferida:
            lineas.append(f"- Preferida: {preferida}")
    if _limpio(datos.get("notas")):
        lineas += ["", "## Notas", "", _limpio(datos.get("notas"))]
    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return ruta


class Manejador(BaseHTTPRequestHandler):
    server_version = "WeavePanel/0.1"
    ruta_db = _registro.RUTA_DB
    dir_peliculas = DIR_PELICULAS
    dir_bugs = DIR_BUGS

    def log_message(self, *_):  # silencio en la consola
        pass

    def _enviar(self, codigo, cuerpo, tipo="application/json; charset=utf-8"):
        datos = cuerpo if isinstance(cuerpo, bytes) else cuerpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(datos)

    def _json(self, codigo, obj):
        self._enviar(codigo, json.dumps(obj, ensure_ascii=False, default=str))

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            return self._enviar(200, VISTA.read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/resumen":
            excluir = [p for p in parse_qs(url.query).get("excluir", [""])[0].split(",") if p]
            con = _registro.conectar(self.ruta_db)
            try:
                return self._json(200, resumen(con, excluir, self.dir_peliculas))
            finally:
                con.close()
        if url.path.startswith("/peli/"):
            nombre = unquote(url.path[len("/peli/"):]).strip("/")
            archivo = Path(self.dir_peliculas) / nombre / "dist" / "pelicula.html"
            if NOMBRE_VALIDO.match(nombre) and archivo.is_file():
                return self._enviar(200, archivo.read_bytes(), "text/html; charset=utf-8")
            return self._enviar(404, "No hay película para ese proyecto.", "text/plain; charset=utf-8")
        return self._enviar(404, "No encontrado.", "text/plain; charset=utf-8")

    def do_POST(self):
        if urlparse(self.path).path != "/api/paquete":
            return self._enviar(404, "No encontrado.", "text/plain; charset=utf-8")
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > 200_000:
            return self._json(413, {"error": "demasiado grande"})
        try:
            datos = json.loads(self.rfile.read(largo) or b"{}")
        except json.JSONDecodeError:
            return self._json(400, {"error": "JSON no válido"})
        ruta = escribir_paquete(datos, self.dir_bugs)
        return self._json(200, {"ok": True, "paquete": ruta.relative_to(RAIZ).as_posix()
                                if ruta.is_relative_to(RAIZ) else ruta.as_posix()})


def servir(puerto=8765, dir_peliculas=DIR_PELICULAS):
    Manejador.dir_peliculas = Path(dir_peliculas)
    srv = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
    print(f"Panel de Weave en http://127.0.0.1:{puerto}  (Ctrl+C para parar)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
