"""Consultas sobre el registro. Uso: python -m weave [hoy|dias N|saldo|cuadre|sombra]

Todas las cifras de coste son ESTIMACIONES a partir de precios.yaml.
"""

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import registro as _registro

URL_SALDO_DEEPSEEK = "https://api.deepseek.com/user/balance"


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def inicio_del_dia_local(dias_atras=0, ahora=None):
    """Medianoche de hace `dias_atras` días. Un `ahora` con zona manda; sin zona es la hora del equipo."""
    ahora = ahora or datetime.now()
    medianoche = ahora.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=dias_atras)
    # La zona se pone DESPUÉS de restar los días: así lleva el desfase de ese día y no el de hoy
    # (con cambio de hora por medio, la ventana empezaba una hora antes o después de la medianoche).
    return medianoche if medianoche.tzinfo else medianoche.astimezone()


def aviso_precios(datos, hoy=None):
    dias = _precios.dias_sin_verificar(datos, hoy)
    if dias > 30:
        return f"AVISO: precios.yaml lleva {dias} días sin verificarse. Revísalo contra las páginas oficiales."
    return None


def tabla_gasto(filas):
    """Texto de la tabla de gasto por proyecto y modelo."""
    if not filas:
        return "Sin llamadas registradas en este periodo."
    cab = ("Proyecto", "Modelo", "Llamadas", "Tok. entrada", "Tok. salida", "Coste est. USD")
    datos = []
    total, sin_precio = 0.0, 0
    for r in filas:
        c = r["coste_usd"]
        total += c or 0
        sin_precio += r["sin_precio"]
        datos.append((r["proyecto"], r["modelo"], str(r["llamadas"]),
                      f"{r['tokens_entrada']:,}", f"{r['tokens_salida']:,}",
                      "sin precio" if c is None else f"{c:.4f}"))
    anchos = [max(len(x) for x in col) for col in zip(cab, *datos)]
    linea = lambda fila: "  ".join(
        v.ljust(a) if i < 2 else v.rjust(a) for i, (v, a) in enumerate(zip(fila, anchos)))
    out = [linea(cab), linea(["-" * a for a in anchos])] + [linea(d) for d in datos]
    out.append(f"\nTotal estimado: {total:.4f} USD")
    if sin_precio:
        out.append(f"{sin_precio} llamada(s) con un modelo que no está en precios.yaml: "
                   "no se suman al total.")
    return "\n".join(out)


def tabla_sombra(filas, fuera=(0, 0.0)):
    """Texto del informe: gasto real contra la elección sombra, por clase."""
    if not filas:
        return "Sin llamadas clasificadas en este periodo."
    cab = ("Clase", "Tareas", "Llamadas", "Real USD", "Sombra USD", "Ahorro", "Sombra elige")
    datos, real, sombra, tareas = [], 0.0, 0.0, 0
    for r in filas:
        real += r["real"]
        sombra += r["sombra"]
        tareas += r["tareas"]
        datos.append((r["clase_tarea"], str(r["tareas"]), str(r["llamadas"]),
                      f"{r['real']:.4f}", f"{r['sombra']:.4f}", f"{r['real'] - r['sombra']:+.4f}",
                      r["elecciones"] or ""))
    anchos = [max(len(x) for x in col) for col in zip(cab, *datos)]
    izq = {0, 6}
    linea = lambda fila: "  ".join(
        v.ljust(a) if i in izq else v.rjust(a) for i, (v, a) in enumerate(zip(fila, anchos)))
    out = [linea(cab), linea(["-" * a for a in anchos])] + [linea(d) for d in datos]
    ahorro = real - sombra
    pct = f" ({ahorro / real:+.1%} del real)" if real else ""
    out += [
        "",
        f"Real: {real:.4f} USD · Sombra: {sombra:.4f} USD · "
        f"La sombra habría ahorrado {ahorro:+.4f} USD{pct} en {tareas} tarea(s).",
        "Es una COTA: reprecia los mismos tokens con el otro modelo y supone que habría",
        "acertado igual. No mide reintentos ni respuestas peores. Ahorro negativo en una",
        "clase = ahí la sombra habría salido más cara.",
    ]
    if fuera[0]:
        out.append(f"Fuera del informe: {fuera[0]} llamada(s) sin clasificar o sin precio "
                   f"({fuera[1]:.4f} USD).")
    return "\n".join(out)


def clave_deepseek(env_file=None):
    """La clave desde el entorno o desde el .env de Hermes. Nunca se imprime."""
    if os.environ.get("DEEPSEEK_API_KEY"):
        return os.environ["DEEPSEEK_API_KEY"]
    env_file = Path(env_file or _proyecto.ruta_state_db().parent / ".env")
    if env_file.exists():
        for linea in env_file.read_text(encoding="utf-8").splitlines():
            k, sep, v = linea.partition("=")
            if sep and k.strip() == "DEEPSEEK_API_KEY":
                return v.strip().strip('"').strip("'") or None
    return None


def leer_saldo(respuesta):
    """{moneda: total} a partir de la respuesta de GET /user/balance."""
    return {b["currency"]: float(b["total_balance"]) for b in respuesta.get("balance_infos", [])}


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirección bloqueada por seguridad", headers, fp)


def pedir_saldo_deepseek(clave):
    req = urllib.request.Request(URL_SALDO_DEEPSEEK, headers={
        "Authorization": f"Bearer {clave}", "Accept": "application/json"})
    with urllib.request.build_opener(_SinRedireccion).open(req, timeout=20) as r:
        return json.load(r)


def texto_fugas(fugas):
    """Aviso en texto de llamadas de proyectos sensibles fuera de Anthropic, o None."""
    if not fugas:
        return None
    out = ["FUGA: proyectos marcados .weave-sensible enviaron datos fuera de Anthropic:"]
    for f in fugas:
        destino = f["modelo"] if f["modelo"].startswith(f["proveedor"] + "/") else f"{f['proveedor']}/{f['modelo']}"
        out.append(f"  - {f['proyecto']}: {f['llamadas']} llamada(s) a {destino} "
                   f"({f['tarea']}), la última {f['ultima'][:16]} UTC")
    out.append("  Usa Claude como modelo principal en esos proyectos: así la visión auxiliar también va a Claude.")
    return "\n".join(out)


def cmd_gasto(con, dias):
    desde = inicio_del_dia_local(dias)
    titulo = "hoy" if dias == 0 else f"desde el {desde:%d-%m-%Y}"
    fugas = texto_fugas(_registro.fugas_sensibles(con, _iso(desde)))
    if fugas:
        print(fugas + "\n")
    print(f"Gasto {titulo} (hora local), por proyecto y modelo. ESTIMACIÓN.\n")
    print(tabla_gasto(_registro.gasto(con, _iso(desde))))


def cmd_sombra(con, dias, excluir=()):
    desde = _iso(inicio_del_dia_local(dias))
    sin = f" Sin: {', '.join(excluir)}." if excluir else ""
    print(f"Modo sombra desde el {inicio_del_dia_local(dias):%d-%m-%Y} (hora local).{sin} ESTIMACIÓN.\n")
    print(tabla_sombra(_registro.sombra_por_clase(con, desde, excluir=excluir),
                       _registro.sin_sombra(con, desde, excluir=excluir)))


def cmd_exito(con, dias):
    """Tasa de éxito por (clase, modelo, esfuerzo), de los intentos de las tareas del cliente."""
    from weave import exito, tareas
    con_t = tareas.conectar()   # prepara la tabla de intentos si la base es anterior a ella
    try:
        desde = _iso(inicio_del_dia_local(dias)) if dias else None
        print(f"Tasa de éxito por clase, modelo y esfuerzo ({'últimos ' + str(dias) + ' días' if dias else 'todo'})\n")
        print(exito.tabla(exito.tasas(con_t, desde)))
    finally:
        con_t.close()
    return 0


def cmd_progreso(ruta_db=None, out=print):
    """Progreso por proyecto, contado sobre tareas verificadas por tests (weave/progreso.py)."""
    from weave import chat, progreso, tareas
    con = tareas.conectar(ruta_db)
    try:
        chats = [p["id"] for p in tareas.proyectos(con) if chat.es_carpeta_de_chat(p["ruta"])]
        out(progreso.tabla(progreso.de_proyectos(con, chats)))
    finally:
        con.close()
    return 0


def cmd_horarios(aplicar=False, ruta=None, hermes=None, hermes_home=None, correr=None, out=print):
    """Valida Instructions/horarios.yaml y enseña los `hermes cron` que haría; con `aplicar`, los ejecuta."""
    from weave import ejecutor, horarios
    try:
        jobs = horarios.leer(ruta or horarios.RUTA)
    except horarios.ErrorHorarios as e:
        out(f"horarios.yaml no vale: {e}")
        return 2
    cmds = horarios.comandos(jobs, horarios.existentes(hermes_home), hermes or ejecutor.HERMES)
    out(horarios.texto_plan(jobs, cmds))
    if not cmds:
        return 0
    if not aplicar:
        out("\nNo he cambiado nada. Para aplicarlo en Hermes: python -m weave horarios --aplicar")
        return 0
    hechos = horarios.aplicar(cmds, **({"correr": correr} if correr else {}))
    for c, codigo, salida in hechos:
        out(f"{'hecho' if codigo == 0 else 'FALLÓ'}: {' '.join(c[c.index('cron'):][:3])}" + (f"\n  {salida}" if codigo else ""))
    if len(hechos) < len(cmds) or hechos[-1][1] != 0:
        out("Me he parado en el primer fallo: lo que venía detrás no se ha tocado.")
        return 1
    out("Los jobs los corre el gateway de Hermes: tiene que estar arrancado (`hermes gateway start`).")
    return 0


def cmd_banco(a, raiz=None, out=print, **opciones):
    """`weave banco lista | correr | informe | importar`: el banco de pruebas de bench/."""
    from weave import banco
    raiz = raiz or banco.RAIZ
    try:
        if a.accion == "lista":
            ts, bs = banco.tareas(raiz), banco.brazos(raiz)
            out(f"{len(ts)} tarea(s) en el banco:")
            for t in ts:
                out(f"  {t['id']} · {t['clase']} · tests: {t['tests']}" + (" · sensible" if t["sensible"] else ""))
            out(f"{len(bs)} brazo(s):")
            for b in bs:
                out(f"  {b['nombre']}: {b['proveedor']} {b['modelo']} · {b['esfuerzo']} · "
                    f"{'con reglas' if b['con_reglas'] else 'sin reglas'}" + (f" · contra {b['contra']}" if b["contra"] else "")
                    + (f"\n    ⚠ {b['falta']}" if b["falta"] else ""))
            hacer, _ = banco.plan(ts, bs, a.veces)
            out(f"Una corrida con --veces {a.veces} son {len(hacer)} ejecuciones. Para fiarse de una diferencia hacen "
                f"falta al menos {banco.MIN_EJECUCIONES} por brazo y tarea.")
            return 0
        if a.accion == "correr":
            ruta, filas = banco.correr(raiz, a.tarea or None, a.brazo or None, a.veces, a.tope, a.semilla, out=out, **opciones)
            out(f"\nResultados en {ruta}\n")
            out(banco.informe(filas, banco.brazos(raiz)))
            return 0
        if a.accion == "informe":
            ruta = a.archivo or banco.ultima_corrida(raiz)
            if not ruta:
                out("Todavía no hay ninguna corrida en bench/resultados/. Lanza una con: python -m weave banco correr")
                return 1
            out(banco.informe(banco.leer_resultados(ruta), banco.brazos(raiz)))
            return 0
        if a.accion == "importar":
            if not a.archivo or not str(a.archivo).isdigit():
                out("Di el número de la tarea: python -m weave banco importar 42")
                return 2
            from weave import tareas as _tareas
            con = _tareas.conectar(opciones.get("ruta_db")) if opciones.get("ruta_db") else _tareas.conectar()
            try:
                destino = banco.importar(con, int(a.archivo), raiz, a.id)
            finally:
                con.close()
            out(f"Tarea del banco creada en {destino}. Revisa su encargo.md y su verificacion/ antes de usarla.")
            return 0
    except (banco.ErrorBanco, ValueError) as e:
        out(f"banco: {e}")
        return 2
    return 2


def cmd_reclasificar(con, proyecto, clase):
    from weave import enrutado as _enrutado
    e, d = _enrutado.leer(), _precios.leer()
    if clase not in e["reglas"]:
        print(f"Clase desconocida: {clase}. Valen: {', '.join(e['reglas'])}.")
        return 1
    n = _registro.reclasificar(con, proyecto, clase,
                               lambda c, u, ts, s: _enrutado.sombra(e, d, c, u, ts, s))
    print(f"{n} llamada(s) de {proyecto} pasan a '{clase}' (motivo: manual), con la sombra recalculada.")
    return 0


def cmd_reiniciar(puerto):
    """Pide al cliente en marcha que se reinicie; si no hay ninguno, lo arranca."""
    req = urllib.request.Request(f"http://127.0.0.1:{puerto}/api/reiniciar", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json", "X-Weave": "1"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print(f"Weave se reinicia ({json.loads(r.read()).get('como')}).")
            return 0
    except urllib.error.HTTPError as e:
        try:
            print("No se reinició: " + json.loads(e.read()).get("error", f"HTTP {e.code}"))
        except ValueError:
            print(f"No se reinició: HTTP {e.code}")
        return 1
    except OSError:
        from weave import reinicio
        print(f"No había un cliente abierto: lo arranco ({reinicio.lanzar_nuevo(puerto)}).")
        return 0


def cmd_workshop(accion, tipo, que):
    from weave import github, modulos, ramas, workshop
    try:
        if accion == "lista":
            c = workshop.catalogo(refrescar=True)
            if c["error"]:
                print(f"Aviso: {c['error']}")
            for titulo, clave in (("Módulos", "modulos"), ("Skills", "skills")):
                print(f"{titulo}:")
                for x in c[clave]:
                    estado = "al día" if x["al_dia"] else "instalado, hay otra versión" if x["instalado"] else "sin instalar"
                    print(f"  {x['id']:28} {x.get('version') or '':8} {estado}")
                if not c[clave]:
                    print("  (nada)")
            return 0
        if not tipo or not que:
            print("Di qué publicar: weave workshop publicar modulo ID  |  weave workshop publicar skill CARPETA")
            return 2
        origen = Path(que) if tipo == "skill" else modulos.Modulos().ruta / que
        r = workshop.publicar(tipo, origen)
        print(f"Publicado {tipo} {r['id']} en {workshop._version.WORKSHOP}" + ("" if r["cambio"] else " (ya estaba igual)") +
              f" · catálogo: {len(r['catalogo']['modulos'])} módulo(s), {len(r['catalogo']['skills'])} skill(s)")
        return 0
    except (workshop.ErrorWorkshop, github.ErrorGitHub, ramas.ErrorGit) as e:
        print(f"Error: {e}")
        return 1


def cmd_version():
    from weave import actualizar
    e = actualizar.estado(forzar=True)
    print(f"Weave {e['local']}")
    if e["error"]:
        print(f"No pude mirar la última versión: {e['error']}")
    elif e["hay"]:
        print(f"Hay una versión nueva: {e['ultima']}. Para ponerla: weave actualizar")
    else:
        print("Estás al día." if e["ultima"] else "Todavía no hay ninguna versión publicada.")
    return 0


def cmd_actualizar(puerto):
    """Por el cliente en marcha (que comprueba las tareas y se reinicia); si no hay ninguno, directo."""
    req = urllib.request.Request(f"http://127.0.0.1:{puerto}/api/actualizar", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json", "X-Weave": "1"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            print("No se actualizó: " + json.loads(e.read()).get("error", f"HTTP {e.code}"))
        except ValueError:
            print(f"No se actualizó: HTTP {e.code}")
        return 1
    except OSError:
        from weave import actualizar, github, ramas
        try:
            d = actualizar.aplicar()
        except (ramas.ErrorGit, github.ErrorGitHub) as e:
            print(f"No se actualizó: {e}")
            return 1
    if d["como"] == "al día":
        print(f"Weave {d['a']}: ya estás al día.")
    else:
        print(f"Weave actualizado de {d['de']} a {d['a']} ({d['como']})." +
              (" El cliente se reinicia solo." if d.get("reinicio") else " Abre Weave para usar la versión nueva."))
    return 0


def cmd_saldo(con):
    clave = clave_deepseek()
    if not clave:
        print("No encuentro DEEPSEEK_API_KEY ni en el entorno ni en el .env de Hermes.")
        return 1
    saldos = leer_saldo(pedir_saldo_deepseek(clave))
    ahora = _iso(datetime.now(timezone.utc))
    for moneda, total in saldos.items():
        previo = _registro.ultimo_saldo(con, "deepseek", moneda)
        _registro.guardar_saldo(con, ahora, "deepseek", moneda, total)
        print(f"Saldo DeepSeek: {total:.2f} {moneda}")
        if previo is None:
            print("  Primera lectura: queda guardada como punto de partida del cuadre.")
            continue
        if total > previo["total"]:
            print(texto_cuadre_saldo(previo["ts_utc"], previo["total"], total, moneda, 0, 0))
            continue
        base = _registro.base_cuadre(con, "deepseek", moneda)
        print(texto_cuadre_saldo(base["ts_utc"], base["total"], total, moneda,
                                 *_registro.gasto_proveedor(con, "deepseek", base["ts_utc"], ahora)))
    return 0


def texto_cuadre_saldo(desde, antes, ahora, moneda, estimado, llamadas):
    gastado = antes - ahora
    if gastado < 0:
        return (f"  El saldo subió {-gastado:.2f} {moneda} desde {desde[:16]} UTC: parece una recarga.\n"
                "  El cuadre vuelve a empezar desde esta lectura.")
    out = [f"  Desde {desde[:16]} UTC el saldo bajó {gastado:.2f} {moneda}.",
           f"  El registro estima {estimado:.4f} USD en {llamadas} llamada(s)."]
    if moneda != "USD":
        out.append(f"  No lo comparo: el saldo está en {moneda} y precios.yaml no tiene tipo de cambio.")
    elif gastado > 0:
        out.append(f"  Diferencia: {estimado - gastado:+.4f} USD ({(estimado - gastado) / gastado:+.1%}).")
    out.append("  DeepSeek da el saldo con 2 decimales (±0.01) y puede tardar minutos en descontar.")
    return "\n".join(out)


def cuadre(con, state_db, desde_utc):
    """Por sesión: coste del registro frente al estimated_cost_usd de Hermes."""
    filas = con.execute(
        "SELECT sesion_id, SUM(coste_usd) AS weave, COUNT(*) AS n FROM runs "
        "WHERE ts_utc >= ? AND sesion_id IS NOT NULL GROUP BY sesion_id", (desde_utc,)).fetchall()
    if not filas:
        return []
    h = sqlite3.connect(f"{Path(state_db).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    try:
        res = []
        for f in filas:
            r = h.execute("SELECT estimated_cost_usd, api_call_count FROM sessions WHERE id = ?",
                          (f["sesion_id"],)).fetchone()
            res.append({"sesion_id": f["sesion_id"], "weave": f["weave"], "llamadas_weave": f["n"],
                        "hermes": r[0] if r else None, "llamadas_hermes": r[1] if r else None})
        return res
    finally:
        h.close()


def cmd_cuadre(con, dias):
    state_db = _proyecto.ruta_state_db()
    res = cuadre(con, state_db, _iso(inicio_del_dia_local(dias)))
    if not res:
        print("Sin sesiones registradas en este periodo.")
        return
    dif = 0
    for r in res:
        w, h = r["weave"], r["hermes"]
        ok = w is not None and h is not None and abs(w - h) <= max(1e-6, 0.01 * h)
        dif += not ok
        print(f"{'ok ' if ok else 'DIF'} {r['sesion_id'][-12:]}  weave={w if w is None else round(w, 6)} "
              f"({r['llamadas_weave']} ll.)  hermes={h if h is None else round(h, 6)} "
              f"({r['llamadas_hermes']} ll.)")
    print(f"\n{len(res) - dif} de {len(res)} sesiones cuadran (margen 1 %). Si alguna no cuadra, "
          "lo primero a mirar son llamadas auxiliares en streaming, que llegan sin tokens.")


def _precio(m):
    if m.get("entrada") is None or m.get("salida") is None:
        return "sin precio"
    return "gratis" if m.get("gratis") else f"{m['entrada']:g} / {m['salida']:g} USD por millón (entrada / salida)"


def cmd_catalogo(refrescar=False, gratis=False, proveedor=None, buscar="", ruta_db=None, bajar=None, out=print,
                 abiertos=False):
    """El catálogo diario de modelos (OpenRouter y models.dev): su estado y, con --gratis,
    --abiertos, --proveedor o --buscar, los modelos. Los precios son los que publica cada fuente."""
    from weave import catalogo
    if refrescar:
        r = catalogo.refrescar(ruta_db, **({"bajar": bajar} if bajar else {}))
        for fuente, x in r.items():
            out(f"{fuente}: " + (f"{x['modelos']} modelos" if x["ok"] else f"no se pudo ({x['error']})"))
    for fuente, e in catalogo.estado(ruta_db).items():
        if not e["ts"]:
            out(f"{fuente}: sin bajar todavía" + (f" (último intento: {e['error']})" if e["error"] else "")
                + ". Prueba: python -m weave catalogo --refrescar")
            continue
        out(f"{fuente}: {e['modelos']} modelos, {e['gratis']} gratuitos, del {e['ts'][:16].replace('T', ' ')} UTC"
            + (" (caducado: tiene más de un día)" if e["caducado"] else "")
            + (f" · el último intento falló: {e['error']}" if e["error"] else ""))
    if gratis or abiertos or proveedor or buscar:
        lista = catalogo.buscar(proveedor or ("openrouter" if gratis or abiertos else None), buscar, gratis, ruta_db,
                                abiertos=abiertos)
        out("")
        for m in lista:
            herr = {True: "", False: " · sin herramientas (solo CHAT)", None: ""}[m.get("herramientas")]
            out(f"  {m['proveedor']}:{m['id']}  —  {_precio(m)}{herr}{' · pesos abiertos' if m.get('abierto') else ''}")
        out(f"\n{len(lista)} modelo(s). Precios publicados por la fuente; el coste que muestre Weave es una estimación.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m weave", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("hoy", help="gasto de hoy por proyecto y modelo")
    d = sub.add_parser("dias", help="gasto de los últimos N días")
    d.add_argument("n", type=int)
    sub.add_parser("saldo", help="saldo de DeepSeek y cuadre contra el registro")
    c = sub.add_parser("cuadre", help="coste por sesión: Weave contra Hermes")
    c.add_argument("--dias", type=int, default=0)
    s = sub.add_parser("sombra", help="gasto real contra la elección sombra, por clase")
    s.add_argument("--dias", type=int, default=7)
    s.add_argument("--excluir", action="append", default=[], metavar="PROYECTO",
                   help="deja fuera un proyecto (repetible), p. ej. weave-pruebas")
    ex = sub.add_parser("exito", help="tasa de éxito (tests en verde) por clase, modelo y esfuerzo")
    ex.add_argument("--dias", type=int, default=0, help="solo los últimos N días (por defecto, todo)")
    sub.add_parser("progreso", help="por proyecto: tareas verificadas por tests (lo único que cuenta como hecho)")
    ho = sub.add_parser("horarios", help="Instructions/horarios.yaml → jobs de cron de Hermes (sin --aplicar, solo lo enseña)")
    ho.add_argument("--aplicar", action="store_true", help="ejecuta los `hermes cron` que hagan falta")
    bn = sub.add_parser("banco", help="banco de pruebas (bench/): lista | correr | informe [ARCHIVO] | importar TAREA")
    bn.add_argument("accion", choices=["lista", "correr", "informe", "importar"])
    bn.add_argument("archivo", nargs="?", help="informe: el .jsonl de una corrida (por defecto, la última); importar: el número de la tarea")
    bn.add_argument("--tarea", action="append", help="correr solo esta tarea (se puede repetir)")
    bn.add_argument("--brazo", action="append", help="correr solo este brazo (se puede repetir)")
    bn.add_argument("--veces", type=int, default=1, help="ejecuciones por tarea y brazo")
    bn.add_argument("--tope", type=float, help="para la corrida al llegar a este gasto estimado, en dólares")
    bn.add_argument("--semilla", type=int, help="para repetir el mismo orden de ejecuciones")
    bn.add_argument("--id", help="importar: el id de la tarea nueva del banco")
    rc = sub.add_parser("reclasificar", help="corrige a mano la clase de un proyecto y recalcula su sombra")
    rc.add_argument("proyecto")
    rc.add_argument("clase")
    pn = sub.add_parser("panel", help="panel web local (solo 127.0.0.1)")
    pn.add_argument("--puerto", type=int, default=8765)
    pn.add_argument("--peliculas", default=None,
                    help="carpeta con un subdirectorio por proyecto que tenga dist/pelicula.html")
    pn.add_argument("--esperar", type=float, default=0, metavar="S",
                    help="si el puerto está ocupado, reintentar hasta S segundos (al reiniciar)")
    rn = sub.add_parser("reiniciar", help="reinicia el cliente (carga el código nuevo); nunca con tareas trabajando")
    rn.add_argument("--puerto", type=int, default=8765)
    sub.add_parser("version", help="la versión de esta copia y la última publicada en GitHub")
    ws = sub.add_parser("workshop", help="la tienda de módulos y skills: lista | publicar modulo ID | publicar skill CARPETA")
    ws.add_argument("accion", choices=["lista", "publicar"])
    ws.add_argument("tipo", nargs="?", choices=["modulo", "skill"])
    ws.add_argument("que", nargs="?", help="id del módulo (en tu proyecto de módulos) o carpeta de la skill")
    ac = sub.add_parser("actualizar", help="trae la última versión de GitHub y reinicia; nunca con tareas trabajando")
    ac.add_argument("--puerto", type=int, default=8765)
    ct = sub.add_parser("catalogo", help="modelos de OpenRouter y models.dev (se refresca solo una vez al día)")
    ct.add_argument("--refrescar", action="store_true", help="bajarlo ahora")
    ct.add_argument("--gratis", action="store_true", help="lista los modelos gratuitos")
    ct.add_argument("--abiertos", action="store_true", help="lista solo los de pesos abiertos (lo dice la fuente)")
    ct.add_argument("--proveedor", default=None, help="lista los de un proveedor de Hermes (p. ej. openrouter, gemini)")
    ct.add_argument("--buscar", default="", metavar="TEXTO")
    ap = sub.add_parser("app", help="el cliente en su propia ventana (pywebview); si falta, el navegador")
    ap.add_argument("--puerto", type=int, default=8765)
    a = p.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "app":
        from weave import app
        return app.abrir(a.puerto)
    if a.cmd == "panel":
        from weave import panel
        return panel.servir(a.puerto, a.peliculas or panel.DIR_PELICULAS, esperar=a.esperar)
    if a.cmd == "reiniciar":
        return cmd_reiniciar(a.puerto)
    if a.cmd == "version":
        return cmd_version()
    if a.cmd == "workshop":
        return cmd_workshop(a.accion, a.tipo, a.que)
    if a.cmd == "actualizar":
        return cmd_actualizar(a.puerto)
    if a.cmd == "catalogo":
        return cmd_catalogo(a.refrescar, a.gratis, a.proveedor, a.buscar, abiertos=a.abiertos)
    if a.cmd == "banco":
        return cmd_banco(a)
    if a.cmd == "horarios":
        return cmd_horarios(a.aplicar)
    aviso = aviso_precios(_precios.leer())
    if aviso:
        print(aviso + "\n")
    con = _registro.conectar()
    try:
        if a.cmd == "saldo":
            return cmd_saldo(con)
        if a.cmd == "cuadre":
            return cmd_cuadre(con, a.dias)
        if a.cmd == "sombra":
            return cmd_sombra(con, a.dias, a.excluir)
        if a.cmd == "progreso":
            return cmd_progreso()
        if a.cmd == "exito":
            return cmd_exito(con, a.dias)
        if a.cmd == "reclasificar":
            return cmd_reclasificar(con, a.proyecto, a.clase)
        return cmd_gasto(con, a.n if a.cmd == "dias" else 0)
    finally:
        con.close()
