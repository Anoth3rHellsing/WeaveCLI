"""Hermes de mentira para los tests del ejecutor: imita `hermes chat ... --format stream-json`.

Lee la tarea de --query-file y según su texto:
- "escribe X"  → crea X.txt en la carpeta de trabajo;
- "falla"      → termina con código 1;
- "duerme"     → espera 30 s (para probar parar).
- "rompe tests" → deja un test en rojo; el pedido de arreglo de Weave lo arregla;
- "tests tercos hasta M" → deja un test en rojo que solo arregla el modelo M (o `M/esfuerzo`);
- "esmerado"   → antes de contestar lee un archivo y corre los tests (para la regla de dos ejes).
  Estas dos últimas se recuerdan por sesión, como haría un modelo con su conversación.

Como director del orquestador (el texto trae su nota) contesta con un plan y no escribe nada:
- "plan: mecanica=escribe uno | dificil=escribe dos" → un paso por trozo, `clave=instrucciones`;
- "sin plan"   → contesta sin el bloque del plan;
- lo demás     → el plan vacío.
Como revisor del orquestador (el texto trae su nota) da un veredicto y no escribe nada:
- "revision: mecanica=escribe tres" en el encargo → no cumple, y pide esas correcciones;
- "sin veredicto" → contesta sin el bloque;  "revision rota" → sale con error;
- lo demás        → cumple.
Con HERMES_FALSO_LLAMADAS, apunta en ese archivo `proveedor modelo esfuerzo` de cada llamada.
"""

import argparse
import json
import sys
import time
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("cmd")
p.add_argument("--query-file")
p.add_argument("--provider")
p.add_argument("-m")
p.add_argument("--reasoning")
p.add_argument("--format")
p.add_argument("--resume")
p.add_argument("--image")
p.add_argument("-t")
p.add_argument("-s")
p.add_argument("--ignore-rules", action="store_true")
p.add_argument("--max-turns")
a = p.parse_args()
texto = Path(a.query_file).read_text(encoding="utf-8")

if texto.startswith("[entrevista de Weave]"):
    # La entrevista: una ronda de preguntas y, cuando ya hay respuestas, la especificación.
    # "json roto" en la petición: la primera respuesta no es JSON (para probar el reintento).
    Path("entrevista_llamadas.txt").open("a", encoding="utf-8").write(f"{a.m} {a.t} {a.ignore_rules}\n")
    if "json roto" in texto and "no valía" not in texto:
        salida = "no sé hacer JSON"
    elif "- P:" not in texto:
        salida = json.dumps({"completo": False, "preguntas": [
            {"id": "p1", "texto": "¿Qué periodo muestra?", "tipo": "opcion", "opciones": ["7 días", "30 días"]},
            {"id": "p2", "texto": "¿Qué más?", "tipo": "texto"}]}, ensure_ascii=False)
    else:
        salida = "```json\n" + json.dumps({"completo": True, "id": "Gasto Semanal", "nombre": "Gasto semanal",
                                           "icono": "≈", "backend": False,
                                           "especificacion": "# Gasto semanal\nMuestra el gasto."},
                                          ensure_ascii=False) + "\n```"
    print(json.dumps({"type": "system", "subtype": "init", "model": a.m, "session_id": ""}), flush=True)
    print(json.dumps({"type": "result", "session_id": "local-ent", "exit_code": 0, "text": salida,
                      "tokens": {"input": 10, "output": 5}}, ensure_ascii=False), flush=True)
    sys.exit(0)
if a.image:
    Path("imagen_recibida.txt").write_text(a.image, encoding="utf-8")
if Path(".weave-chat").exists():  # la carpeta del chat: se anotan las banderas de cada llamada
    Path("banderas.txt").open("a", encoding="utf-8").write(f"{'resume' if a.resume else 'nueva'} {a.t} {a.ignore_rules}\n")

# Como el Hermes real (v0.23.4): una sesión no se retoma con otro -m/--reasoning.
import os
import tempfile
import uuid

ESTADO = Path(os.environ.get("HERMES_FALSO_ESTADO") or Path(tempfile.gettempdir()) / "hermes_falso_estado.json")
estado = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}
if a.resume:
    sid = a.resume
    if estado.get(sid) and estado[sid] != [a.m, a.reasoning]:
        print(json.dumps({"type": "system", "subtype": "init", "model": a.m, "session_id": ""}), flush=True)
        print("Error: Resume retains gateway session policy; creation overrides are unsupported on resume. "
              "-m/--model, --reasoning differ from this session's launch: resume without them and use /model "
              "or /reasoning after resuming to switch.", flush=True)
        sys.exit(2)
else:
    sid = os.environ.get("HERMES_FALSO_SID") or "local-falsa-" + uuid.uuid4().hex[:8]
    estado[sid] = [a.m, a.reasoning]
    ESTADO.write_text(json.dumps(estado), encoding="utf-8")
import re

terco = re.search(r"tests tercos hasta (\S+)", texto)
terco = terco.group(1).rstrip(".;,") if terco else estado.get("terco:" + sid)
esmerado = "esmerado" in texto or bool(estado.get("esmerado:" + sid))
if terco or esmerado:
    estado["terco:" + sid], estado["esmerado:" + sid] = terco, esmerado
    ESTADO.write_text(json.dumps(estado), encoding="utf-8")
if os.environ.get("HERMES_FALSO_LLAMADAS"):
    Path(os.environ["HERMES_FALSO_LLAMADAS"]).open("a", encoding="utf-8").write(f"{a.provider} {a.m} {a.reasoning}\n")
if "En esta vuelta eres el revisor" in texto:
    encargo = texto.split("Encargo original del usuario, entero:\n", 1)[1].split("\n\nConversación", 1)[0]
    print(json.dumps({"type": "system", "subtype": "init", "model": a.m, "session_id": ""}), flush=True)
    print(f"Session: {sid}", flush=True)
    if "revision rota" in encargo:
        print(json.dumps({"type": "result", "session_id": sid, "exit_code": 1, "text": "",
                          "tokens": {"input": 1, "output": 0}}), flush=True)
        sys.exit(1)
    pasos = []
    if "revision:" in encargo:
        for trozo in encargo.split("revision:", 1)[1].split("|"):
            clave, _, instrucciones = trozo.partition("=")
            pasos.append({"para": clave.strip(), "titulo": instrucciones.strip(), "instrucciones": instrucciones.strip()})
    salida = "Lo he mirado."
    if "sin veredicto" not in encargo:
        salida += "\n```weave-revision\n" + json.dumps(
            {"cumple": not pasos, "motivo": "falta una parte" if pasos else "está todo", "pasos": pasos},
            ensure_ascii=False) + "\n```"
    print(json.dumps({"type": "text", "text": salida}, ensure_ascii=False), flush=True)
    print(json.dumps({"type": "result", "session_id": sid, "exit_code": 0, "text": salida,
                      "tokens": {"input": 10, "output": 5}}, ensure_ascii=False), flush=True)
    sys.exit(0)
if "En este encargo eres el director" in texto:
    encargo = texto.rsplit("Encargo del usuario:\n", 1)[1]
    pasos = []
    if "plan:" in encargo:
        for trozo in encargo.split("plan:", 1)[1].split(";", 1)[0].split("|"):
            clave, _, instrucciones = trozo.partition("=")
            pasos.append({"para": clave.strip(), "titulo": instrucciones.strip(), "instrucciones": instrucciones.strip()})
    salida = "Lo reparto así."
    if "sin plan" not in encargo:
        salida += "\n```weave-plan\n" + json.dumps({"pasos": pasos}, ensure_ascii=False) + "\n```"
    print(json.dumps({"type": "system", "subtype": "init", "model": a.m, "session_id": ""}), flush=True)
    print(f"Session: {sid}", flush=True)
    print(json.dumps({"type": "text", "text": salida}, ensure_ascii=False), flush=True)
    print(json.dumps({"type": "result", "session_id": sid, "exit_code": 0, "text": salida,
                      "tokens": {"input": 10, "output": 5}}, ensure_ascii=False), flush=True)
    sys.exit(0)
if "desconecta" in texto and "(Weave)" not in texto:
    # Como el Hermes real cuando el cliente pierde al gateway: deja algo hecho, avisa y sale con 1.
    # (La vuelta de verdad seguiría viva dentro del gateway.)
    print(json.dumps({"type": "system", "subtype": "init", "model": a.m, "session_id": ""}), flush=True)
    print(f"Session: {sid}", flush=True)
    Path("a-medias.txt").write_text("lo que llevaba hecho\n", encoding="utf-8")
    print("Error: Gateway disconnected; turn outcome is unknown. Resume the printed session ID to check whether "
          "it completed or was interrupted; do not resend the work.", flush=True)
    print(json.dumps({"type": "result", "session_id": sid, "exit_code": 1, "text": "",
                      "tokens": {"input": 0, "output": 0}}), flush=True)
    sys.exit(1)
if "rojo" in texto and "(Weave)" in texto and terco and terco not in (a.m, f"{a.m}/{a.reasoning}"):
    pass  # este modelo no sabe arreglarlo: los tests se quedan en rojo
elif "No encuentro tests" in texto or "rojo" in texto and "(Weave)" in texto:
    # el pedido automático de Weave: escribe un test que pasa (y quita el que fallaba)
    Path("tests").mkdir(exist_ok=True)
    Path("tests", "__init__.py").write_text("", encoding="utf-8")
    Path("tests", "test_auto.py").write_text(
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
        encoding="utf-8")
    Path("tests", "test_roto.py").unlink(missing_ok=True)
elif "rompe tests" in texto or "tests tercos" in texto:
    Path("tests").mkdir(exist_ok=True)
    Path("tests", "__init__.py").write_text("", encoding="utf-8")
    Path("tests", "test_roto.py").write_text(
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_mal(self):\n        self.assertTrue(False)\n",
        encoding="utf-8")
if "relevo" in texto.lower() and "Relevo:" in texto:
    print(json.dumps({"type": "text", "text": "[recibí el relevo] "}), flush=True)


def emitir(**ev):
    print(json.dumps(ev, ensure_ascii=False), flush=True)


emitir(type="system", subtype="init", model=a.m, session_id="")
print(f"Session: {sid}", flush=True)
if "duerme" in texto:
    time.sleep(30)
if esmerado:
    emitir(type="tool_use", name="read_file", tool_call_id="e1", input={"path": "LEEME.md"})
    emitir(type="tool_result", name="read_file", tool_call_id="e1", output="...")
    emitir(type="tool_use", name="terminal", tool_call_id="e2", input={"command": "python -m unittest discover -s tests -t ."})
    emitir(type="tool_result", name="terminal", tool_call_id="e2", output="FAILED")
if "escribe" in texto:
    nombre = texto.rsplit("escribe", 1)[1].split()[0]  # la última: en un relevo, la primera es del historial
    emitir(type="tool_use", name="write_file", tool_call_id="c1", input={"path": f"{nombre}.txt"})
    Path(f"{nombre}.txt").write_text("hecho por el agente\n", encoding="utf-8")
    emitir(type="tool_result", name="write_file", tool_call_id="c1", output={"ok": True})
for trozo in ["Lis", "to: ", "ñandú ", "y tildes."]:
    emitir(type="text", text=trozo)
codigo = 1 if "falla" in texto else 0
emitir(type="result", session_id=sid, exit_code=codigo, text="Listo: ñandú y tildes.",
       tokens={"input": 10, "output": 5}, duration_ms=12)
sys.exit(codigo)
