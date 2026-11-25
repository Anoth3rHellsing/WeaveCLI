# Instalar Weave en Windows

1. Doble clic en **`instalar\windows\instalar.cmd`**. Antes de instalar algo
   (git, Python o Hermes), pregunta. Desde PowerShell: `instalar.ps1 -Si`
   contesta que sí a todo y `instalar.ps1 -Simular` enseña lo que haría sin
   tocar nada.
2. Pon tus claves en `%LOCALAPPDATA%\hermes\.env` (`ANTHROPIC_API_KEY=…`, y
   `DEEPSEEK_API_KEY=…` si usas DeepSeek). El instalador solo comprueba que
   estén y nunca las enseña.
3. Doble clic en **Weave** en el Escritorio o en el menú Inicio. Arranca el
   gateway de Hermes y el cliente si no están en marcha, y abre Weave en **su
   propia ventana**, con su icono en la barra de tareas. Cerrar la ventana no
   para las tareas: siguen en segundo plano. Si ya está abierta, la trae al
   frente. Sin pywebview, abre http://127.0.0.1:8765 en el navegador.

Al iniciar sesión en Windows arrancan solos el gateway y el cliente. Con
`-SinArranque` no arranca nada solo.

**Automejora:** desde «◆ weave», Weave se mejora a sí mismo con tareas en su
propio repo (por eso la carpeta tiene que ser un repo git; el instalador lo
comprueba). Tras fusionar una mejora, el botón «reiniciar weave» (o
`weave reiniciar`) carga el código nuevo. Nunca reinicia con tareas trabajando.

## Qué instala

| Qué | Dónde |
|---|---|
| git y Python ≥ 3.12, si faltan | con `winget`, preguntando antes |
| Hermes Agent, si no está | con su instalador oficial, preguntando antes |
| Plugin de Weave (enlace, no copia) | `%LOCALAPPDATA%\hermes\plugins\weave-registro` |
| Gateway al iniciar sesión | lo decide `hermes gateway install` (tarea programada o carpeta Inicio) |
| Cliente al iniciar sesión | tarea programada «Weave panel» (si no hay permiso, carpeta Inicio) |
| Ventana propia: pywebview 6.2.1 en un entorno virtual aparte | `%USERPROFILE%\.weave\venv` (pregunta antes) |
| Lanzadores, comando `weave` y registro | `%USERPROFILE%\.weave` (`panel.log`, `bin\weave.cmd`, `ventana.json`) |
| Acceso «Weave» | Escritorio y menú Inicio |

Se puede repetir el instalador las veces que haga falta: lo que ya está bien,
lo deja como está. Si el cliente ya está abierto, no abre otro.

Los lanzadores no van en `%LOCALAPPDATA%` a propósito. Si instalas desde una
app empaquetada (MSIX), como la de Claude, Windows desvía a un almacén privado
las carpetas nuevas que esa app crea en AppData, y la tarea programada no las
vería.

## Desinstalar

Doble clic en `instalar\windows\desinstalar.cmd`. Quita el arranque del
cliente, los accesos, el comando `weave` y el plugin. No toca Hermes, tus
proyectos ni la base de datos. Con `desinstalar.ps1 -ConGateway` también quita
el arranque automático del gateway.
