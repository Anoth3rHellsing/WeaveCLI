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
from pathlib import Path

from weave import consulta as _consulta
from weave import precios as _precios
from weave import registro as _registro

RAIZ = Path(__file__).resolve().parent.parent
VISTA = Path(__file__).resolve().parent / "vista" / "panel.html"
DIR_BUGS = RAIZ / "bugs"
def _dir_peliculas():
    """WEAVE_PELICULAS manda; si no, E:\\Weave-comparativa en el equipo original o ~/Weave-comparativa."""
    import os
    if os.environ.get("WEAVE_PELICULAS"):
        return Path(os.environ["WEAVE_PELICULAS"])
    original = Path("E:/Weave-comparativa")
    return original if os.name == "nt" and original.exists() else Path.home() / "Weave-comparativa"


DIR_PELICULAS = _dir_peliculas()
NOMBRE_VALIDO = re.compile(r"^(?!\.)[\w.-]+$")   # nunca «.» ni «..»: es parte de una ruta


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


def servir(puerto=8765, dir_peliculas=DIR_PELICULAS, esperar=0):
    from weave import servidor
    return servidor.servir(puerto, dir_peliculas, esperar=esperar)
