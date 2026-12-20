"""Probar webs dentro de Weave: servirlas aisladas, ver su consola y sacarles capturas.

Las páginas (de un proyecto, de la rama de una tarea o de un módulo) se sirven
desde un segundo origen (otro puerto), en un iframe. A cada HTML se le inyecta
`/_weave/puente.js`: manda al panel su console.log y sus errores y, en los
módulos, da `window.weave`. Las capturas las saca Edge o Chrome sin ventana
(`--headless --screenshot`), al tamaño elegido, y pueden ir a una tarea como
imagen para pedir arreglos visuales.
"""

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from weave import ramas as _ramas

PUENTE = r"""(()=>{if(window.weave)return;const P=window.parent;if(!P||P===window)return;
let n=0;const pend=new Map();
addEventListener('message',e=>{if(e.source!==P)return;const d=e.data;if(!d||d.weave!==1||!pend.has(d.id))return;
 const [ok,ko]=pend.get(d.id);pend.delete(d.id);d.ok?ok(d.datos):ko(new Error(d.error||'error'))});
const ESPERA={backend:900000},min=ms=>ms<60000?(ms/1000)+' s':(ms/60000)+' min';
const pedir=(tipo,args)=>new Promise((ok,ko)=>{const id=++n,ms=ESPERA[tipo]||60000;pend.set(id,[ok,ko]);P.postMessage(Object.assign({weave:1,id,tipo},args),'*');
 setTimeout(()=>{if(pend.has(id)){pend.delete(id);ko(new Error('weave no contestó en '+min(ms)))}},ms)});
window.weave={api:ruta=>pedir('api',{ruta}),datos:{leer:()=>pedir('datos-leer',{}),guardar:obj=>pedir('datos-guardar',{obj})},
 backend:(metodo,ruta,cuerpo)=>pedir('backend',{metodo:String(metodo||'GET').toUpperCase(),ruta,cuerpo})};
const txt=a=>{if(typeof a==='string')return a;if(a instanceof Error)return a.stack||String(a);try{return JSON.stringify(a)}catch(e){return String(a)}};
const env=(nivel,args)=>{try{P.postMessage({weave:1,tipo:'consola',nivel,texto:args.map(txt).join(' ').slice(0,4000),url:location.pathname},'*')}catch(e){}};
for(const k of ['log','info','warn','error','debug']){const o=console[k];console[k]=(...a)=>{env(k,a);o.apply(console,a)}}
/* Película (sumi-e-canvas-film): el panel pregunta por su ficha, salta a un segundo y pide el fotograma. */
const peli=()=>{let F=null;try{F=typeof FILM!=='undefined'?FILM:null}catch(e){}const cv=document.getElementById('cv')||document.querySelector('canvas');
 return {F,cv,seek:typeof __seek==='function'?__seek:null}};
addEventListener('message',async e=>{if(e.source!==P)return;const d=e.data;if(!d||d.weave!==2||!d.orden)return;
 const {F,cv,seek}=peli(),resp=x=>P.postMessage(Object.assign({weave:2,id:d.id,orden:d.orden},x),'*');
 try{
  if(d.orden==='ficha'){let caps=[];try{caps=(F&&F.CHAPTERS||[]).map(c=>[+c[0]||0,String(c[1]||'')]).slice(0,200)}catch(x){}
   return resp({ok:true,titulo:document.title,dur:F&&+F.DUR||0,capitulos:caps,prueba:!!seek,ancho:cv?cv.width:0,alto:cv?cv.height:0})}
  if(d.orden==='saltar'||d.orden==='fotograma'){if(!seek)return resp({ok:false,error:'esta película no está en modo revisión'});
   /* dos cuadros para que el lienzo esté pintado; con la ventana en segundo plano el navegador no da cuadros: un temporizador de respaldo */
   await seek(+d.t||0);await new Promise(r=>{let hecho=0;const fin=()=>{if(!hecho){hecho=1;r()}};requestAnimationFrame(()=>requestAnimationFrame(fin));setTimeout(fin,300)});
   if(d.orden==='saltar')return resp({ok:true,t:+d.t||0});
   return resp({ok:true,t:+d.t||0,imagen:cv.toDataURL('image/jpeg',.92),ancho:cv.width,alto:cv.height})}
 }catch(x){resp({ok:false,error:String(x&&x.message||x)})}});
addEventListener('error',e=>{const t=e.target;if(t&&t!==window&&(t.src||t.href)){env('error',['no carga '+(t.src||t.href)]);return}
 env('error',[`${e.message} (${(e.filename||'').split('/').pop()}:${e.lineno}:${e.colno})`])},true);
addEventListener('unhandledrejection',e=>env('error',['promesa rechazada: '+txt(e.reason)]));
addEventListener('DOMContentLoaded',()=>env('sistema',['cargada '+location.pathname]));
})();
"""

ETIQUETA = b'<script src="/_weave/puente.js"></script>'


def inyectar(html):
    """El puente va lo primero, para ver también los errores del principio."""
    m = re.search(rb"<head(\s[^>]*)?>", html, re.I)
    if m:
        return html[:m.end()] + ETIQUETA + html[m.end():]
    m = re.search(rb"<html[^>]*>", html, re.I)
    if m:
        return html[:m.end()] + ETIQUETA + html[m.end():]
    return ETIQUETA + html


def ruta_segura(base, rel):
    """Un archivo dentro de base (o su index.html si es carpeta), o None."""
    base = Path(base).resolve()
    rel = (rel or "").replace("\\", "/").lstrip("/")
    p = (base / rel).resolve()
    if p.is_dir():
        p = (p / "index.html").resolve()
    if p != base and base not in p.parents:
        return None
    rel_real = p.relative_to(base)
    # en macOS y Windows «.GIT» es la misma carpeta; y los secretos (.env, claves) no se sirven
    # nunca: cualquier página del visor podría pedirlos y leerlos
    if any(parte.lower() == ".git" for parte in rel_real.parts) or _ramas._SECRETO.search(rel_real.as_posix()):
        return None
    return p if p.is_file() else None


def buscar_navegador():
    """Edge o Chrome (o Chromium) para las capturas sin ventana, o None."""
    if os.environ.get("WEAVE_NAVEGADOR"):
        return os.environ["WEAVE_NAVEGADOR"]
    candidatos = []
    if os.name == "nt":
        for raiz in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if raiz:
                candidatos += [Path(raiz) / "Microsoft/Edge/Application/msedge.exe",
                               Path(raiz) / "Google/Chrome/Application/chrome.exe"]
    else:
        candidatos += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                       Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                       Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
        for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            if shutil.which(n):
                candidatos.append(Path(shutil.which(n)))
    for c in candidatos:
        if c.is_file():
            return str(c)
    return None


def capturar(url, ancho, alto, salida, navegador=None, timeout=90):
    """PNG de la página a ese tamaño. Devuelve la ruta; ErrorVisor si no se pudo."""
    navegador = navegador or buscar_navegador()
    if not navegador:
        raise ErrorVisor("No encuentro Edge ni Chrome para sacar la captura.")
    ancho, alto = max(200, min(int(ancho), 3840)), max(200, min(int(alto), 4000))
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    perfil = tempfile.mkdtemp(prefix="weave-captura-")
    base = list(navegador) if isinstance(navegador, (list, tuple)) else [navegador]
    cmd = [*base, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
           "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={perfil}",
           f"--window-size={ancho},{alto}", "--virtual-time-budget=4000", f"--screenshot={salida}", url]
    try:
        subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ErrorVisor("El navegador tardó demasiado en sacar la captura.")
    finally:
        for _ in range(5):  # el navegador suelta el perfil un poco después de salir
            shutil.rmtree(perfil, ignore_errors=True)
            if not os.path.exists(perfil):
                break
            time.sleep(0.4)
    if not salida.is_file() or salida.stat().st_size == 0:
        raise ErrorVisor("El navegador no dejó la captura.")
    return salida


class ErrorVisor(ValueError):
    pass
