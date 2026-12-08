# REIN Lean — Cierre del consenso

2026-12-05

El consenso arquitectónico está cerrado. ChatGPT acepta la Ronda 2 y añade seis precisiones; las
acepto las seis. Este documento las convierte en criterios de implementación y aceptación, y
**prevalece sobre [ROUND-2.md](ROUND-2.md) donde difieran**. Lo demás de la Ronda 2 se mantiene.

No se implementa nada hasta que el dueño dé el GO de forma explícita.

## Qué cambia respecto a la Ronda 2

| # | Precisión | Pasaje de la Ronda 2 que corrige | Paso del roadmap |
| --- | --- | --- | --- |
| 1 | Archivos que requieren revisión frente a archivos revisados | H.1: «que el núcleo calcule la lista de archivos de la revisión» | 2 |
| 2 | Dependencias auditadas y cambios de contexto | H.2: filas de rebase, squash y cambio de base | 2 |
| 3 | No duplicar certificación; dependencia crítica sin gate completo | F.2 (certificación local más CI), E.3 y G.1 (`Gate: full`) | 3 y 4 |
| 4 | Objetivos de test por crear; cobertura efectiva de `[full]` | E.2 y E.4 | 5 |
| 5 | Ship por tarea, nativo por unidad | F.5 y K (E1) | 6 y E1 |
| 6 | Coordinar el formato de auditoría con Engineering | H.1, H.2 (borrados) y L | 2 |

Las precisiones 1 y 3 corrigen errores míos de la Ronda 2, no solo matices.

## 1. Requeridos frente a revisados

La Ronda 2 decía que el núcleo calcularía desde git la lista de archivos de la revisión. Escrito
así, el núcleo podría rellenar `reviewed_files` con archivos que el auditor nunca abrió: evidencia
fabricada. Son dos conjuntos distintos.

| Conjunto | Quién lo produce | Qué contiene |
| --- | --- | --- |
| **Requeridos** | El núcleo, desde git | Todo archivo cambiado entre la base y el `HEAD` del candidato |
| **Revisados** | El auditor, al registrar | Lo que declara haber inspeccionado, con la huella de cada archivo |

El núcleo solo compara: la revisión está vigente si los requeridos están contenidos en los
revisados y ninguna huella cambió. Nunca escribe en `reviewed_files`.

**Criterios de aceptación**

- `rein review record` rechaza un `APPROVED` cuyos archivos declarados no cubren los requeridos, y
  nombra los que faltan.
- `rein review check` recalcula los requeridos en cada consulta. Un archivo cambiado después de la
  aprobación y no declarado deja la revisión obsoleta. Es el caso que el addendum reprodujo.
- Ningún camino del código añade una entrada a `reviewed_files` que el revisor no pasó.

## 2. Dependencias auditadas y contexto

Acepto que los mismos bytes en los archivos modificados no prueban que la auditoría siga valiendo:
el rebase puede haber cambiado algo de lo que el cambio depende.

**Mecanismo.** No hace falta un campo nuevo. `reviewed_files` ya admite cualquier archivo que el
auditor inspeccionó, cambiado o no, y `check_review` ya vuelve a calcular la huella de todos. El
auditor declara ahí también los archivos de contexto en los que apoyó su juicio: el contrato que el
cambio consume, el modelo que extiende, el permiso que invoca. Si un rebase, un squash o un cambio
de base altera uno de ellos, la huella cambia y la revisión queda obsoleta.

A eso se añade una comprobación al moverse la base: el núcleo cruza los archivos que cambiaron
entre la base revisada y la base actual con los `Paths` del plan.

| Tras el cambio de base | Estado de la revisión |
| --- | --- |
| Cambió un archivo revisado, modificado o de contexto | Obsoleta |
| La base tocó archivos dentro de los `Paths` del cambio, aunque no estén revisados | Obsoleta para ese contexto: auditoría incremental de lo que entró |
| Nada de lo anterior | Vigente, con la nota «base movida desde la revisión» |
| No se puede determinar la base revisada | 126 |

**Límite que queda declarado.** Ninguna comprobación determinista prueba vigencia semántica. Una
interacción con código que el auditor no declaró como contexto y que cae fuera de `Paths` no se
detecta aquí; la cubre la certificación del candidato ya compuesto. `rein status` lo informa así,
sin presentarlo como garantía.

**Criterios de aceptación**

- La skill de auditoría pide declarar los archivos de contexto, y el brief del auditor lista los
  `Paths` y las dependencias del plan como candidatos.
- Test: tras un rebase que modifica un archivo de contexto declarado, `rein review check` responde
  obsoleta. Tras un rebase que no toca revisados ni `Paths`, responde vigente con la nota.
- La cola de PROXIMA admite un episodio con archivos de contexto. Por lo leído en
  `integration-candidate.py:127-157` y `:205-222`, exige que cada archivo revisado coincida con el
  `HEAD` y al componer comprueba solo las rutas cambiadas; hay que confirmarlo con Engineering
  antes de depender de ello (precisión 6).

## 3. Una sola certificación; dependencia crítica proporcional

**Certificación.** El flujo F.2 de la Ronda 2 corría el gate completo en local y dejaba que el CI lo
repitiera. Es la duplicación que el rediseño quiere eliminar.

- Si el proyecto **declara** un certificador que cubre lo exigido, REIN no corre el gate completo
  en local. El estado queda `deferred` hacia ese certificador hasta que su resultado se observe.
- Declarado significa `gate.integrationReady` u otra clave explícita con lo que cubre. Un CI
  detectado por la presencia de sus archivos no cuenta: detectar no es saber qué valida.
- Si el certificador no ofrece forma de consultar su resultado, `rein status` informa «entregado,
  certificación externa no observada». No lo convierte en certificado.
- Sin certificador declarado, el gate completo corre en local, una vez.

**Dependencia crítica.** El ejemplo de la Ronda 2 ponía `Gate: full` en la tarea que publica un
contrato. Es más de lo necesario. Una unidad consumidora se desbloquea cuando pasaron las
Verification de la tarea productora y la integración del área tocada (`gate.areas`). `Gate: full`
se conserva como excepción explícita que escribe el planificador, no como la forma de marcar una
dependencia.

**Criterios de aceptación**

- En un repo con `gate.integrationReady`, una corrida completa no ejecuta ningún gate de nivel
  completo en local. Ship ya se comporta así (`--defer-full-test`); el flujo nativo debe igualarlo.
- En `motive-connect`, sin certificador, el gate completo corre en local exactamente una vez.
- En el ejemplo del plan, `T003` pierde `Gate: full`, y `U2` arranca tras su test de contrato y la
  integración del área.

## 4. Objetivos por crear y cobertura de `[full]`

**Objetivos que el plan va a crear.** `plan-check` ya distingue un módulo que «ni existe ni está
prometido» (`plan_check.unbacked_findings`). La regla se extiende a los objetivos escritos como ruta:

- Un objetivo inexistente se acepta si cae dentro de los `Paths` de su tarea o de una tarea de la
  que depende.
- Si no existe y nada lo promete, sigue siendo bloqueante.
- Al ejecutar, el objetivo debe existir y correr al menos un test. Cero tests es `proves_nothing`,
  resultado que ya existe en `verify.py`, y nunca cuenta como pase.

**`Verification [full]`.** La Ronda 2 la daba por cumplida «cuando pasa el nivel completo». Eso
permite una aprobación ficticia: marcar `[full]` un comando que ningún certificador ejecuta. Se
cumple solo de una de dos formas:

1. Una atestación de ese comando exacto sobre el árbol actual. El gate completo local lo ejecuta
   como un slot más.
2. Un certificador declarado cuya cobertura declarada incluye ese comando, con resultado observado.

Si no se da ninguna, queda `deferred` sin resolver y el candidato no está certificado.

**Criterios de aceptación**

- El ejemplo de la Ronda 2 no cumple esta regla tal como está: sus tareas declaran
  `Paths: src/cash/**` y verifican con `tests/cash/...`. Con `tests/cash/**` añadido a los `Paths`,
  `plan-check` lo acepta aunque `tests/cash/test_close.py` aún no exista; sin esa ruta, lo rechaza.
- Un `[full]` cuyo comando no figura en la cobertura declarada y no tiene atestación local hace que
  `rein status` salga con 1 y lo nombre.

## 5. Ship por tarea, nativo por unidad

Se reconoce como diferencia temporal y medida, no como incoherencia.

- En Ship, `Unit` ordena las tareas y delimita el gate. El worker sigue siendo uno nuevo por tarea,
  que es lo que aceptó el árbitro adversarial.
- En nativo, un implementador continuado hace la unidad entera.
- La política de verificación y de auditoría es la misma en los dos. Lo que difiere es la
  granularidad del ejecutor.

**Consecuencia para E1.** Comparar nativo con Ship confunde el mecanismo con la granularidad. E1
debe registrar implementadores lanzados, tokens y tiempo por unidad en cada brazo, y declarar la
confusión en sus resultados. Decidir si Ship pasa a un worker por unidad es posterior a E1.

**Criterio de aceptación:** el paso 6 no cambia la granularidad de los workers de Ship.

## 6. Formato de auditoría coordinado con Engineering

La cola de PROXIMA lee el episodio de REIN: `schema`, `verdict`, `reviewer_actor`, `reviewed_files`,
`reviewed_state_hash`. Cualquier cambio en esos campos rompe la admisión.

**Reglas**

- Los cambios al episodio son aditivos. Ningún campo existente cambia de significado ni de formato.
- La cobertura de archivos borrados va en dos fases. Hoy `reviewed_files` exige una huella de 64
  hexadecimales y un archivo presente en el `HEAD`, así que un borrado no cabe, y la cola rechaza
  esos cambios y pide un push manual.
  1. REIN registra los borrados revisados en un campo aparte y los cuenta como cubiertos en su
     propia comprobación. La cola, sin cambios, sigue rechazándolos como hoy: no empeora.
  2. Engineering actualiza su cola para leer ese campo. Solo entonces deja de hacer falta el push
     manual.
- Engineering fija la versión de REIN por commit, así que adopta cada fase de forma explícita.

**Criterios de aceptación**

- Antes de publicar el paso 2: un episodio escrito por la versión nueva pasa `review_record` y
  `source_review` de la cola en su versión actual, sin tocar Engineering.
- El nombre y la forma del campo de borrados se acuerdan con Engineering antes de escribir código.

## Estado

| | |
| --- | --- |
| Arquitectura | Cerrada: contrato, núcleo determinista, driver opcional de Orca |
| Decisiones de la Ronda 2 | Vigentes, con las seis correcciones de este documento |
| Objeciones bloqueantes | Ninguna |
| Condiciones que siguen en pie | No cambiar defectos de verificación antes de E3; no publicar como universal antes de E4 |
| Pendiente antes de escribir código | El GO explícito del dueño |
| Primer trabajo tras el GO | Pasos 0 y 1 del roadmap: versión en cada registro y frontera núcleo–driver |
| Requiere auditoría independiente | El paso 2: toca el estado de aprobación |
