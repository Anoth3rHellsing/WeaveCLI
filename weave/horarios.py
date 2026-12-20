"""Instructions/horarios.yaml → jobs de cron de Hermes (fase 4 de PLAN.md).

El archivo dice qué modelo hace qué tarea programada. Este módulo lo valida y lo traduce a
`hermes cron create|edit|remove`: los jobs los guarda y los corre Hermes, no Weave. Todo lo que
sale de aquí acaba en la línea de comandos de Hermes, así que se valida entero y los comandos
son listas de argumentos (nunca pasan por un shell).

La sintaxis de `hermes cron` sale de su documentación (leída el 20-12-2026): el horario y el
prompt son posicionales, y valen `--name`, `--model`, `--provider`, `--reasoning-effort`,
`--timezone` y `--workdir`. No se ha probado contra un Hermes real.
"""

import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from weave import cola as _cola
from weave import coste as _coste
from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proveedores as _proveedores
from weave import proyecto as _proyecto

RUTA = Path(__file__).resolve().parent.parent / "Instructions" / "horarios.yaml"
PREFIJO = "weave-"
ZONA_POR_DEFECTO = "UTC"
CLAVES = {"modelo", "esfuerzo", "cron", "prompt", "carpeta", "zona"}
MAX_PROMPT = 4000
_NOMBRE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_ZONA = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}")
_INTERVALO = re.compile(r"every \d{1,3}[mhd]")
_LIMITES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]   # minuto, hora, día, mes, día de la semana


class ErrorHorarios(ValueError):
    pass


def _campo(expr, minimo, maximo):
    """Los valores de un campo de cron: `*`, `*/n`, `a`, `a-b`, `a-b/n` y listas con comas."""
    valores = set()
    for parte in str(expr).split(","):
        rango, _, paso = parte.partition("/")
        if _ and not paso.isdigit() or paso == "0":
            raise ErrorHorarios(f"cron: paso no válido en «{parte}»")
        n = int(paso) if paso else 1
        if rango == "*":
            a, b = minimo, maximo
        else:
            a, _, b = rango.partition("-")
            if not a.isdigit() or (_ and not b.isdigit()):
                raise ErrorHorarios(f"cron: no entiendo «{parte}»")
            a, b = int(a), int(b) if b else (maximo if paso else int(a))
        if not (minimo <= a <= b <= maximo):
            raise ErrorHorarios(f"cron: «{parte}» se sale de {minimo}-{maximo}")
        valores.update(range(a, b + 1, n))
    return valores


def campos(cron):
    """Los cinco conjuntos de un cron de cinco campos, o None si es un intervalo («every 2h»)."""
    cron = " ".join(str(cron).split())
    if _INTERVALO.fullmatch(cron):
        return None
    partes = cron.split(" ")
    if len(partes) != 5:
        raise ErrorHorarios(f"cron: se esperaban cinco campos (minuto hora día mes día-de-semana) o «every 2h», no «{cron}»")
    return [_campo(p, a, b) for p, (a, b) in zip(partes, _LIMITES)]


def _casa(c, cuando):
    dia_semana = (cuando.weekday() + 1) % 7   # cron: 0 = domingo
    en_dia = cuando.day in c[2]
    en_semana = dia_semana in c[4] or (dia_semana == 0 and 7 in c[4])
    todos_dias, toda_semana = len(c[2]) == 31, len(c[4]) >= 7
    # como cron: si se restringen los dos, basta con que case uno
    dia = (en_dia or en_semana) if not (todos_dias or toda_semana) else (en_dia and en_semana)
    return cuando.minute in c[0] and cuando.hour in c[1] and cuando.month in c[3] and dia


def _zona(nombre):
    if nombre.upper() == "UTC":
        return timezone.utc
    from zoneinfo import ZoneInfo
    return ZoneInfo(nombre)


def veces_en_pico(cron, zona, desde=None, dias=7, datos_precios=None):
    """Cuántas ejecuciones de los próximos `dias` caen en hora pico: (en pico, total), o None si
    no se puede saber (un intervalo, o falta la base de zonas horarias en este equipo)."""
    c = campos(cron)
    if c is None:
        return None
    try:
        tz = _zona(zona)
    except Exception:
        return None
    datos = datos_precios or _precios.leer()
    t = (desde or datetime.now(timezone.utc)).astimezone(tz).replace(second=0, microsecond=0)
    pico = total = 0
    for _ in range(dias * 24 * 60):
        if _casa(c, t):
            total += 1
            pico += _coste.es_hora_pico(datos, t)
        t = (t.astimezone(timezone.utc) + timedelta(minutes=1)).astimezone(tz)
    return pico, total


def leer(ruta=RUTA, datos_precios=None):
    """Los jobs del archivo, validados: [{nombre, proveedor, modelo, esfuerzo, cron, prompt,
    carpeta, zona, avisos}]. Lanza ErrorHorarios con el nombre del job que está mal."""
    datos_precios = datos_precios or _precios.leer()
    try:
        crudo = _precios.leer(ruta)   # el mismo YAML plano de dos niveles
    except ValueError as e:
        raise ErrorHorarios(f"horarios.yaml: {e}")
    zona_comun = str(crudo.pop("zona", None) or ZONA_POR_DEFECTO)
    jobs = []
    for nombre, j in crudo.items():
        if not isinstance(j, dict):
            raise ErrorHorarios(f"horarios.yaml: no conozco el ajuste «{nombre}» (solo «zona»). ¿Faltan las claves del job, sangradas?")
        try:
            jobs.append(_job(nombre, j, zona_comun, datos_precios))
        except ValueError as e:
            raise ErrorHorarios(f"{nombre}: {e}")
    return jobs


def _job(nombre, j, zona_comun, datos_precios):
    if not _NOMBRE.fullmatch(str(nombre)):
        raise ValueError("el nombre solo lleva minúsculas, números y guiones (hasta 40)")
    sobran = set(j) - CLAVES
    if sobran:
        raise ValueError(f"claves que no conozco: {', '.join(sorted(sobran))}")
    for k in ("modelo", "esfuerzo", "cron", "prompt"):
        if j.get(k) in (None, ""):
            raise ValueError(f"falta «{k}»")
    ref = _enrutado.referencia(str(j["modelo"]), datos_precios)
    if ref is None:
        raise ValueError(f"no conozco el modelo «{j['modelo']}»")
    proveedor, modelo = _enrutado.resolver(datos_precios, ref[1], ref[0])
    esfuerzo = _enrutado.razonamiento(j["esfuerzo"])
    cron = " ".join(str(j["cron"]).split())
    campos(cron)
    prompt = " ".join(str(j["prompt"]).split())
    if prompt.startswith("-"):
        raise ValueError("el prompt no puede empezar por «-»: Hermes lo tomaría por una opción")
    if len(prompt) > MAX_PROMPT:
        raise ValueError(f"el prompt pasa de {MAX_PROMPT} caracteres")
    zona = str(j.get("zona") or zona_comun)
    if not _ZONA.fullmatch(zona):
        raise ValueError(f"zona no válida: «{zona}» (p. ej. Europe/Madrid o UTC)")
    carpeta, avisos = None, []
    if j.get("carpeta"):
        carpeta = str(j["carpeta"]).strip()
        if carpeta.startswith("-"):
            raise ValueError("la carpeta no puede empezar por «-»")
        if Path(carpeta).is_dir():
            _proveedores.exigir(proveedor, _proyecto.describir(carpeta)[1])   # sensible: solo los permitidos
        else:
            avisos.append(f"la carpeta {carpeta} no existe en este equipo: no pude mirar si es un proyecto sensible")
    if proveedor == _cola.PROVEEDOR_CON_PICO:   # el único con tarifa pico en precios.yaml
        v = veces_en_pico(cron, zona, datos_precios=datos_precios)
        if v is None:
            avisos.append("no pude comprobar si cae en la hora pico de DeepSeek (tarifa doble)")
        elif v[0]:
            avisos.append(f"{v[0]} de sus {v[1]} ejecuciones de los próximos 7 días caen en la hora pico de DeepSeek (tarifa doble)")
    return {"nombre": str(nombre), "proveedor": proveedor, "modelo": modelo, "esfuerzo": esfuerzo, "cron": cron,
            "prompt": prompt, "carpeta": carpeta, "zona": zona, "avisos": avisos}


# ---------- Hermes ----------
def ruta_jobs(hermes_home=None):
    from weave import workshop as _workshop
    return Path(hermes_home or _workshop.hermes_home()) / "cron" / "jobs.json"


def existentes(hermes_home=None):
    """Los nombres de los jobs que Hermes ya tiene (de su jobs.json). Sin archivo, ninguno."""
    try:
        datos = json.loads(ruta_jobs(hermes_home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    lista = datos.get("jobs") if isinstance(datos, dict) else datos
    return {str(j["name"]) for j in (lista or []) if isinstance(j, dict) and j.get("name")}


def comandos(jobs, ya=(), hermes="hermes"):
    """Los `hermes cron ...` que dejan Hermes como dice el archivo: crea los que faltan, edita los
    que ya están y quita los `weave-*` que sobran. Cada uno es una lista de argumentos."""
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    ya, out, vistos = set(ya), [], set()
    for j in jobs:
        nombre = PREFIJO + j["nombre"]
        vistos.add(nombre)
        comunes = ["--provider", j["proveedor"], "--model", j["modelo"], "--reasoning-effort", j["esfuerzo"],
                   "--timezone", j["zona"]]
        if nombre in ya:
            cmd = [*base, "cron", "edit", nombre, "--schedule", j["cron"], "--prompt", j["prompt"], *comunes,
                   "--workdir", j["carpeta"] or ""]
        else:
            cmd = [*base, "cron", "create", j["cron"], j["prompt"], "--name", nombre, *comunes]
            if j["carpeta"]:
                cmd += ["--workdir", j["carpeta"]]
        out.append(cmd)
    for nombre in sorted(n for n in ya if n.startswith(PREFIJO) and n not in vistos):
        out.append([*base, "cron", "remove", nombre])
    return out


def texto_plan(jobs, cmds):
    """Lo que enseña `python -m weave horarios`: los jobs, sus avisos y los comandos."""
    if not jobs and not cmds:
        return "horarios.yaml no tiene ningún job y Hermes no tiene ninguno de Weave: no hay nada que hacer."
    lineas = []
    for j in jobs:
        lineas.append(f"{PREFIJO}{j['nombre']}: {j['cron']} ({j['zona']}) · {j['proveedor']} {j['modelo']} · {j['esfuerzo']}"
                      + (f" · en {j['carpeta']}" if j["carpeta"] else ""))
        lineas += [f"  ⚠ {a}" for a in j["avisos"]]
    lineas.append("")
    lineas.append("Comandos:")
    lineas += ["  " + " ".join(json.dumps(a, ensure_ascii=False) if (" " in a or not a) else a for a in c) for c in cmds]
    return "\n".join(lineas)


def aplicar(cmds, correr=subprocess.run):
    """Ejecuta los comandos, uno a uno. Devuelve [(comando, código, salida)]; para al primer fallo."""
    hechos = []
    for c in cmds:
        r = correr(c, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                   stdin=subprocess.DEVNULL)
        hechos.append((c, r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()[-800:]))
        if r.returncode != 0:
            break
    return hechos
