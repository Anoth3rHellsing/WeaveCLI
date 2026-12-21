# Weave — instrucciones para agentes

Este archivo lo leen Claude Code (vía `CLAUDE.md`), Antigravity y Hermes Agent.
Es la única fuente de reglas del proyecto. Mantenlo corto: todo lo que está aquí
se paga en cada sesión.

## Qué es

Weave es un proyecto de prueba: una capa de orquestación sobre Hermes Agent
(Nous Research) que reparte tareas entre modelos (Claude y DeepSeek de fábrica;
cualquier proveedor de Hermes si el usuario lo elige) gastando los menos tokens
posibles. No es un fork de Hermes: es configuración, plugins
y, más adelante, un panel web.

## Antes de trabajar

1. Lee `PLAN.md` y busca la **fase activa** (la primera con casillas sin marcar).
2. Trabaja solo dentro de esa fase. Si algo de una fase posterior parece
   necesario, anótalo en "Notas" de `PLAN.md` y sigue.
3. `docs/investigacion.md` es el informe de fondo (unas 8,000 palabras). No lo
   cargues entero: ábrelo solo cuando necesites el porqué de una decisión.

## Reglas

- **No se toca el núcleo de Hermes.** Todo va como plugin, configuración o
  envoltorio. Si una tarea parece exigir modificar Hermes, para y pregunta.
- **Python con librería estándar** (`sqlite3`, `json`, `pathlib`, `unittest`).
  No añadas dependencias sin preguntar antes.
- **Markdown para toda la documentación e instrucciones.** HTML solo como vista
  generada para personas, nunca como fuente.
- **Secretos fuera del repositorio.** Las claves (`ANTHROPIC_API_KEY`,
  `DEEPSEEK_API_KEY`) viven en `%LOCALAPPDATA%\hermes\.env`, que está fuera del
  repo. Nunca en archivos del repo, ni en logs, muestras o commits, y nunca
  se imprimen.
- **Nada marcado como sensible sale a DeepSeek ni a ningún otro proveedor
  sin que el usuario lo autorice a mano.** Si un proyecto o carpeta lleva la
  marca `sensible`, solo se usa Claude por Anthropic o Gemini por la API de
  Google con clave (`registro.PROVEEDORES_SENSIBLES`; Gemini, por decisión
  del usuario del 20-12-2026) y los proveedores que su dueño autorizó
  para ese proyecto en el cliente (`weave/autorizacion.py`, `[p] proyectos`).
  Se comprueba con `proveedores.permitido`, nunca comparando con "deepseek".
  Un agente nunca autoriza ni quita la marca: lo hace el usuario.
- **Cada tarea se cierra con tests.** Sin test que pase, la casilla no se marca.
- **Commits pequeños**, uno por paso que funciona, con mensaje en español que
  diga qué cambió y por qué.
- **No inventes precios ni nombres de modelo.** Salen de
  `Instructions/precios.yaml`; para lo que no está ahí, del catálogo diario
  (`weave/catalogo.py`: OpenRouter y models.dev), y entonces se dice de dónde
  sale. Los proveedores, de `Instructions/proveedores.yaml`. Si falta un dato,
  dilo.
- **El coste que se muestra es una estimación** y se etiqueta así siempre.

## Al terminar cada tarea

Cierra con tres líneas: qué hiciste, qué no comprobaste, y qué riesgo queda.
Después marca la casilla correspondiente en `PLAN.md`.

## Dónde está cada cosa

| Ruta | Contenido |
|---|---|
| `PLAN.md` | Fases, casillas, decisiones y pendientes |
| `Instructions/` | Material que se abre bajo demanda: precios, enrutado, proveedores, horarios (`horarios.yaml`) |
| `weave/` | Código del plugin |
| `tests/` | Tests (`unittest`) |
| `bench/` | Banco de tareas propio para medir cambios |
| `data/` | Base SQLite del registro. No se versiona |
| `docs/investigacion.md` | Informe de investigación del 24 de noviembre de 2026 |
| `docs/hermes-terminos.md` | Licencia de Hermes y términos de Nous Research frente a Weave; plan de independencia |

Las carpetas que aún no existen se crean en la fase que las necesita.

## Comandos

- Tests: `python -m unittest discover -s tests -t .`
- Hermes: `%LOCALAPPDATA%\hermes\bin\hermes.exe` (no está en el PATH de las shells viejas).
- Prueba de un proveedor: `hermes -z "hola" --provider deepseek -m deepseek-flash --reasoning none --ignore-rules --usage-file muestras\uso.json`
- Plugin: `weave/hermes_plugin` (`weave-registro`), enlazado como plugin de usuario de Hermes; escribe en `data/weave.db`.
- Gasto: `python -m weave hoy` · `python -m weave dias 7` · `python -m weave saldo` · `python -m weave cuadre` · `python -m weave sombra` · `python -m weave reclasificar PROYECTO CLASE`
- Escalada por tests (`ejecutor._escalar_por_tests`, `enrutado.eje_de_escalada`): tests en rojo tras el arreglo → más esfuerzo o modelo siguiente, solo si el modelo lo eligió Weave (`escalada` en ajustes). Cada intento queda en la tabla `intentos` (`weave/exito.py`); la tasa de éxito, con `python -m weave exito`. Toda llamada a Hermes pasa su esfuerzo por `enrutado.razonamiento`.
- Presupuesto (`weave/presupuesto.py`): tope en dólares y de vueltas por tarea (`/presupuesto`; de fábrica, en ajustes). Agotado, la tarea para y pregunta: no lo saltes mandando otra vuelta por otro camino.
- Cola (`weave/cola.py`; `/cola`): tareas en espera que salen por afinidad de caché y, las de DeepSeek, fuera de la hora pico. La estimación es un rango, nunca una cifra. El tablero (`/tablero`, `weave/kanban.py`) es el kanban de Hermes: no construyas otro.
- Hora pico (`weave/pico.py`): si algo iría a DeepSeek en hora pico, el cliente pregunta antes de mandar y ofrece Claude (por defecto), un gratuito de OpenRouter o la cola. No lo saltes ni ofrezcas OpenRouter a un proyecto sensible.
- Progreso (`weave/progreso.py`; `python -m weave progreso`): solo cuentan las tareas acabadas con tests en verde. Tutorial del primer proyecto: `/tutorial` (`weave/tutorial.py`).
- Horarios: `Instructions/horarios.yaml` → `python -m weave horarios [--aplicar]` (jobs `weave-*` de `hermes cron`).
- Banco de pruebas (`bench/`, `weave/banco.py`; formato en `bench/README.md`): `python -m weave banco lista` · `banco correr [--tarea T] [--brazo B] [--veces N] [--tope USD]` · `banco informe` · `banco importar N`. Cada ejecución llama a un modelo de verdad: nunca lo corras sin que el usuario lo pida.
- Modelos: `python -m weave catalogo [--refrescar] [--gratis] [--abiertos] [--proveedor P] [--buscar T]`. El catálogo (`data/catalogo/`) se refresca solo una vez al día; no manda ninguna clave. Un modelo se escribe `proveedor:modelo` (`openrouter:casa/modelo:free`).
- Ajustes (`data/ajustes.json`, `weave/ajustes.py`; pestaña AJUSTES o `[,]`): selección automática de modelo (apagada, manda el modelo fijo), modelo del chat, orquestador, favoritos e interfaz («open-coded» o «clean»). Todo lo que entra se valida: acaba en la línea de comandos de Hermes.
- Orquestador (`weave/orquestador.py`; `/orquestar` o en ajustes): un modelo director devuelve un plan `weave-plan` y cada paso lo hace el modelo de su miembro del equipo. El director elige por la clave del equipo, nunca por nombre de modelo. Al acabar los pasos, el revisor (el director, en sesión nueva y sin cambiar archivos) da un veredicto `weave-revision` y puede pedir hasta 3 correcciones, una sola ronda (`orquestador.revisor` lo apaga). Los tests se corren una vez, al final.
- Rendimiento (`rendimiento` en ajustes: auto, completo o ahorro): en ahorro los fondos quedan quietos y el cliente pregunta menos al servidor. Un bucle de dibujo nuevo pasa por `fotograma()` y respeta `ahorro()`; nada de `setInterval` rápidos ni animaciones CSS sin fin. El logo de «clean» es el SVG `#logov` (sin ASCII).
- Datos personales: ni carpetas de usuario, ni correos, ni la zona horaria de nadie en archivos versionados (`tests/test_repo_limpio.py` lo vigila).
- Colores del cliente: cada modelo tiene el de su proveedor (`proveedores.yaml`) con un matiz propio (`colorDe` en `panel.html`). No pongas colores por nombre de proveedor en el código.
- Panel: `python -m weave panel` → http://127.0.0.1:8765 (los bugs que envía el usuario quedan en `bugs/paquete-*.md`)
- Automejora: en el cliente, la pestaña UPGRADES abre el menú de mejoras modulares y del núcleo (el cliente arranca en CHAT; CODE es para tareas de tus proyectos). Las del núcleo son tareas en este mismo repo, en rama y con merge del usuario: nunca cambies `main` a mano desde una tarea.
- Módulos (pestañas que programan los agentes): proyecto aparte `Weave-modulos` junto a esta carpeta (`WEAVE_MODULOS` lo cambia); el contrato está en su `README.md` (lo genera `weave/modulos.py`). Se piden con `/modulo` o `[+ módulo]`: entrevista con un modelo barato, especificación aprobada y tarea normal. El backend de un módulo solo corre aprobado por hash. Módulos y visor de webs (`w`) se sirven en el puerto del cliente + 1 (otro origen).
- Ventana propia: `weave app` (pywebview, única dependencia fuera de la librería estándar, aprobada; vive en `%USERPROFILE%\.weave\venv`). Sin ella, abre el navegador.
- Recargar el plugin tras cambiar su código: `hermes gateway restart`
- GitHub: el código vive en `Anoth3rHellsing/WeaveCLI` y la tienda en `Anoth3rHellsing/WeaveWorkshop` (`weave/version.py`). Todo va por git (`weave/github.py`): sin API ni tokens, y nunca pregunta por credenciales.
- Publicar una versión: `python instalar/publicar.py X.Y.Z` (tests, revisión de claves en todo el historial, etiqueta `vX.Y.Z`, subida y release con el paquete). Solo subir `main`: `--subir`. `weave version` dice la tuya y la última; `weave actualizar` trae la última y reinicia. En el cliente, `[,] ajustes` busca actualizaciones a mano.
- Workshop (los tests de un módulo instalado de la tienda no se ejecutan: `.workshop-instalados`): `weave workshop lista` · `weave workshop publicar modulo ID` · `weave workshop publicar skill CARPETA`. En el cliente, `[k]` o UPGRADES → workshop. El backend de un módulo instalado sigue necesitando la aprobación del usuario.
- Proyectos con GitHub: en `[p] proyectos` se clona un repositorio y se trae o se sube su rama, siempre a petición del usuario y sin forzar. Un agente nunca hace `git push` (lo bloquea la barrera).
- Arranque vigilado: el cliente se lanza siempre con `python guardian.py panel` (lanzadores, `weave reiniciar`, `weave app`). Si no arranca: módulos congelados, base dañada a un post mortem y, si tampoco, una copia de rescate (último commit que funcionó o última versión de GitHub) en `~/.weave/rescate`, con los datos de siempre. `python guardian.py estado` dice qué pasó. **`guardian.py` no importa nada de `weave/` y solo usa la librería estándar: no lo cambies sin sus tests (`tests/test_guardian.py`).**
- Salud (`weave/salud.py`, `[7] salud` en UPGRADES): módulos congelados, post mortem en `data/postmortem/*.zip` (nunca se borra nada; se analizan con una sesión o se devuelven a su sitio) y la sesión de reparación, que trabaja en una rama de la instalación rota.
- Desinstalar módulos (`Modulos.desinstalar`, `[≡ módulos]`): todo módulo se puede desinstalar salvo los vitales (`modulos.VITALES`: chat, code, upgrades, ajustes). Uno del proyecto de módulos sale de `main` con un commit (nada se pierde); un integrado (`modulos.INTEGRADOS`: hoy, cine) se apaga y se reinstala. Un agente nunca desinstala por su cuenta.
- Cine (`weave/cine.py`, módulo integrado: su pestaña va con las de los módulos, no en la barra fija, y su API contesta 404 si está desinstalado): películas con la skill `sumi-e-canvas-film`. Cada película es una tarea con su rama en el proyecto de películas (`Weave-peliculas` junto a esta carpeta, marca `.weave-cine`; `WEAVE_CINE` lo cambia). El pedido es un tiquete de producción que se convierte en el bloque `# TIQUETE` de la skill, y la sesión arranca con la skill cargada (`-s`, una sola vez). El estudio enseña la película de la rama, su `GUION.md` y sus capítulos, y saca miniaturas (`data/cine/`) y títulos.
- Recargar el cliente tras cambiar su código (.py): `weave reiniciar` (se niega si hay tareas trabajando)
- Una vuelta que acabó sin guardarse (error o parada): `[G]` o `/guardar` la guarda y corre los tests sin llamar al modelo. No mandes «continúa» para eso.
- Parar una tarea corta también la vuelta dentro del gateway: en el acto por su WebSocket (`weave/cortar.py`, `prompt.cancel`) y, como red, bloqueándole las herramientas (`weave/vida.py`, tabla `paradas`). El plugin necesita `hermes gateway restart` para cargar cambios. El tique de `hermes gateway attach` es una credencial: nunca se imprime.
- Instalar en Windows: doble clic en `instalar\windows\instalar.cmd` (`instalar.ps1 -Simular` para ver qué haría). Deja gateway y cliente arrancando con Windows; los lanzadores van en `%USERPROFILE%\.weave`, no en AppData (la app MSIX desvía esas carpetas).
- Paquete para pasárselo a otra persona (Windows y macOS): `python instalar/empaquetar.py` → `dist/Weave-AAAAMMDD.zip` (en Windows, `INSTALAR.cmd`; en macOS, `bash instalar-mac.sh`). Lleva el último commit de Weave y de los módulos; nunca `data/`, claves ni nada de Hermes, y sin `PLAN.md`, `docs/` ni `bugs/` salvo con `--con-notas`. Si un valor del `.env` aparece dentro, no se escribe.
- Instalar en macOS: `bash instalar/macos/instalar.sh` (`--simular` para ver qué haría)
- Desinstalar: `instalar\windows\desinstalar.cmd` o `bash instalar/macos/desinstalar.sh` (`-Simular`/`--simular` enseña lo que haría; `-Todo`/`--todo` borra también `data/`). Cierra el cliente y quita lo que el instalador y el guardián dejan en el sistema, el plugin y los jobs `weave-*` de `hermes cron`; nunca Hermes, proyectos ni el código. Lo que el instalador o Weave pongan nuevo fuera del repo, se añade ahí. Un agente no lo corre de verdad en la instalación del usuario: sus tests usan carpetas temporales y `WEAVE_DESINSTALAR_SOLO_CARPETAS`.
- Motor directo (`weave/directo.py`; AJUSTES → «chat sin hermes», `motor_chat`): el chat de solo texto contra la API del proveedor, sin Hermes, para los proveedores con `api` y `url` en `proveedores.yaml`. Solo `urllib`. La clave va en la cabecera y nunca se imprime. CODE, orquestador, skills y horarios siguen siendo de Hermes: no los pases al motor directo sin sus tests. Sus tests no salen a internet (`tests/test_directo.py`).
- Prueba de modelos (`weave/prueba_modelos.py`; AJUSTES → gratuitos → «probar los modelos»): un «hola» a cada gratuito de OpenRouter por el motor directo, sin sesión ni Hermes, de uno en uno y con 30 s entre uno y otro (`PAUSA_S`). Solo la arranca el usuario: llama a modelos de verdad y gasta sus límites. Sus tests no salen a internet (`tests/test_prueba_modelos.py`).
- Instaladores nativos (`instalar/instaladores.py`, flujo `Instaladores` de GitHub Actions): `.exe`, `.dmg`, `.deb` y paquete de Arch con el mismo paquete dentro; al publicar una release el flujo se los adjunta. Son instaladores, no binarios congelados: Weave sigue siendo un repo git por usuario que se actualiza solo. El flujo no usa secretos: no le añadas ninguno.
- Pruebas con Hermes en `-z` (aprueba todo solo): siempre en un clon del repo, nunca en la instalación que usa el usuario. Nunca con DeepSeek en un proyecto `.weave-sensible`.
