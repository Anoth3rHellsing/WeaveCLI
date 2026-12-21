# Instalar Weave en macOS

1. **Lleva Weave al Mac.** Lo más fácil es el paquete: en el equipo donde ya
   lo tienes, `python instalar/empaquetar.py` deja un ZIP en `dist/`. Pásalo
   por AirDrop, una memoria USB o la nube y descomprímelo (doble clic).
2. En Terminal (si lo descomprimiste en Descargas):

   ```bash
   bash ~/Downloads/Weave-paquete/instalar-mac.sh
   ```

   Copia Weave a `~/Weave` y los módulos a `~/Weave-modulos`, y llama al
   instalador de siempre. Antes de instalar algo (Hermes o Python), pregunta.
   `--si` contesta que sí a todo, `--simular` enseña lo que haría sin tocar
   nada y `--destino DIR` elige otra carpeta. Al final abre `~/.hermes/.env`
   en TextEdit para que pongas tus claves.

   Si ya tienes la carpeta de Weave en el Mac (copiada o clonada), salta el
   paquete: `bash ~/Weave/instalar/macos/instalar.sh`.
3. Pon tus claves en `~/.hermes/.env` (`ANTHROPIC_API_KEY=…`, y
   `DEEPSEEK_API_KEY=…` si usas DeepSeek).
4. Abre Weave: doble clic en **Weave.command** en el Escritorio, o `weave app`.
   Se abre en su propia ventana (pywebview, en `~/.weave/venv`); sin
   pywebview, en el navegador, en http://127.0.0.1:8765.

## Qué instala

| Qué | Dónde |
|---|---|
| Comprueba git | si falta, macOS ofrece sus Command Line Tools |
| Hermes Agent, si no está | con su instalador oficial, preguntando antes |
| Python ≥ 3.12 | el del sistema; si no hay, el que trae Hermes; si tampoco, ofrece Homebrew o el instalador de python.org |
| Gateway de Hermes al iniciar sesión | `hermes gateway install --start-on-login` |
| Plugin de Weave (enlace, no copia) | `~/.hermes/plugins/weave-registro` |
| Comando `weave` | `~/.local/bin/weave` |
| Atajo de doble clic | `~/Desktop/Weave.command` |
| Arranque al iniciar sesión (opcional) | `~/Library/LaunchAgents/com.weave.panel.plist` |

Las tareas trabajan en ramas junto a cada proyecto (`.weave-ramas`), igual que
en Windows. La base de datos se queda en `data/weave.db` dentro de la carpeta
de Weave.

## Desinstalar

```bash
bash ~/Weave/instalar/macos/desinstalar.sh
```

Pregunta antes (`--simular` enseña lo que haría sin tocar nada). Cierra el
cliente y la ventana y quita el arranque, el atajo, el comando, el entorno de
la ventana, las copias de rescate, el plugin y los horarios `weave-*` de
`hermes cron`. Si hay tareas trabajando se niega (`--forzar` las corta).

No toca Hermes ni tus claves, tus proyectos, los módulos, las películas ni la
carpeta del código: al terminar dice dónde queda cada cosa. Los datos
(`data/`) se quedan, salvo con `--todo`, que también borra los registros y las
skills instaladas desde el Workshop. Con `--con-gateway` quita además el
arranque automático del gateway.

## Probado y sin probar

- Probado en Windows con `--simular` (Git Bash), también el instalador del
  paquete y los casos sin Python. Los tests de Weave cubren que las rutas ya
  no dependan de Windows y que los `.sh` del paquete salgan con LF y
  ejecutables.
- Un Mac recién estrenado no trae Python 3.12 (el suyo suele ser 3.9). El
  instalador usa entonces el que Hermes trae para sí mismo, en
  `~/.hermes/tools/python-*`. Esa ruta está vista en Windows; en macOS es una
  suposición. Si no está ahí, ofrece Homebrew o el instalador de python.org.
- **Sin probar en un Mac de verdad.** Si algo falla, el instalador dice en qué
  paso; manda esa salida.
