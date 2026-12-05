# REIN Lean — Addendum a la crítica arquitectónica (Ronda 1)

2026-12-05 · verificación local sobre la estación de trabajo del dueño

La crítica de la Ronda 1 se escribió desde un chat web, sin acceso a la máquina. Este addendum
cubre lo que esa crítica declaró no haber leído ni ejecutado. **El veredicto MODIFY se sostiene**
(extraer un núcleo pequeño, congelar el driver de Orca, sin reescritura). Cambian cinco incógnitas,
que ahora tienen medición, y diez afirmaciones, que se corrigen o se matizan.

## Cómo leer las etiquetas

| Etiqueta | Significado |
| --- | --- |
| **EJEC** | Ejecutado o leído directamente en la máquina durante esta verificación |
| **SUB** | Medido por un subagente Sonnet en una sola pasada, sin segundo evaluador |
| **DOC** | Documentación oficial leída por un subagente; no comprobado por ejecución |
| **LAB** | Archivo de laboratorio que la Ronda 1 no leyó; las cifras citadas aquí se comprobaron contra el archivo |

Estado revisado: REIN `main` en `6a90aa8` (2.5.2), Orca 1.4.280, Claude Code 2.1.337. No se
modificó ningún archivo del repo ni de los proyectos; los datos crudos quedaron en un directorio
temporal de la sesión y no se versionan.

## 1. Incógnitas que ya tienen respuesta

### 1.1 H11 — ¿las Verification se pueden expresar como objetivos de test? (SUB)

**No alcanza el umbral.** La Ronda 1 propuso adoptar `Verify` como objetivos si 90 % o más de las
líneas históricas eran expresables. Son 66,6 %.

El corpus se reconstruyó con las reglas de `plan.py` y coincide exactamente con el del laboratorio:
3.027 Verification únicas, de 8.359 tareas en 1.997 archivos `tasks.md`, 690 cambios, unos 11 repos.

| Clase | Líneas | % |
| --- | ---: | ---: |
| Objetivo directo (archivo, id o filtro de test) | 1.855 | 61,3 |
| Objetivo detrás de un alias (`mise`, script) | 159 | 5,3 |
| Compuesta, todos los segmentos son objetivos | 2 | 0,1 |
| **Expresable como objetivo** | **2.016** | **66,6** |
| Suite completa o wrapper de CI | 472 | 15,6 |
| Compuesta: objetivo más una guarda que no es test | 219 | 7,2 |
| Compuesta sin objetivo | 182 | 6,0 |
| Comando que no es un test | 133 | 4,4 |
| Prosa | 5 | 0,2 |

- Admitiendo un nivel explícito para las suites completas se llega a 85,2 %. Sigue bajo 90 %.
- El residuo más grande es `mise run verify` (261 líneas, copiado entre tareas), luego `mise run test`
  sin filtro (71, más 50 con el filtro escrito en prosa, que nunca se ejecuta).
- Las guardas que acompañan a un objetivo son `grep`/`rg`, `openspec validate`, `git diff`,
  `test -f` y scripts de `node` o `python`.
- Varía mucho por repo: `proxima-api` 84,9 %, `proxima-storefront-v2` 67,8 %,
  `proxima-engineering` 59,9 %, `proxima-admin` 48,7 %, `proxima-infra` 0 % (terraform, cdk, curl).
- Ponderado por comando distinto en lugar de por tarea: 78,1 %.
- Límites: 33 de los objetivos son directorios, no archivos; 111 líneas de `test:impact` reciben
  rutas de código, no de test. No se comprobó que cada objetivo exista ni que pase. Revisión a ojo
  de 120 líneas: 0 errores de clase.

### 1.2 Las preguntas de texto libre de los workers (SUB)

En los 117 archivos de estado de Ship hay 181 gates del dueño resueltos (el laboratorio contó 183) y
65 preguntas de texto libre (contó 63). **Solo 2 (3 %) tenían la respuesta en el plan.**

| Categoría | n | % | Respuesta "sí, continúa" |
| --- | ---: | ---: | ---: |
| Entorno o tooling | 30 | 46 | 15 |
| No eran preguntas (avisos de Orca, checkpoints que el plan ordena, firmas previstas) | 14 | 22 | 4 |
| Alcance o permiso | 11 | 17 | 5 |
| El código contradice un supuesto del plan | 5 | 8 | 0 |
| Ambigüedad de especificación | 3 | 5 | 1 |
| Respondida en el plan | 2 | 3 | 0 |

- 25 de 65 respuestas (38 %) no aportaron información nueva.
- Casos repetidos: un rechazo falso de `guard` (8 veces); `.claude/rules` ausente en el worktree
  (4); un hook de commit que corre un script fuera del worktree (4); un criterio de aceptación que
  pide ejecutar un script del repo hermano que el brief prohíbe (4).
- Reparto por remedio: política o brief permanente del driver 27 (42 %); un plan o brief mejor 14
  (22 %); entorno 8 (12 %); no eran preguntas 10 (15 %); juicio irreducible del dueño 6 (9 %).
- Límites: un solo clasificador, 14 clasificaciones de baja confianza. No existe copia del plan tal
  como se despachó, así que «respondida en el plan» puede estar subestimada.

### 1.3 ¿Orca asigna una cuenta por worker? (EJEC)

**No.** `orca account select --agent <proveedor> --account <id>` cambia la cuenta de todo el host:
«applies to agents launched on this host after it». `orca orchestration worker-start` acepta
`--agent`, `--model`, `--effort`, `--base-branch` y `--on <servidor>`, y no tiene opción de cuenta.
La Ronda 1 solo conocía `account list` y `account add`; existen también `select` y `rm`.

Consecuencia: repartir workers entre cuentas exige cambiar un estado global entre lanzamientos, lo
que es una carrera si hay lanzamientos concurrentes, o usar otro servidor de Orca con `--on`.

### 1.4 Costo de perder la caché global con `gate.execution` (EJEC)

Sobre 10.043 registros reales de slots (de 39.829; el resto son fixtures de tests de REIN):

| Medida | Valor |
| --- | --- |
| Slots ejecutados | 6.589, que suman 6.470 min |
| Aciertos de caché | 3.307 (33,4 %), cuya duración original registrada suma 2.158 min |
| Aciertos en el nivel completo | 72 %, 1.640 min |
| Aciertos en el nivel tarea | 16 %, 254 min |
| Repos PROXIMA con `gate.execution` | 16 de 19 |
| Repos que activan `gate.execution.cache: true` | 0 |

La tasa semanal de aciertos fue de 31–46 % entre el 19 de octubre y el 22 de noviembre. Cayó a 19 %
y 15 % en las dos semanas siguientes, cuando aparecen los slots gobernados, con días de 0–3 % entre
el 29 de noviembre y el 2 de diciembre. Es una correlación: en esas semanas también cambió la
mezcla de versiones de REIN.

### 1.5 Tiempo de arranque (EJEC)

`rein --version` y `rein detect` tardan 0,04 s cada uno, medidos tres veces, aunque `bin/rein`
importa todos los módulos del driver al arrancar. Esto responde la pregunta 9 de la Ronda 1 y la
celda «lo que no medí» de su sección 15.

### 1.6 Sandbox de los workers, premisa de H12 (EJEC)

No está activo. No hay clave `sandbox` en la configuración de usuario de Claude Code ni en la de
`proxima-api`; el modo de permisos por defecto es `auto`; el driver no configura ningún sandbox y
`guard.py` se describe a sí mismo como detección, no prevención. El laboratorio adversarial observó
además dos workers con los avisos de permiso desactivados (LAB). `guard` no se puede relajar hoy.

### 1.7 Mensajería entre sesiones (EJEC y DOC)

`crossSessionInbound` no está configurado en ningún archivo de settings de la máquina (EJEC). Los
valores documentados son `accept`, `hold` y `refuse`; `refuse` en settings de proyecto prevalece
sobre cualquier otra fuente; una sesión `claude -p` sí recibe mensajes (DOC). El riesgo 5 de la
sección 5 sigue abierto.

## 2. Correcciones a la Ronda 1

1. **Los worktrees de subagentes sí pueden partir del `HEAD` local (DOC).** La Ronda 1 afirma que
   parten de la rama por defecto y que por eso el aislamiento nativo «no sirve para apilar»
   (sección 5, riesgo 3; sección 9, paso 5; tabla de la sección 13). La documentación describe
   `worktree.baseRef`: `"fresh"` es el valor por defecto y `"head"` parte del `HEAD` local, con
   commits sin publicar incluidos. No admite una rama arbitraria. Falta comprobarlo por ejecución.
   Un dato relacionado: un subagente en un worktree por defecto no carga el `CLAUDE.md` ni las
   reglas de ese worktree; usa las de la conversación principal.

2. **«Tres versiones ejecutándose» ya no describe la máquina (EJEC).** No hay ningún proceso de
   `rein` en ejecución y las tres rutas de instalación están en 2.5.2. El problema que queda es
   otro: las tres leen de fuentes mutables y sin sincronizar.

   | Ruta | Estado hoy |
   | --- | --- |
   | Plugin de Claude Code | Se lee en vivo desde el checkout de desarrollo (`plugins/rein`). Cambiar de rama en ese checkout cambia las skills de todas las sesiones. El registro `installed_plugins.json` aún dice 2.1.3 y es engañoso |
   | CLI global (`uv tool`) | Copia no editable construida desde el directorio local el 4 de diciembre. No sigue al repo |
   | Copia de Engineering | Fijada en `6a90aa8`. Los repos de PROXIMA enlazan sus skills por symlink al checkout local de Engineering, que está 2 commits detrás de su remoto y con cambios sin commitear |

   El paso 0 de la migración debe redactarse contra este estado.

3. **El núcleo tiene más de un punto de contacto con el driver (EJEC).** El import de
   `verify.py:671` existe y trae una función de 14 líneas (`task_verification_command`) más
   `verification_refusal`; moverla es trivial. Además: `routing` importa `quota`; `bin/rein` importa
   todos los módulos del driver al cargar; `plan_check` consulta los repos registrados en Orca a
   través de un callable. La extracción sigue siendo pequeña, pero el test de frontera del paso 1
   debe cubrir estos tres.

4. **La procedencia por campo ya existe a medias (EJEC).** `rein detect` devuelve `commandSources`
   (de dónde sale cada comando) y `missingCommands`. De la sección 10 faltan el atributo `verified`
   y la línea de consecuencia de cada desconocido.

5. **El hueco de vigencia de la auditoría, confirmado por ejecución (EJEC).** En un repo de prueba:
   se registró `APPROVED` declarando `a.py`; se modificó y se commiteó `b.py`; `rein review check`
   siguió respondiendo «APPROVED and current» con salida 0. Al modificar `a.py` pasó a obsoleta.
   Hoy lo compensan dos parches distintos: `quick_driver._approval_stands` exige que la revisión
   cubra las rutas de riesgo cambiadas, y el cierre nativo exige que cubra el worktree. El propio
   código lo reconoce en `quick_driver.py:531`. Refuerza la unificación del paso 3.

6. **Las sondas «retiradas» siguen activas (EJEC).** `graphify`, `serena` y `codegraph` están
   instalados en la máquina, y `rein detect` en `proxima-api` los informa como capacidades.
   `retrieval.codegraph` sigue sin lector, como ya dice `docs/reference.md`.

7. **«Ship, Quick y Orca no se midieron» es demasiado fuerte (LAB).** Hay datos observacionales de
   ambos: 118 ejecuciones de Ship, 119 de Quick, X1, X2, X5 y X7. Lo que no existe es una
   comparación con lo nativo. La frase correcta es «sin comparación».

8. **El enrutado del auditor descansa sobre menos de lo citado (LAB).** «Opus reprodujo un defecto
   en 4 de 5 auditorías» incluye tres auditorías en clones compartidos, una de ellas sin base de
   datos. Bloquearon el cambio 2 de 5 auditorías Opus y 0 de 3 Sonnet, sobre un solo candidato y
   como resultado post hoc. La regla «Sonnet local, Opus con riesgo» sigue siendo provisional.

9. **«REIN Lean fue el brazo más caro» no es una diferencia (LAB).** D costó $13,32 y B $12,98. La
   brecha de 2,6 % está bajo el umbral de 15 % del protocolo, y el propio RESULTS lo llama «no
   distinguible».

10. **Inconsistencias y umbrales (LAB).**
    - El escalado de modelo figura como «Retirar» en la sección 4 y bajo censo en la sección 16. El
      árbitro aceptó el censo: el escalado marca 0 usos porque nunca se configuró.
    - El paso 6 de la migración incluye sacar la medición del CLI. El árbitro ya rechazó ese
      movimiento (P7″(d)) por beneficio no demostrado y por el contrato del CLI.
    - Los rechazos falsos de `guard` (56 de 60) son en su mayoría de octubre, con drivers antiguos.
    - La regla 3 de la sección 14 se apoya en n = 3 de un solo canario, y la hipótesis registrada
      equivalente (HD2) quedó «no soportada».
    - H8 cita los umbrales de AC5, que pertenecen a otro experimento.

Cifras de la Ronda 1 comprobadas sin cambios (EJEC): 24.101 líneas de runtime; 35.603 líneas de
tests; las fugas de PROXIMA en las líneas citadas (`ship.py:60`, `integration_ready.py:15`,
`quick_driver.py:52`, `ship_done.py:37`, `gate_execution.py:21`, `rein-ship/SKILL.md:41`,
`rein-quick/SKILL.md:17`); `ship_state.load` mueve a un lado los archivos que no puede leer
(`ship_state.py:451`). La suite de regresión pasó con salida 0; hay 2.600 `def test_` frente a los
2.623 citados, y la ayuda lista 26 comandos de primer nivel frente a 27.

## 3. Evidencia de laboratorio que la Ronda 1 no usó (LAB)

- **Razones observadas para un supervisor externo.** En modo `claude -p`, Claude Code detiene las
  tareas en segundo plano a los 10 minutos del fin del turno. Un mensaje de otra sesión llegó a un
  brazo del benchmark. Matar una corrida exige matar el grupo de procesos entero. Las reactivaciones
  autoprogramadas dejaron sesiones ociosas. La sección 13 lista cuatro razones para Orca y omite
  supervisión y topes.
- **El invariante `base..head` y los planes apilados.** X5 muestra que el diff de un cambio apilado
  da 89 o 34 archivos según el padre se integre por merge o por squash, y el árbitro deja como no
  probado el caso de un padre con squash o borrado. Es el principal riesgo técnico del invariante
  de commit.
- **Qué fue el brazo D.** Un brief escrito por el laboratorio sobre Opus y Sonnet nativos con las
  skills y el CLI de REIN. No es Ship ni Quick. Pasó `--defer-full-test` de forma explícita, y el
  orden de los brazos no se contrabalanceó.
- **Valor de detectar Verification pesadas.** Las líneas pesadas corrieron 10 veces en 91 logs de
  Ship y nunca en rojo; el laboratorio califica el valor de «modesto».
- **Selección por cobertura (H6).** Parcialmente medida: las dos regresiones de D ejecutan líneas
  cambiadas y un selector por cobertura podría alcanzarlas; el escape de A no ejecuta ninguna y solo
  lo alcanza `alwaysRun`.
- **Ya propuesto en el plan de migración del benchmark:** `gate.alwaysRun`, el mapa de área a
  integración y la recertificación tras un arreglo. Son nuevos de la Ronda 1 y carecen de respaldo
  de laboratorio: el invariante de commit, `rein status`, los cinco verbos y la extracción del
  núcleo.

## 4. Qué cambia en la propuesta

| Punto de la Ronda 1 | Cambio |
| --- | --- |
| Sección 12, cambio 1, y paso 5 | `Verify` como objetivos no puede retirar los comandos libres ni `verification_scope`. Hace falta `Verify-command` con `Tier` como forma de primera clase, y un lugar para las guardas que no son tests. Decidir por repo: en `proxima-admin` la mitad no son objetivos |
| Sección 5, objetivo «reducir interrupciones» | Sí tiene mecanismo, y no es un plan mejor. El 42 % de las preguntas se resuelve con un brief permanente o política del driver: línea base de `guard`, hooks de commit, reglas ausentes en el worktree, scripts de calidad fuera del worktree |
| Sección 9, paso 5, y riesgo 3 | Apilar unidades dependientes en nativo es posible con `worktree.baseRef: "head"`. Comprobar por ejecución antes de darlo por resuelto |
| Sección 13, cuentas | Cerrado: Orca no asigna cuenta por worker. REIN no debe suponerlo |
| Sección 15 y Project Profile | 0,04 s por llamada. Ni la caché del perfil ni Rust tienen un costo que resolver |
| Paso 0 | Reescribir: ya no hay tres versiones, hay tres rutas que leen de fuentes mutables. El plugin leído en vivo desde el checkout de desarrollo es la más frágil |
| Paso 3, invariante de commit | Resolver primero cómo se define `base` en un plan apilado con squash |
| Paso 6 | Quitar el movimiento de la medición fuera del CLI, o reabrirlo con la revisión de contrato que pidió el árbitro |
| Decisión nueva | Activar o no `gate.execution.cache` en los 16 repos gobernados. La caché ahorraba cerca de un tercio de los slots |
| H12 | Bloqueada: no hay sandbox que verificar. `guard` se queda bloqueante |

## 5. Lo que sigue sin verificar

- El código de `execution_engine.py`, `integration-queue.py` y `quality.py` de PROXIMA Engineering.
- El cuerpo completo de `ship.py`, `ship_decide.py` y `guard.py`. Solo se leyeron los puntos citados.
- `worktree.baseRef` por ejecución.
- El número exacto de tests de la suite.
- H1 a H5, H7 a H10: ninguna lectura las convierte en medidas. Siguen siendo experimentos.
