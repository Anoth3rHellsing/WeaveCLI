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

## Pasárselo a otra persona

`python instalar\empaquetar.py` deja en `dist\` un ZIP con Weave y los módulos
(el último commit de cada uno) y un `INSTALAR.cmd`. Quien lo recibe descomprime,
hace doble clic y pone sus propias claves. El paquete no lleva `data\`, ni tu
`.env`, ni nada de tu carpeta de Hermes, ni tus notas (`PLAN.md`, `docs\`,
`bugs\`; con `--con-notas` sí). Antes de escribirlo comprueba que ningún valor
de tu `.env` aparece dentro y te dice qué rastros tuyos quedan (tu usuario, tu
carpeta personal, tu firma de git).

Una copia así no trae `.git`: el instalador la prepara como repo
(`-PrepararRepos`, o preguntando) para que la automejora y los módulos nuevos
tengan sus ramas.

## Desinstalar

Doble clic en `instalar\windows\desinstalar.cmd` (pregunta antes;
`desinstalar.ps1 -Simular` enseña lo que haría sin tocar nada). Cierra el
cliente y la ventana y quita la tarea programada, los accesos, el comando
`weave`, los lanzadores, el entorno de la ventana, las copias de rescate, el
plugin y los horarios `weave-*` de `hermes cron`. Si hay tareas trabajando se
niega (`-Forzar` las corta).

No toca Hermes ni tus claves, tus proyectos, los módulos, las películas ni la
carpeta del código: al terminar dice dónde queda cada cosa. Los datos
(`data\`) se quedan, salvo con `desinstalar.ps1 -Todo`, que también borra los
registros y las skills instaladas desde el Workshop. Con `-ConGateway` quita
además el arranque automático del gateway.
