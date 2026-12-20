"""Banco de pruebas propio (fase 5 de PLAN.md): las mismas tareas, con varias configuraciones.

Sirve para decidir con datos y no con impresiones: ¿unas reglas (ponytail u otras) abaratan de
verdad?, ¿en qué modelo?, ¿a costa de los tests? El formato de `bench/` está en `bench/README.md`.

- **Tarea** (`bench/tareas/<id>/`): `encargo.md` (lo que se le pide al modelo), `tarea.yaml`
  (clase, comando de tests), `base/` (el proyecto de partida) y `verificacion/` (los tests que
  deciden, en su ruta dentro del proyecto).
- **Brazo** (`bench/brazos.yaml`): un modelo con su esfuerzo y, si acaso, un archivo de reglas que
  se antepone al encargo. Cada brazo se compara con su `contra` (el brazo de control).
- **Ejecución**: una copia de `base/` en una carpeta temporal con su propio git (nunca el proyecto
  de verdad), Hermes con el modelo del brazo, los tests de `verificacion/` repuestos al acabar (el
  modelo no puede retocarlos) y una fila en `bench/resultados/<corrida>.jsonl`.

El gasto de cada ejecución es el del registro (`runs`, por la sesión de Hermes): una ESTIMACIÓN,
y solo existe si el plugin de Weave está cargado en Hermes. Sin registro, la fila lo dice y no
entra en las medianas de coste. El informe compara por pares (misma tarea, brazo contra control)
y nunca decide solo.
"""

import json
import random
import re
import shutil
import statistics
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proveedores as _proveedores
from weave import ramas as _ramas
from weave import registro as _registro

RAIZ = Path(__file__).resolve().parent.parent / "bench"
# Ejecuciones por brazo para fiarse de una comparación: el mínimo que exige ponytail a sus propios
# cambios de reglas (docs/investigacion.md, «al menos 6 ejecuciones por brazo»).
MIN_EJECUCIONES = 6
TIEMPO_MAX = 1800           # s por ejecución
MAX_ARCHIVOS_BASE = 2000    # al importar: un banco no es una copia de seguridad del proyecto
MAX_BYTES_BASE = 20_000_000
SEPARADOR = "\n\n---\n\n"   # entre las reglas del brazo y el encargo
_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_SI = {"si", "sí", "true", "1", "yes"}
_TEST = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$")


class ErrorBanco(ValueError):
    pass


def _yaml(ruta):
    try:
        return _precios.leer(ruta)
    except (OSError, ValueError) as e:
        raise ErrorBanco(f"{ruta}: {e}")


def _archivos(carpeta):
    """Rutas relativas (con /) de los archivos de una carpeta, ordenadas."""
    carpeta = Path(carpeta)
    return sorted(p.relative_to(carpeta).as_posix() for p in carpeta.rglob("*") if p.is_file())


def tareas(raiz=RAIZ):
    """Las tareas del banco, validadas: [{id, ruta, encargo, clase, tests, sensible, ocultos, verificacion}]."""
    carpeta = Path(raiz) / "tareas"
    if not carpeta.is_dir():
        return []
    out = []
    for d in sorted(p for p in carpeta.iterdir() if p.is_dir()):
        if not _ID.fullmatch(d.name):
            raise ErrorBanco(f"«{d.name}»: el id de una tarea va en minúsculas, con números, guiones y puntos.")
        encargo = d / "encargo.md"
        if not encargo.is_file() or not encargo.read_text(encoding="utf-8").strip():
            raise ErrorBanco(f"{d.name}: falta encargo.md (lo que se le pide al modelo).")
        meta = _yaml(d / "tarea.yaml") if (d / "tarea.yaml").is_file() else {}
        if not str(meta.get("tests") or "").strip():
            raise ErrorBanco(f"{d.name}: tarea.yaml tiene que decir el comando de tests (`tests: …`). Sin tests no se mide nada.")
        if not (d / "base").is_dir():
            raise ErrorBanco(f"{d.name}: falta la carpeta base/ (el proyecto de partida).")
        verificacion = _archivos(d / "verificacion") if (d / "verificacion").is_dir() else []
        if not verificacion:
            raise ErrorBanco(f"{d.name}: falta verificacion/ con los tests que deciden si la tarea está hecha.")
        out.append({"id": d.name, "ruta": d, "encargo": encargo.read_text(encoding="utf-8").strip(),
                    "clase": str(meta.get("clase") or "sin-clase"), "tests": str(meta["tests"]).strip(),
                    "sensible": str(meta.get("sensible") or "").lower() in _SI,
                    "ocultos": str(meta.get("tests_ocultos") or "").lower() in _SI, "verificacion": verificacion})
    return out


def brazos(raiz=RAIZ, datos_precios=None):
    """Los brazos de bench/brazos.yaml: [{nombre, proveedor, modelo, esfuerzo, reglas, contra, falta}].
    `reglas` es el texto que se antepone al encargo (None en un brazo sin reglas). `falta` dice por
    qué el brazo no se puede correr todavía (su archivo de reglas no existe), o None."""
    raiz = Path(raiz)
    ruta = raiz / "brazos.yaml"
    if not ruta.is_file():
        raise ErrorBanco(f"Falta {ruta}: di ahí qué configuraciones se comparan (ver bench/README.md).")
    datos = _yaml(ruta)
    datos_precios = datos_precios or _precios.leer()
    referencia = datos.get("referencia")
    out = []
    for nombre, b in datos.items():
        if not isinstance(b, dict):
            continue
        if not _ID.fullmatch(str(nombre)):
            raise ErrorBanco(f"brazo «{nombre}»: el nombre va en minúsculas, con números y guiones.")
        try:
            ref = _enrutado.referencia(str(b.get("modelo") or ""), datos_precios)
            if not ref:
                raise ValueError(f"no conozco el modelo «{b.get('modelo')}»")
            proveedor, modelo = _enrutado.resolver(datos_precios, ref[1], ref[0])
            esfuerzo = _enrutado.razonamiento(str(b.get("esfuerzo") or ""))
        except (ValueError, KeyError) as e:
            raise ErrorBanco(f"brazo «{nombre}»: {e}")
        reglas = falta = None
        if b.get("reglas"):
            r = (raiz / str(b["reglas"])).resolve()
            if raiz.resolve() not in r.parents:
                raise ErrorBanco(f"brazo «{nombre}»: las reglas tienen que estar dentro de bench/.")
            if r.is_file() and r.read_text(encoding="utf-8").strip():
                reglas = r.read_text(encoding="utf-8").strip()
            else:
                falta = f"no existe {b['reglas']} (las reglas de este brazo las pones tú: ver bench/README.md)"
        out.append({"nombre": str(nombre), "proveedor": proveedor, "modelo": modelo, "esfuerzo": esfuerzo,
                    "reglas": reglas, "con_reglas": bool(b.get("reglas")), "falta": falta,
                    "contra": str(b.get("contra") or referencia or "") or None})
    nombres = {b["nombre"] for b in out}
    if not out:
        raise ErrorBanco(f"{ruta} no define ningún brazo.")
    for b in out:
        if b["contra"] == b["nombre"]:
            b["contra"] = None
        elif b["contra"] and b["contra"] not in nombres:
            raise ErrorBanco(f"brazo «{b['nombre']}»: se compara contra «{b['contra']}», que no existe.")
    return out


# ---------------------------------------------------------------- una ejecución

def _copiar(origen, destino, archivos=None):
    origen, destino = Path(origen), Path(destino)
    for rel in (archivos if archivos is not None else _archivos(origen)):
        (destino / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origen / rel, destino / rel)


def preparar(tarea, destino):
    """Deja en `destino` la copia de trabajo de la tarea, con su propio git. Devuelve el commit base."""
    destino = Path(destino)
    _copiar(tarea["ruta"] / "base", destino)
    if not tarea["ocultos"]:
        _copiar(tarea["ruta"] / "verificacion", destino)
    _ramas.git("init", "-q", "-b", "main", cwd=destino)
    # cachés y entornos no son trabajo del modelo: fuera del recuento, sin tocar el proyecto
    (destino / ".git" / "info").mkdir(exist_ok=True)
    (destino / ".git" / "info" / "exclude").write_text(_ramas.GITIGNORE_BASE, encoding="utf-8")
    _ramas.git("config", "user.name", "Banco de Weave", cwd=destino)
    _ramas.git("config", "user.email", "banco@localhost", cwd=destino)
    _ramas.git("add", "-A", cwd=destino)
    _ramas.git("commit", "-q", "--allow-empty", "-m", f"Banco: {tarea['id']}", cwd=destino)
    return _ramas.git("rev-parse", "HEAD", cwd=destino).stdout.strip()


def base_en_verde(tarea):
    """True si los tests de verificación ya pasan sobre la base, sin hacer nada: esa tarea no
    mide nada (o sus tests no comprueban lo que se pide)."""
    with tempfile.TemporaryDirectory(prefix="weave-banco-") as tmp:
        _copiar(tarea["ruta"] / "base", tmp)
        _copiar(tarea["ruta"] / "verificacion", tmp)
        return _ramas.correr_tests(tmp, tarea["tests"])[0]


def prompt(tarea, brazo):
    return (brazo["reglas"] + SEPARADOR if brazo["reglas"] else "") + tarea["encargo"]


def comando(brazo, archivo_prompt, hermes):
    """El mismo `hermes chat` que usa el cliente para una tarea, con el modelo y el esfuerzo del brazo."""
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    return [*base, "chat", "--query-file", str(archivo_prompt), "--provider", brazo["proveedor"], "-m", brazo["modelo"],
            "--reasoning", _enrutado.razonamiento(brazo["esfuerzo"]), "--format", "stream-json"]


def _gasto(ruta_db, sesion_id, espera=0.0):
    """Lo que el registro tiene de esa sesión (y sus subagentes): coste estimado, llamadas y tokens.
    El plugin escribe desde el gateway: si aún no hay nada, se espera un poco."""
    vacio = {"coste_usd": None, "llamadas": 0, "sin_precio": 0, "tokens_salida": None, "tokens": None}
    if not sesion_id:
        return vacio
    limite = time.monotonic() + espera
    while True:
        con = _registro.conectar(ruta_db) if ruta_db else _registro.conectar()
        try:
            f = con.execute(
                "SELECT COALESCE(SUM(coste_usd), 0), COUNT(*), COALESCE(SUM(coste_usd IS NULL), 0), "
                "COALESCE(SUM(tokens_salida), 0), COALESCE(SUM(COALESCE(tokens_entrada, 0) + COALESCE(tokens_cache_lect, 0) "
                "+ COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0) + COALESCE(tokens_salida, 0)), 0) "
                "FROM runs WHERE sesion_id = ? OR sesion_madre = ?", (sesion_id, sesion_id)).fetchone()
        finally:
            con.close()
        if f[1] or time.monotonic() >= limite:
            break
        time.sleep(0.5)
    if not f[1]:
        return vacio
    return {"coste_usd": f[0], "llamadas": f[1], "sin_precio": f[2], "tokens_salida": f[3], "tokens": f[4]}


def _lineas(carpeta, base, excluir):
    """(archivos, añadidas, quitadas) de lo que hizo el modelo, sin contar los tests de verificación."""
    _ramas.git("add", "-A", cwd=carpeta, check=False)
    salida = _ramas.git("diff", "--cached", "--numstat", base, cwd=carpeta, check=False).stdout
    archivos = mas = menos = 0
    for linea in salida.splitlines():
        a, b, ruta = (linea.split("\t") + ["", "", ""])[:3]
        if ruta in excluir:
            continue
        archivos += 1
        mas += int(a) if a.isdigit() else 0
        menos += int(b) if b.isdigit() else 0
    return archivos, mas, menos


def correr_una(tarea, brazo, n=1, hermes=None, ruta_db=None, trabajo=None, tiempo_max=TIEMPO_MAX,
               espera_registro=5.0, conservar=False):
    """Una ejecución: copia de trabajo nueva, Hermes, tests de verificación y medidas. Devuelve la fila."""
    from weave import ejecutor as _ejecutor
    _proveedores.exigir(brazo["proveedor"], tarea["sensible"])   # lo sensible, solo a los permitidos
    if brazo["falta"]:
        raise ErrorBanco(f"brazo «{brazo['nombre']}»: {brazo['falta']}")
    fila = {"tarea": tarea["id"], "clase": tarea["clase"], "brazo": brazo["nombre"], "n": n,
            "proveedor": brazo["proveedor"], "modelo": brazo["modelo"], "esfuerzo": brazo["esfuerzo"],
            "con_reglas": brazo["con_reglas"], "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "error": None, "tests_ok": None, "sesion_id": None, "herramientas": 0}
    raiz_trabajo = Path(tempfile.mkdtemp(prefix="weave-banco-", dir=trabajo))
    carpeta = raiz_trabajo / f"banco-{tarea['id']}-{brazo['nombre']}-{n}"
    carpeta.mkdir()
    try:
        base = preparar(tarea, carpeta)
        archivo = raiz_trabajo / "encargo.txt"    # fuera de la copia de trabajo: no ensucia el diff
        archivo.write_text(prompt(tarea, brazo), encoding="utf-8")
        t0 = time.monotonic()
        try:
            r = subprocess.run(comando(brazo, archivo, hermes or _ejecutor.HERMES), cwd=str(carpeta), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=tiempo_max, stdin=subprocess.DEVNULL)
            salida, codigo = r.stdout or "", r.returncode
        except subprocess.TimeoutExpired as e:
            salida, codigo = (e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else e.stdout) or "", None
            fila["error"] = f"pasó de {tiempo_max} s y se cortó"
        except FileNotFoundError:
            raise ErrorBanco("No encuentro Hermes en este equipo.")
        fila["duracion_s"] = round(time.monotonic() - t0, 1)
        for linea in salida.splitlines():
            ev = _ejecutor.interpretar(linea)
            if not ev:
                continue
            if ev[0] == "herramienta":
                fila["herramientas"] += 1
            elif ev[0] == "sesion":
                fila["sesion_id"] = ev[1] or fila["sesion_id"]
            elif ev[0] == "fin":
                fila["sesion_id"] = (ev[2] or {}).get("session_id") or fila["sesion_id"]
                if (ev[2] or {}).get("exit_code") not in (0, None) and not fila["error"]:
                    fila["error"] = f"Hermes acabó con el código {ev[2]['exit_code']}"
        if codigo not in (0, None) and not fila["error"]:
            fila["error"] = f"Hermes salió con el código {codigo}"
        if fila["sesion_id"] and codigo is None:   # se cortó por tiempo: que no siga usando herramientas
            try:
                from weave import vida as _vida
                _vida.marcar_parada(fila["sesion_id"], ruta_db, motivo="banco: tiempo agotado")
            except Exception:
                pass
        _copiar(tarea["ruta"] / "verificacion", carpeta)   # los tests que deciden, tal como son en el banco
        fila["archivos"], fila["lineas_mas"], fila["lineas_menos"] = _lineas(carpeta, base, set(tarea["verificacion"]))
        ok, salida_tests = _ramas.correr_tests(carpeta, tarea["tests"])
        fila["tests_ok"] = bool(ok)
        fila["tests_salida"] = salida_tests[-1500:]
        fila.update(_gasto(ruta_db, fila["sesion_id"], espera_registro))
    finally:
        if conservar:
            fila["carpeta"] = str(carpeta)
        else:
            _ramas._borrar_arbol(raiz_trabajo)
    return fila


# ---------------------------------------------------------------- una corrida

def plan(lista_tareas, lista_brazos, veces=1, semilla=None):
    """Las ejecuciones de una corrida, barajadas (para que la hora del día —la tarifa pico de
    DeepSeek, la caché— no favorezca a un brazo), y lo que se salta con su porqué."""
    hacer, saltadas = [], []
    for t in lista_tareas:
        for b in lista_brazos:
            if b["falta"]:
                saltadas.append((t["id"], b["nombre"], b["falta"]))
            elif not _proveedores.permitido(b["proveedor"], t["sensible"]):
                saltadas.append((t["id"], b["nombre"], f"tarea sensible: solo sale a {_proveedores.nombres_sensibles()}"))
            else:
                hacer += [(t, b, n) for n in range(1, veces + 1)]
    random.Random(semilla).shuffle(hacer)
    return hacer, saltadas


def correr(raiz=RAIZ, solo_tareas=None, solo_brazos=None, veces=1, tope_usd=None, semilla=None, salida=None,
           out=print, **opciones):
    """Corre el banco y va guardando una fila por ejecución en bench/resultados/<corrida>.jsonl.
    Con `tope_usd`, para cuando el gasto estimado de la corrida llega ahí (lo que no tiene precio
    cuenta cero). Devuelve (ruta del archivo, filas)."""
    raiz = Path(raiz)
    ts, bs = tareas(raiz), brazos(raiz)
    for nombre, pedidos, hay in (("tarea", solo_tareas, {t["id"] for t in ts}), ("brazo", solo_brazos, {b["nombre"] for b in bs})):
        for p in pedidos or ():
            if p not in hay:
                raise ErrorBanco(f"No hay ningún {nombre} «{p}» en el banco.")
    ts = [t for t in ts if not solo_tareas or t["id"] in solo_tareas]
    bs = [b for b in bs if not solo_brazos or b["nombre"] in solo_brazos]
    if not ts:
        raise ErrorBanco("El banco no tiene tareas (bench/tareas/). Mira bench/README.md.")
    semilla = semilla if semilla is not None else int(time.time())
    hacer, saltadas = plan(ts, bs, veces, semilla)
    for tid, bn, porque in saltadas:
        out(f"se salta {tid} · {bn}: {porque}")
    corrida = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    ruta = Path(salida) if salida else raiz / "resultados" / f"{corrida}.jsonl"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    filas, gastado = [], 0.0
    with ruta.open("a", encoding="utf-8") as f:
        for i, (t, b, n) in enumerate(hacer, 1):
            if tope_usd is not None and gastado >= tope_usd:
                out(f"Tope de ${tope_usd:.2f} alcanzado (gasto estimado ${gastado:.4f}): quedan {len(hacer) - i + 1} ejecuciones sin hacer.")
                break
            out(f"[{i}/{len(hacer)}] {t['id']} · {b['nombre']} · {n}")
            try:
                fila = correr_una(t, b, n, **opciones)
            except _ramas.ErrorGit as e:
                fila = {"tarea": t["id"], "clase": t["clase"], "brazo": b["nombre"], "n": n, "error": f"git: {e}", "tests_ok": None}
            fila.update(corrida=corrida, semilla=semilla)
            f.write(json.dumps(fila, ensure_ascii=False) + "\n")
            f.flush()
            filas.append(fila)
            gastado += fila.get("coste_usd") or 0.0
            out("    " + linea_fila(fila))
    return ruta, filas


def linea_fila(f):
    if f.get("error"):
        return f"ERROR: {f['error']}"
    coste = "sin registro de gasto" if f.get("coste_usd") is None else f"${f['coste_usd']:.4f} est."
    return (f"tests {'en verde' if f.get('tests_ok') else 'en rojo'} · {coste} · {f.get('tokens_salida') or 0} tokens de salida · "
            f"+{f.get('lineas_mas', 0)}/-{f.get('lineas_menos', 0)} líneas · {f.get('duracion_s', 0)} s")


# ---------------------------------------------------------------- informe

def leer_resultados(ruta):
    filas = []
    for n, linea in enumerate(Path(ruta).read_text(encoding="utf-8").splitlines(), 1):
        if linea.strip():
            try:
                filas.append(json.loads(linea))
            except ValueError:
                raise ErrorBanco(f"{ruta}, línea {n}: no es JSON.")
    return filas


def ultima_corrida(raiz=RAIZ):
    archivos = sorted((Path(raiz) / "resultados").glob("*.jsonl"))
    return archivos[-1] if archivos else None


def _mediana(valores):
    valores = [v for v in valores if v is not None]
    return statistics.median(valores) if valores else None


def _pares(filas, brazo, contra, campo):
    """Por cada tarea que tienen los dos brazos: mediana del brazo / mediana del control en `campo`."""
    def por_tarea(nombre):
        d = {}
        for f in filas:
            if f["brazo"] == nombre and not f.get("error") and f.get(campo) is not None:
                d.setdefault(f["tarea"], []).append(f[campo])
        return {t: statistics.median(v) for t, v in d.items()}
    a, c = por_tarea(brazo), por_tarea(contra)
    return [a[t] / c[t] for t in sorted(a) if t in c and c[t] > 0]


def resumen(filas, definicion=None):
    """{brazos: [...], pares: [...]} de unas filas. `definicion` (los brazos de brazos.yaml) dice
    contra quién se compara cada uno; sin ella no hay pares."""
    def de_brazo(nombre, clase=None):
        return [f for f in filas if f["brazo"] == nombre and (clase is None or f.get("clase") == clase)]

    out = {"brazos": [], "pares": []}
    for nombre in sorted({f["brazo"] for f in filas}):
        fs = de_brazo(nombre)
        validas = [f for f in fs if not f.get("error")]
        verdes = sum(1 for f in validas if f.get("tests_ok"))
        con_gasto = [f for f in validas if f.get("coste_usd") is not None]
        out["brazos"].append({
            "brazo": nombre, "modelo": next((f.get("modelo") for f in fs if f.get("modelo")), None),
            "esfuerzo": next((f.get("esfuerzo") for f in fs if f.get("esfuerzo")), None),
            "ejecuciones": len(fs), "errores": len(fs) - len(validas), "tests_ok": verdes,
            "tasa": verdes / len(validas) if validas else None,
            "coste_mediano": _mediana(f["coste_usd"] for f in con_gasto),
            "coste_total": sum(f["coste_usd"] for f in con_gasto) if con_gasto else None,
            "salida_mediana": _mediana(f.get("tokens_salida") for f in con_gasto),
            "lineas_mediana": _mediana(f.get("lineas_mas") for f in validas),
            "duracion_mediana": _mediana(f.get("duracion_s") for f in validas),
            "sin_gasto": len(validas) - len(con_gasto), "sin_precio": sum(f.get("sin_precio") or 0 for f in con_gasto),
            "por_tarea_min": min((sum(1 for f in validas if f["tarea"] == t) for t in {f["tarea"] for f in fs}), default=0),
        })
    tasas = {b["brazo"]: b["tasa"] for b in out["brazos"]}
    for d in definicion or ():
        if not d.get("contra") or d["nombre"] not in tasas or d["contra"] not in tasas:
            continue
        for clase in [None, *sorted({f.get("clase") for f in filas if f.get("clase")})]:
            fs = [f for f in filas if clase is None or f.get("clase") == clase]
            coste = _pares(fs, d["nombre"], d["contra"], "coste_usd")
            if clase is not None and not coste:
                continue

            def tasa(nombre):
                v = [f for f in fs if f["brazo"] == nombre and not f.get("error")]
                return sum(1 for f in v if f.get("tests_ok")) / len(v) if v else None
            ta, tc = tasa(d["nombre"]), tasa(d["contra"])
            out["pares"].append({
                "brazo": d["nombre"], "contra": d["contra"], "clase": clase, "tareas": len(coste),
                "razon_coste": _mediana(coste), "mas_barato": sum(1 for r in coste if r < 1), "mas_caro": sum(1 for r in coste if r > 1),
                "razon_salida": _mediana(_pares(fs, d["nombre"], d["contra"], "tokens_salida")),
                "razon_lineas": _mediana(_pares(fs, d["nombre"], d["contra"], "lineas_mas")),
                "tasa": ta, "tasa_contra": tc})
    return out


def _pct(x):
    return "—" if x is None else f"{x * 100:.0f}%"


def _razon(x):
    return "—" if x is None else f"{(x - 1) * 100:+.1f}%"


def informe(filas, definicion=None):
    """El informe en Markdown. Dice lo que se midió y lo que falta; la decisión es del usuario."""
    r = resumen(filas, definicion)
    lineas = ["# Banco de pruebas: informe", "",
              f"{len(filas)} ejecuciones · {len({f['tarea'] for f in filas})} tareas · {len(r['brazos'])} brazos. "
              "El coste es una **estimación** (registro de Weave y `precios.yaml`).", "",
              "| Brazo | Modelo · esfuerzo | Ejec. | Errores | Tests en verde | Coste mediano (est.) | Salida mediana | Líneas añadidas | Duración |",
              "|---|---|---|---|---|---|---|---|---|"]
    for b in r["brazos"]:
        lineas.append(
            f"| {b['brazo']} | {b['modelo'] or '—'} · {b['esfuerzo'] or '—'} | {b['ejecuciones']} | {b['errores']} | "
            f"{b['tests_ok']} ({_pct(b['tasa'])}) | {'—' if b['coste_mediano'] is None else '$%.4f' % b['coste_mediano']} | "
            f"{'—' if b['salida_mediana'] is None else '%.0f tok' % b['salida_mediana']} | "
            f"{'—' if b['lineas_mediana'] is None else '%.0f' % b['lineas_mediana']} | "
            f"{'—' if b['duracion_mediana'] is None else '%.0f s' % b['duracion_mediana']} |")
    if r["pares"]:
        lineas += ["", "## Por pares (misma tarea: brazo contra su control)", "",
                   "Mediana, tarea a tarea, de lo que cambia el brazo respecto al control. Negativo = menos que el control.", "",
                   "| Brazo | Contra | Clase | Tareas | Coste (est.) | Más barato / más caro | Tokens de salida | Líneas | Tests en verde |",
                   "|---|---|---|---|---|---|---|---|---|"]
        for p in r["pares"]:
            lineas.append(
                f"| {p['brazo']} | {p['contra']} | {p['clase'] or 'todas'} | {p['tareas']} | {_razon(p['razon_coste'])} | "
                f"{p['mas_barato']} / {p['mas_caro']} | {_razon(p['razon_salida'])} | {_razon(p['razon_lineas'])} | "
                f"{_pct(p['tasa'])} contra {_pct(p['tasa_contra'])} |")
    avisos = []
    for b in r["brazos"]:
        if b["por_tarea_min"] < MIN_EJECUCIONES:
            avisos.append(f"`{b['brazo']}`: hay tareas con {b['por_tarea_min']} ejecución(es) válidas; con menos de "
                          f"{MIN_EJECUCIONES} por brazo la diferencia puede ser ruido.")
        if b["sin_gasto"]:
            avisos.append(f"`{b['brazo']}`: {b['sin_gasto']} ejecución(es) sin registro de gasto (¿el plugin de Weave está "
                          "cargado en Hermes?): no entran en el coste.")
        if b["sin_precio"]:
            avisos.append(f"`{b['brazo']}`: {b['sin_precio']} llamada(s) sin precio conocido: cuentan cero.")
    for d in definicion or ():
        otro = next((x for x in definicion if x["nombre"] == d.get("contra")), None)
        if otro and (otro["proveedor"], otro["modelo"]) != (d["proveedor"], d["modelo"]):
            avisos.append(f"`{d['nombre']}` se compara con `{otro['nombre']}`, que usa otro modelo: la diferencia mezcla "
                          "el efecto de las reglas con el del modelo.")
    if avisos:
        lineas += ["", "## Antes de decidir", ""] + [f"- {a}" for a in avisos]
    lineas += ["", "La decisión de dónde quedan activas unas reglas (por clase y por modelo) es tuya: este informe solo mide."]
    return "\n".join(lineas)


# ---------------------------------------------------------------- importar una tarea ya resuelta

def es_test(ruta):
    return bool(_TEST.search(ruta.lower()))


def importar(con, tarea_id, raiz=RAIZ, nuevo_id=None):
    """Convierte una tarea ya resuelta del cliente (tests en verde) en una tarea del banco:
    `base/` es el proyecto en el commit del que salió su rama, `verificacion/` los tests que la
    tarea añadió o cambió, y `encargo.md` lo que pidió el usuario. Devuelve la carpeta creada."""
    from weave import tareas as _tareas
    t = _tareas.tarea(con, tarea_id)
    if not t:
        raise ErrorBanco(f"No hay ninguna tarea #{tarea_id}.")
    if t["sensible"]:
        raise ErrorBanco("Esa tarea es de un proyecto sensible: su código no se copia al banco, que se versiona con Weave.")
    if not t["tests_ok"]:
        raise ErrorBanco("Esa tarea no acabó con los tests en verde: al banco solo entran tareas resueltas y verificadas.")
    if not (t["base"] and t["ultimo_commit"] and t["comando_tests"]):
        raise ErrorBanco("A esa tarea le falta el commit base, el commit final o el comando de tests del proyecto.")
    repo = Path(t["proyecto_ruta"])
    for commit in (t["base"], t["ultimo_commit"]):
        if _ramas.git("cat-file", "-e", f"{commit}^{{commit}}", cwd=repo, check=False).returncode != 0:
            raise ErrorBanco(f"El commit {commit[:10]} ya no está en {repo}: no puedo reconstruir la tarea.")
    cambiados = _ramas.git("diff", "--name-only", "--diff-filter=AM", t["base"], t["ultimo_commit"], cwd=repo).stdout.splitlines()
    pruebas = [c for c in cambiados if es_test(c)]
    if not pruebas:
        raise ErrorBanco("La tarea no añadió ni cambió ningún test: no hay con qué verificarla. Móntala a mano (bench/README.md).")
    nuevo_id = nuevo_id or f"{re.sub(r'[^a-z0-9]+', '-', t['proyecto'].lower()).strip('-') or 'tarea'}-{t['id']}"
    if not _ID.fullmatch(nuevo_id):
        raise ErrorBanco(f"«{nuevo_id}» no vale como id: minúsculas, números, guiones y puntos.")
    destino = Path(raiz) / "tareas" / nuevo_id
    if destino.exists():
        raise ErrorBanco(f"Ya existe bench/tareas/{nuevo_id}.")
    lista = _ramas.git("ls-tree", "-r", "-l", t["base"], cwd=repo).stdout.splitlines()
    if len(lista) > MAX_ARCHIVOS_BASE or sum(int(x.split()[3]) for x in lista if x.split()[3].isdigit()) > MAX_BYTES_BASE:
        raise ErrorBanco(f"El proyecto en ese commit pasa de {MAX_ARCHIVOS_BASE} archivos o de {MAX_BYTES_BASE // 1_000_000} MB: "
                         "es demasiado para el banco. Monta a mano una tarea con solo lo necesario.")
    destino.mkdir(parents=True)
    try:
        (destino / "base").mkdir()
        with tempfile.TemporaryDirectory() as tmp:
            tar = Path(tmp) / "base.tar"
            _ramas.git("archive", "--format=tar", "-o", str(tar), t["base"], cwd=repo)
            with tarfile.open(tar) as tf:
                try:
                    tf.extractall(destino / "base", filter="data")
                except TypeError:   # Python sin filtros de extracción
                    raiz_base = (destino / "base").resolve()
                    for m in tf.getmembers():
                        dentro = (raiz_base / m.name).resolve()
                        if not (m.isfile() or m.isdir()) or (dentro != raiz_base and raiz_base not in dentro.parents):
                            raise ErrorBanco(f"El commit trae una entrada que no copio: {m.name}")
                    tf.extractall(destino / "base")
        for rel in pruebas:
            dato = subprocess.run(["git", "show", f"{t['ultimo_commit']}:{rel}"], cwd=str(repo), capture_output=True, timeout=60)
            if dato.returncode != 0:
                raise ErrorBanco(f"No pude leer {rel} del commit final.")
            (destino / "verificacion" / rel).parent.mkdir(parents=True, exist_ok=True)
            (destino / "verificacion" / rel).write_bytes(dato.stdout)
        (destino / "encargo.md").write_text(t["texto"].strip() + "\n", encoding="utf-8")
        (destino / "tarea.yaml").write_text(
            f"# Importada de la tarea #{t['id']} del proyecto {t['proyecto']} ({(t['ultimo_commit'] or '')[:10]}).\n"
            f"clase: {t['clase'] or 'sin-clase'}\ntests: {t['comando_tests']}\n", encoding="utf-8")
    except Exception:
        shutil.rmtree(destino, ignore_errors=True)
        raise
    return destino
