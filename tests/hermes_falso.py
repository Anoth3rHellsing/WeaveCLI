"""Hermes de mentira para los tests del ejecutor: imita `hermes chat ... --format stream-json`.

Lee la tarea de --query-file y según su texto:
- "escribe X"  → crea X.txt en la carpeta de trabajo;
- "falla"      → termina con código 1;
- "duerme"     → espera 30 s (para probar parar).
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
a = p.parse_args()
texto = Path(a.query_file).read_text(encoding="utf-8")
sid = a.resume or "local-falsa-" + str(abs(hash(texto)) % 10000)


def emitir(**ev):
    print(json.dumps(ev, ensure_ascii=False), flush=True)


emitir(type="system", subtype="init", model=a.m, session_id="")
print(f"Session: {sid}", flush=True)
if "duerme" in texto:
    time.sleep(30)
if "escribe" in texto:
    nombre = texto.split("escribe", 1)[1].split()[0]
    emitir(type="tool_use", name="write_file", tool_call_id="c1", input={"path": f"{nombre}.txt"})
    Path(f"{nombre}.txt").write_text("hecho por el agente\n", encoding="utf-8")
    emitir(type="tool_result", name="write_file", tool_call_id="c1", output={"ok": True})
for trozo in ["Lis", "to: ", "ñandú ", "y tildes."]:
    emitir(type="text", text=trozo)
codigo = 1 if "falla" in texto else 0
emitir(type="result", session_id=sid, exit_code=codigo, text="Listo: ñandú y tildes.",
       tokens={"input": 10, "output": 5}, duration_ms=12)
sys.exit(codigo)
