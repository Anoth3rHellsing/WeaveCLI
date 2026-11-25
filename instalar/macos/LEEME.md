# Instalar Weave en macOS

1. **Copia la carpeta de Weave al Mac.** Todavía no hay un repositorio remoto:
   sirve una memoria USB, AirDrop o la nube. También puedes clonarlo si lo
   subes a un remoto tuyo. Por ejemplo, a `~/Weave`.
2. En Terminal:

   ```bash
   bash ~/Weave/instalar/macos/instalar.sh
   ```

   Antes de instalar algo (Python o Hermes), pregunta. `--si` contesta que sí
   a todo y `--simular` enseña lo que haría sin tocar nada.
3. Pon tus claves en `~/.hermes/.env` (`ANTHROPIC_API_KEY=…`, y
   `DEEPSEEK_API_KEY=…` si usas DeepSeek).
4. Abre Weave: doble clic en **Weave.command** en el Escritorio, o `weave app`.
   Se abre en su propia ventana (pywebview, en `~/.weave/venv`); sin
   pywebview, en el navegador, en http://127.0.0.1:8765.

## Qué instala

| Qué | Dónde |
|---|---|
| Comprueba git (Command Line Tools) y Python ≥ 3.12 | si falta Python, ofrece `brew install python@3.12` |
| Hermes Agent, si no está | con su instalador oficial, preguntando antes |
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

Quita el comando, el atajo, el arranque y el plugin. No toca Hermes, tus
proyectos ni la base de datos.

## Probado y sin probar

- Probado en Windows con `--simular` (Git Bash). Los tests de Weave cubren que
  las rutas ya no dependan de Windows.
- **Sin probar en un Mac de verdad.** Si algo falla, el instalador dice en qué
  paso; manda esa salida.
