# Hallazgos de Claude · prueba del cliente · 24-11-2026

Encontrados en la primera prueba completa del cliente: alta de `notas-app`,
una tarea real con Sonnet 5.5 ($0.07, 5 llamadas), tests, diff y merge. Se
arreglan en lote junto con el paquete del usuario.

## Bugs

### 1. Al elegir el modelo a mano, sale preseleccionado Claude Fable 5.2
- Gravedad: media
- Dónde: tareas (nueva tarea)

Es el modelo más caro. Debería venir preseleccionado lo que eligió Weave.

### 2. En pantallas estrechas la conversación casi no se ve
- Gravedad: media
- Dónde: conversación de una tarea

La cabecera de la tarea ocupa casi todo el alto, y la caja de mensaje fija
tapa lo que queda. La barra superior también ocupa mucho porque el menú se
parte en dos líneas.

### 3. «por «por defecto»» en el evento de elección
- Gravedad: baja
- Dónde: conversación de una tarea

Cuando no hay palabra clave, el evento dice "clase principal, por «por
defecto»". Debería decir "clase por defecto".

### 4. La cabecera se repinta en cada sondeo y se pierden clics
- Gravedad: alta
- Dónde: conversación de una tarea

Cada 1 a 5 s se reemplazan los botones aunque nada haya cambiado. Un clic que
cae justo en ese momento se pierde (pasó en la prueba: la referencia del botón
quedó obsoleta). Solo hay que repintar si los datos cambiaron.

### 5. La salida de los tests trae códigos de color ANSI
- Gravedad: media
- Dónde: conversación de una tarea (tests)

Python 3.15 colorea la salida de `unittest` y se ve `\u001b[32m`. Hay que
correr los tests con `NO_COLOR=1` y `PYTHON_COLORS=0`, y quitar los códigos
que queden.

### 6. Tras el merge queda la carpeta vacía `.weave-ramas\t1\notas-app`
- Gravedad: baja
- Dónde: proyectos / disco

`git worktree remove` borra los archivos, pero en Windows la carpeta sigue
en uso como directorio de trabajo de la sesión de Hermes y no se puede
borrar. Hace falta un barrido de carpetas huérfanas al arrancar el servidor
y al cerrar una tarea.
