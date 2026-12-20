"""El tablero es el kanban de Hermes: Weave no construye uno (fase 4 de PLAN.md).

Esto es un puente fino sobre `hermes kanban`: lee las tarjetas para enseñarlas en el cliente y
crea tarjetas nuevas. Moverlas, asignarlas y despacharlas es cosa de Hermes (su panel web o su
CLI). La cola de Weave (weave/cola.py) es otra cosa: tareas del cliente esperando turno.

La sintaxis sale de la documentación de Hermes (leída el 20-12-2026): `hermes kanban list --json`
y `hermes kanban create "<título>" [--body …] [--assignee <perfil>] [--json]`. **No se ha probado
contra un Hermes real**: la forma exacta del JSON de `list` no está documentada, así que se lee con
manga ancha (una lista, o un objeto con la lista dentro) y lo que no se entiende se dice.
"""

import json
import re
import subprocess

# Los estados del kanban de Hermes, en el orden del tablero (de su documentación).
ESTADOS = ["triage", "todo", "ready", "running", "blocked", "review", "done", "archived"]
MAX_TITULO = 200
MAX_CUERPO = 20_000
_PERFIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


class ErrorKanban(ValueError):
    pass


def _correr(cmd, correr):
    try:
        r = correr(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                   stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise ErrorKanban("No encuentro Hermes en este equipo.")
    except subprocess.TimeoutExpired:
        raise ErrorKanban("Hermes tardó demasiado en contestar.")
    if r.returncode != 0:
        raise ErrorKanban(f"Hermes contestó con un error: {((r.stderr or '') + (r.stdout or '')).strip()[-400:] or r.returncode}")
    return r.stdout or ""


def _json(texto):
    try:
        return json.loads(texto)
    except ValueError:
        # por si Hermes escribe algún aviso antes del JSON
        for abre, cierra in (("[", "]"), ("{", "}")):
            i, j = texto.find(abre), texto.rfind(cierra)
            if 0 <= i < j:
                try:
                    return json.loads(texto[i:j + 1])
                except ValueError:
                    pass
    raise ErrorKanban("Hermes no devolvió JSON: puede que esta versión no tenga `kanban list --json`.")


def _tarjeta(c):
    """Una tarjeta de Hermes → {id, titulo, estado, asignado, prioridad}. Los nombres de los
    campos no están documentados: se prueban los probables."""
    def uno(*claves):
        return next((c[k] for k in claves if c.get(k) not in (None, "")), None)
    estado = str(uno("status", "state") or "").lower()
    return {"id": str(uno("id", "task_id") or ""), "titulo": str(uno("title", "name") or "(sin título)")[:MAX_TITULO],
            "estado": estado if estado in ESTADOS else "otros", "asignado": uno("assignee", "assigned_to"),
            "prioridad": uno("priority")}


def listar(hermes="hermes", correr=subprocess.run):
    """Las tarjetas del tablero de Hermes (las archivadas no salen: Hermes no las lista por defecto)."""
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    datos = _json(_correr([*base, "kanban", "list", "--json"], correr))
    if isinstance(datos, dict):
        datos = next((datos[k] for k in ("tasks", "items", "cards", "data") if isinstance(datos.get(k), list)), None)
    if not isinstance(datos, list):
        raise ErrorKanban("No entiendo lo que devolvió `hermes kanban list --json`.")
    return [_tarjeta(c) for c in datos if isinstance(c, dict)]


def tablero(tarjetas):
    """{estado: [tarjetas]} con todas las columnas, en el orden de Hermes; lo raro, en «otros»."""
    columnas = {e: [] for e in ESTADOS}
    for t in tarjetas:
        columnas.setdefault(t["estado"], []).append(t)
    return columnas


def comando_crear(titulo, cuerpo=None, asignado=None, hermes="hermes"):
    """El `hermes kanban create` de una tarjeta, validado (acaba en la línea de comandos)."""
    titulo = " ".join(str(titulo or "").split())
    if not titulo:
        raise ErrorKanban("La tarjeta necesita un título.")
    if titulo.startswith("-"):
        raise ErrorKanban("El título no puede empezar por «-»: Hermes lo tomaría por una opción.")
    if len(titulo) > MAX_TITULO:
        raise ErrorKanban(f"El título pasa de {MAX_TITULO} caracteres.")
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    cmd = [*base, "kanban", "create", titulo]
    if cuerpo and str(cuerpo).strip():
        cuerpo = str(cuerpo).strip()
        if len(cuerpo) > MAX_CUERPO:
            raise ErrorKanban(f"El texto de la tarjeta pasa de {MAX_CUERPO} caracteres.")
        cmd.append(f"--body={cuerpo}")   # pegado con «=»: un texto que empiece por «-» no pasa por opción
    if asignado:
        if not _PERFIL.fullmatch(str(asignado)):
            raise ErrorKanban("El perfil asignado solo lleva letras, números, puntos y guiones.")
        cmd += ["--assignee", str(asignado)]
    return cmd + ["--json"]


def crear(titulo, cuerpo=None, asignado=None, hermes="hermes", correr=subprocess.run):
    """Crea la tarjeta en el tablero de Hermes. Devuelve lo que Hermes diga de ella (dict)."""
    salida = _correr(comando_crear(titulo, cuerpo, asignado, hermes), correr)
    try:
        datos = _json(salida)
    except ErrorKanban:
        return {"salida": salida.strip()[-400:]}
    return datos if isinstance(datos, dict) else {"salida": datos}
