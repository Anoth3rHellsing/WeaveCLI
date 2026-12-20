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
    (r"\bgit\b[^\n;&|]*\b(push|send-pack)\b", "git push: nada sale del equipo desde una rama de tarea"),
    (r"\bgit\b[^\n;&|]*\b(merge|rebase|cherry-pick|pull)\b", "fusionar o traer ramas lo hace el usuario con su visto bueno"),
    (r"\bgit\b[^\n;&|]*\bswitch\b", "la tarea no cambia de rama"),
    (r"\bgit\b[^\n;&|]*\bcheckout\b(?![^\n;&|]*\s--\s+\S)", "la tarea no cambia de rama (para restaurar un archivo usa: git checkout -- archivo)"),
    (r"\bgit\b[^\n;&|]*\bbranch\b[^\n;&|]*\s(-[a-z]*[dmf][a-z]*\b|--(delete|move|force|copy)\b)", "la tarea no borra ni renombra ramas"),
    (r"\bgit\b[^\n;&|]*\b(worktree|remote)\b", "la tarea no toca worktrees ni remotos"),
    (r"\bgit\b[^\n;&|]*\bupdate-ref\b", "la tarea no mueve referencias de git"),
    # git apuntado a otra carpeta: desde la rama de la tarea se podía hacer commit o reset en el repo principal
    (r"\bgit\b[^\n;&|]*\s((?-i:-C)(?:\b|\S)|--git-dir\b|--work-tree\b)", "la tarea solo usa git en su propia carpeta (sin -C, --git-dir ni --work-tree)"),
    (r"\bGIT_(DIR|WORK_TREE)\s*=", "la tarea solo usa git en su propia carpeta"),
    (r"\bgit\b[^\n;&|]*\balias\.", "la tarea no define alias de git"),
    (r"\bgit\b[^\n;&|]*\bconfig\b[^\n;&|]*\b(core\.(hookspath|fsmonitor|sshcommand|pager|editor)|remote\.[^\s]*\.url)\b",
     "la tarea no cambia la configuración crítica de git"),
    # un hook de git corre después con los permisos del usuario (al fusionar, al hacer commit…)
    (r"\.git[\\/]+hooks\b", "la tarea no toca los hooks de git"),
    # la marca de sensible y lo que se autoriza a salir lo decide el usuario en el cliente, nunca un agente
    (r"/api/proyectos/[^\s/]*/(autorizar|sensible)\b", "la marca de sensible y sus autorizaciones solo las cambia el usuario"),
    (r"(?s)\bautorizaciones\b.*\b(insert|update|delete|replace)\b|\b(insert|update|delete|replace)\b.*\bautorizaciones\b",
     "las autorizaciones de un proyecto sensible solo las cambia el usuario"),
]
_REGEX = [(re.compile(p, re.IGNORECASE), m) for p, m in _PROHIBIDOS]
# una orden partida en varias líneas (\ en sh, ` en PowerShell, ^ en cmd) se lee como una sola
_CONTINUACION = re.compile(r"[\\`^]\r?\n")

HERRAMIENTAS_CON_COMANDO = {"terminal": "command", "execute_code": "code", "process": "command"}
HERRAMIENTAS_QUE_ESCRIBEN = ("write_file", "patch")
_DENTRO_DE_GIT = re.compile(r"(^|[\\/])\.git([\\/]|$)", re.IGNORECASE)
_PARCHE_EN_GIT = re.compile(r"^(?:\*\*\*\s+(?:Add|Update|Delete)\s+File:\s*|(?:\+\+\+|---)\s+)(?:[^\n]*[\\/]|[ab]/)?\.git(?:[\\/]|$)",
                            re.IGNORECASE | re.MULTILINE)
_HOOKS = re.compile(r"\.git[\\/]+hooks\b", re.IGNORECASE)
MAX_RUTA = 2048


def motivo_bloqueo(comando):
    """Motivo si el comando sale de la rama de la tarea; None si está permitido."""
    if not comando:
        return None
    comando = _CONTINUACION.sub(" ", comando)
    for regex, motivo in _REGEX:
        if regex.search(comando):
            return motivo
    return None


def escribe_en_git(args):
    """True si una herramienta de escribir archivos apunta dentro de una carpeta .git (hooks,
    config…): lo que se deje ahí corre o manda fuera de la rama de la tarea."""
    for v in (args or {}).values():
        if not isinstance(v, str):
            continue
        if (len(v) <= MAX_RUTA and "\n" not in v and _DENTRO_DE_GIT.search(v)) or _HOOKS.search(v) or _PARCHE_EN_GIT.search(v):
            return True
    return False


def es_rama_de_tarea(carpeta):
    return bool(carpeta) and ".weave-ramas" in str(carpeta).replace("\\", "/").split("/")


def revisar(tool_name, args, carpeta_sesion):
    """Directiva de bloqueo para Hermes, o None."""
    if _chat.es_carpeta_de_chat(carpeta_sesion):  # chat de solo texto: ninguna herramienta
        return {"action": "block", "message": MENSAJE_CHAT}
    if not es_rama_de_tarea(carpeta_sesion):
        return None
    if tool_name in HERRAMIENTAS_QUE_ESCRIBEN and isinstance(args, dict) and escribe_en_git(args):
        return {"action": "block", "message": "Bloqueado por Weave: una tarea no escribe dentro de .git "
                                              "(hooks, configuración). Deja los cambios en los archivos del proyecto."}
    clave = HERRAMIENTAS_CON_COMANDO.get(tool_name)
    if not clave or not isinstance(args, dict):
        return None
    motivo = motivo_bloqueo(str(args.get(clave) or ""))
    if motivo:
        return {"action": "block",
                "message": f"Bloqueado por Weave: {motivo}. Trabajas en una rama paralela; "
                           "deja el cambio hecho y el usuario lo revisará y fusionará."}
    return None
