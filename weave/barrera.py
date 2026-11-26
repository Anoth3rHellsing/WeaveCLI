"""Barrera para las ramas de tareas del cliente.

Hermes, sin terminal, aprueba solo los comandos peligrosos. Por eso las
tareas trabajan en su rama paralela; esta barrera impide salir de ella:
nada de push, merge, rebase, cambiar o borrar ramas, tocar worktrees ni
remotos. Main solo cambia con el visto bueno del usuario.

Tiene que ser rápida: Hermes corta los hooks pre_tool_call a los 30 s.
"""

import re

from weave import chat as _chat

MENSAJE_CHAT = ("Bloqueado por Weave: esto es un chat de solo texto y no tiene herramientas. "
                "Responde con lo que sabes; si hace falta tocar archivos, dile al usuario que use la pestaña CODE.")
_PROHIBIDOS = [
    (r"\bgit\b[^\n;&|]*\bpush\b", "git push: nada sale del equipo desde una rama de tarea"),
    (r"\bgit\b[^\n;&|]*\b(merge|rebase|cherry-pick|pull)\b", "fusionar o traer ramas lo hace el usuario con su visto bueno"),
    (r"\bgit\b[^\n;&|]*\bswitch\b", "la tarea no cambia de rama"),
    (r"\bgit\b[^\n;&|]*\bcheckout\b(?![^\n;&|]*\s--\s)(?![^\n;&|]*\s--$)", "la tarea no cambia de rama (para restaurar un archivo usa: git checkout -- archivo)"),
    (r"\bgit\b[^\n;&|]*\bbranch\b[^\n;&|]*\s-(d|D|m|M|f)\b", "la tarea no borra ni renombra ramas"),
    (r"\bgit\b[^\n;&|]*\b(worktree|remote)\b", "la tarea no toca worktrees ni remotos"),
    (r"\bgit\b[^\n;&|]*\bupdate-ref\b", "la tarea no mueve referencias de git"),
]
_REGEX = [(re.compile(p, re.IGNORECASE), m) for p, m in _PROHIBIDOS]

HERRAMIENTAS_CON_COMANDO = {"terminal": "command", "execute_code": "code", "process": "command"}


def motivo_bloqueo(comando):
    """Motivo si el comando sale de la rama de la tarea; None si está permitido."""
    if not comando:
        return None
    for regex, motivo in _REGEX:
        if regex.search(comando):
            return motivo
    return None


def es_rama_de_tarea(carpeta):
    return bool(carpeta) and ".weave-ramas" in str(carpeta).replace("\\", "/").split("/")


def revisar(tool_name, args, carpeta_sesion):
    """Directiva de bloqueo para Hermes, o None."""
    if _chat.es_carpeta_de_chat(carpeta_sesion):  # chat de solo texto: ninguna herramienta
        return {"action": "block", "message": MENSAJE_CHAT}
    if not es_rama_de_tarea(carpeta_sesion):
        return None
    clave = HERRAMIENTAS_CON_COMANDO.get(tool_name)
    if not clave or not isinstance(args, dict):
        return None
    motivo = motivo_bloqueo(str(args.get(clave) or ""))
    if motivo:
        return {"action": "block",
                "message": f"Bloqueado por Weave: {motivo}. Trabajas en una rama paralela; "
                           "deja el cambio hecho y el usuario lo revisará y fusionará."}
    return None
