# Enrutado: clase de tarea → modelo → esfuerzo

Lo leen `weave/enrutado.py` y el clasificador. Es la tabla de partida de
`PLAN.md`. Los modelos van por su `id_api` de `precios.yaml`.

En el cliente de Weave esta tabla decide el modelo de cada tarea nueva (salvo
que el usuario elija otro). Dentro de Hermes, el plugin **solo anota** en
`eleccion_sombra` lo que habría elegido: ahí el modelo lo pone quien lo lanzó.
La tasa de éxito de cada (clase, modelo, esfuerzo) se ve con
`python -m weave exito`; de momento informa, no cambia la tabla.

## Tabla

| Clase | Qué entra | Modelo | Esfuerzo | Si sensible | Si prompt > 100k |
|---|---|---|---|---|---|
| auxiliar | Clasificar, extraer, titular, mensajes de commit; llamadas auxiliares de Hermes | claude-haiku-5-5 | low | claude-haiku-5-5 | deepseek-flash |
| exploracion | Exploración y búsqueda | claude-haiku-5-5 | low | claude-haiku-5-5 | deepseek-flash |
| mecanica | Ediciones mecánicas, código desde un plan, arreglos con tests | deepseek-v4-pro | medium | claude-sonnet-5-5 | |
| principal | Bucle principal de trabajo (clase por defecto) | claude-sonnet-5-5 | medium | claude-sonnet-5-5 | |
| dificil | Depuración difícil, arquitectura | claude-opus-5-5 | high | claude-opus-5-5 | |

Reglas:

- "Si sensible" gana siempre: un proyecto con `.weave-sensible` nunca va a
  DeepSeek.
- **Auxiliares de Hermes (visión y demás):** no se fija
  `auxiliary.vision.provider` en el `config.yaml` de Hermes. En `auto`, Hermes
  usa primero el modelo principal, luego OpenRouter y luego Nous. Con Claude
  como principal, las capturas las mira Claude; con DeepSeek, que no tiene
  visión, van a `nous/welcome` (gratis). Eso vale para proyectos normales y
  nunca para los sensibles, que por la regla de arriba siempre llevan Claude
  como principal. Weave marca como **fuga** cualquier llamada de un proyecto
  sensible que no vaya a Anthropic.
- "Si prompt > 100k" se aplica por llamada y cuenta toda la entrada (sin caché,
  lectura y escritura). Existe porque por encima de 100k Haiku 5.5 cobra cinco
  veces más.

## Señales

El clasificador mira el primer mensaje del usuario en cada turno, en
minúsculas y sin tildes. Gana la primera clase de esta lista que tenga una
coincidencia; si ninguna coincide, la clase es `principal`. Las llamadas
auxiliares de Hermes (títulos, compresión de contexto y demás) son siempre
`auxiliar`.

**Encargos largos:** si el mensaje pasa de 280 caracteres, nunca queda en
`exploracion` ni en `auxiliar`, que son para encargos cortos; pasa a
`principal`. (Una tarea de 84 llamadas acabó en Haiku por un «se encuentra
en…»; de ahí también que ya no exista la clave `encuentr*`.)

Cada clave casa con palabras completas: `format` no salta con "información".
Un `*` al final de una palabra acepta cualquier terminación: `fall*` casa con
"falla", "fallará" y "fallando". Úsalo solo en verbos claros, porque
`clasific*` también casaría con "el clasificador".

| Clase | Palabras clave (separadas por coma) |
|---|---|
| dificil | por que fall*, no se por que, depur*, debug*, bug intermitente, race condition, condicion de carrera, fuga de memoria, memory leak, arquitectura, disena el sistema, redisen*, cuello de botella |
| mecanica | renombr*, rename, mueve el archivo, mueve los archivos, formate*, aplica el plan, implementa el plan, sigue el plan, arregla* el test*, arregla* los test*, haz que pase*, fix the test*, typo, errata, actualiza los imports, reemplaz*, agrega tests, anade tests |
| exploracion | busc*, encuentra el, encuentra la, encuentra los, encuentra las, encuentra donde, donde esta, donde estan, lista los, explor*, que hace, explica el codigo, lee el, revisa como, find, search, where is |
| auxiliar | mensaje de commit, commit message, titula, pon titulo, resume, resumen, clasifica, extrae, traduce |

## Escalar

(Esta sección va después de la tabla de señales a propósito: el lector toma
la primera tabla bajo cada título.)

Desde el cliente: `/escalar` sube un peldaño de la escalera (y el esfuerzo);
`/escalar opus` va directo a ese modelo; `/escalar opus <mensaje>` además
manda el mensaje. La sesión de Hermes sigue con el modelo nuevo, que ve todo
lo anterior. Un proyecto sensible salta los peldaños de DeepSeek.

Escalera (de barato a caro): deepseek-flash → claude-haiku-5-5 →
deepseek-v4-pro → claude-sonnet-5-5 → claude-opus-5-5. Fable 5.2 solo a mano
(`/escalar fable`).

Fuera de la escalera vale cualquier proveedor de Hermes
(`Instructions/proveedores.yaml`), escrito `proveedor:modelo`:
`/escalar openrouter:casa/modelo:free`. Lo mismo para una tarea nueva con
`/modelo` o el botón de modelo del prompt.

Quién decide el modelo de una tarea nueva, por este orden: lo que el usuario
elige a mano para esa tarea; el modelo fijo de ajustes, si la selección
automática está apagada; esta tabla. Con el orquestador encendido, el encargo
va primero a un director (el de ajustes o el de la clase `principal`), que lo
reparte en pasos entre las clases de la tabla y los miembros que el usuario
haya añadido al equipo. Al acabar los pasos, ese mismo modelo revisa si lo
hecho cumple el encargo y puede repartir hasta tres correcciones.

Un proyecto sensible solo sale a Anthropic o a Gemini (API con clave), lo elija quien lo elija: la
tabla, el modelo fijo, la elección a mano, el director, cada paso del
orquestador y la escalada por tests pasan por la misma comprobación.

Escalada por tests (automática; se apaga en ajustes). Al acabar una vuelta,
Weave corre los tests. En rojo, le pide el arreglo al mismo modelo, una vez.
Si siguen en rojo, mira lo que hizo ese modelo y aplica la regla de dos ejes:

- no usó herramientas, no miró ningún archivo o no corrió los tests por su
  cuenta: no se esforzó. Mismo modelo, un nivel más de esfuerzo.
- miró el código, corrió los tests y aun así falló: no sabía. Modelo
  siguiente de la escalera, mismo esfuerzo.

Con el esfuerzo en `high` ya no sube más y pasa al modelo siguiente; en el
último peldaño queda subir el esfuerzo; con todo arriba, para y avisa. El
intento nuevo recibe el encargo entero, lo hecho y el registro del fallo.
Como mucho dos escaladas por mensaje del usuario (ajustes: de 1 a 4), y solo
en tareas cuyo modelo eligió Weave: si lo eligió el usuario, se queda con él.

Esfuerzo de razonamiento: Weave lo pasa siempre a Hermes (`--reasoning`), a
todos los proveedores. Sin él, DeepSeek razona en `high` por defecto. `none`
lo apaga.
