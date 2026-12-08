# REIN 3.0 — Certificación final

Fecha: 2026-12-07. Rama `feat/rein-3` (REIN) y `rein-3-contract` (PROXIMA Engineering).
Hasta la certificación no hubo merge, release ni migración. Tras la decisión del dueño (sección 1) la rama
se publica en `main` por PR como `3.0.0`; 2.5.2 queda en el tag `rein--v2.5.2`. Ningún proyecto se migró.

## 1. Veredicto

**RELEASE READY**, con una limitación aceptada por el dueño.

Sobre el candidato `16918ba` la suite completa pasa (2421 tests), la auditoría independiente final lo aprueba,
el canario con PROXIMA Engineering pasa 56 de 56 y la ronda E4 final confirma cerrados todos los hallazgos
anteriores. Esa ronda dejó un hallazgo que, por la regla acordada, contaba como bloqueante:

- **F13a** — en un sistema de archivos que no distingue mayúsculas (macOS), renombrar un archivo **rastreado**
  cambiando sólo mayúsculas (`Helper.py` → `helper.py`, con `mv`, no con `git mv`) deja `git status` limpio y
  `rein status` en 0, aunque `import Helper` ya falla y un gate nuevo sale 1. Existe desde antes de esta fase
  (igual en `c9b09ea`); el caso sin rastrear sí se detecta.

No lo corregí ni lo rebajé por mi cuenta. El 2026-12-07 el dueño, con el caso explicado, decidió dejarlo
anotado como límite y publicar: queda escrito en `docs/reference.md` ("What git itself does not record").
Lo que pesó: lo que se commitea desde ese árbol sigue siendo `Helper.py`, exactamente lo que se probó (el
certificador de Engineering trabaja sobre commits, no sobre el working tree); en Linux, donde corre CI, el
caso no existe; y el siguiente `rein gate` falla.

El veredicto de la ronda E4 13 sigue siendo FAIL por la letra de la regla; lo que cambia es la decisión del
dueño sobre ese único hallazgo. Todo lo demás de este documento está comprobado sobre el SHA que cada
sección nombra.

## 2. Candidato certificado

| | SHA | Qué es |
|---|---|---|
| REIN, candidato congelado | `16918ba9ee209e24bfc2d3fdb66f59979701d799` | último commit con cambios de runtime o tests |
| REIN, punta de la rama | la de este documento | añade evidencia, este archivo, la línea de F13a en `docs/reference.md`, el commit de versión `3.0.0` y dos arreglos de tests hallados por CI (sección 4); `git diff 16918ba..HEAD -- plugins` sólo muestra la cadena de versión |
| PROXIMA Engineering | `6a900cb10fb11265726d1248e5bd054382cf1e2f` | rama `rein-3-contract`, publicada en `origin`: 11 commits sobre `a21b872b` más un merge de `main` `185aca91` (D76) |
| Punto de partida | `0763517` | arquitectura aprobada; 33 commits después hasta el congelado |

Sobre `16918ba` se ejecutaron: la suite completa, la auditoría independiente final, el canario PROXIMA y la
ronda E4 dirigida. Sobre commits anteriores (se dice cuál en cada sección): Orca real, las rondas E4 completas
y el gate de REIN sobre sí mismo. Entre el commit de la prueba Orca (`d378d39`) y el congelado, el runtime
cambia en 4 archivos del núcleo de evidencia (`bin/rein` +5, `gate_cache.py` +66/−28, `gate_run.py` +2,
`status.py` +2/−1); ningún archivo del driver cambia. `main` de Engineering avanzó durante esta fase hasta `185aca91` (hotfix de memoria D76) y la rama chocaba
en una línea de `scripts/test-execution-engine.py`; se resolvió con un merge de `main` en la rama (`6a900cb1`,
sin reescribir historia), que deja los scripts del contrato idénticos a los revisados en `cc664b12`.

## 3. Correcciones realizadas desde `0763517`

**B01 — base ambigua en un repo local sin remoto.** `--base HEAD` con trabajo commiteado se rechaza (126).
El inicio del trabajo se registra una vez en `refs/rein/start`; si alguien lo nombra con `--base`, REIN no
puede verificarlo, así que lo guarda en `refs/rein/start-named` y `rein status` repite la nota
(`named with --base … REIN cannot verify`) mientras ese ref exista: ningún review la borra. Una base que ya
contiene HEAD se rechaza (126). Un repo de una sola rama sin remoto sigue funcionando.

**H01 — un test que sale 0 sin ejecutar nada.** Tres resultados: pasó, falló, no observado (126). Sólo
cuenta la línea de resumen completa de un runner conocido (unittest, pytest, jest, vitest, mocha, phpunit,
rspec, cargo, go, `node --test`) o la expresión que el proyecto declara en `gate.testEvidence`. Un resumen
de fallos manda aunque el comando salga 0. Un gate completo sin comando de test es 126. Los códigos de
color no lo engañan y los reconocedores tienen tiempo acotado.

**Endurecimiento hallado por las rondas E4 y las auditorías** (cada uno con test de regresión en
`tests/test_e4_round4.py`, `tests/test_p0.py`, `tests/test_exit_classes.py`, `tests/test_config_shape.py`):

- configuración: un valor de tipo incorrecto o `null` es error de configuración y todos los comandos lo rechazan;
- certificador: la respuesta debe traer el mismo `head` **y** el mismo cambio;
- review: el cambio aprobado que entra a la base con los mismos bytes no invalida su propio review;
- cargo: un binario de tests que anuncia `running N tests` y termina sin `test result:` no cuenta;
- archivos ocultos a git (`--assume-unchanged`, `--skip-worktree`): entran en el cambio (riesgo y review) por
  contenido, modo o reemplazo; un sparse checkout legítimo no se toma como borrado; `status` los nombra;
- identidad del árbol: incluye un repositorio anidado sin rastrear, a dónde resuelve cada enlace del árbol
  (también el que vuelve al repo pasando por un enlace externo), y lo que alcanza cualquier enlace que
  sale del árbol (rastreado, sin rastrear, o sólo en el working tree), siguiendo los enlaces internos y
  registrando a dónde resuelve cada uno; el bit ejecutable de un archivo sin rastrear; cada entrada entra
  como un resumen de tamaño fijo, así el contenido de un archivo no puede hacerse pasar por otra entrada;
  nada bloqueante se abre (FIFO, dispositivos);
- sin identidad no hay verde: repositorio anidado ilegible o directorio externo de más de 2000 archivos →
  `gate` y `status` 126 con el motivo;
- `--no-render` queda registrado y `status` lo dice; un gate que no puede escribir su log lo dice;
- Orca: el worker de Ship espera la respuesta del dueño (`ASK_WAIT`); `rein watch --once` dice `STOPPED`
  cuando el driver murió.

No se debilitó ninguna aserción: los fixtures que imprimían `1 passed` pasaron a imprimir un resumen real
(`1 passed in 0.01s`) porque el reconocedor es más estricto; las auditorías 4 a 13 lo revisaron en cada delta.

## 4. Suite completa

`python3 -m unittest discover -s tests` sobre un checkout limpio y separado de `16918ba`:

```
Ran 2421 tests in 1349.812s
OK (skipped=9)
```

Una sola ejecución sobre el candidato final. Ejecuciones previas completas sobre candidatos anteriores:
`d378d39` 2413 OK, `e4c7407` 2416 OK, `91e2438` 2418 OK, `c9b09ea` 2419 OK.

**CI del PR a `main`** (Linux, Python 3.9 y 3.12; primera vez que 3.0 corre ahí). Encontró dos problemas de
los tests, no del runtime, ambos anteriores a esta fase y ocultos porque la rama nunca había corrido en CI:

- Tres fixtures de `tests/test_p0.py` ejecutan un check que importa un módulo del repo de prueba. Sin
  `PYTHONDONTWRITEBYTECODE` en el entorno, ese check escribe `__pycache__` en el árbol que se está certificando
  y el gate responde `treeChanged` (lo correcto). La máquina de desarrollo y los scripts de las rondas E4
  tenían esa variable; CI no. El entorno de los fixtures ahora la fija (`01d002f`); ninguna aserción cambió.
  Consecuencia práctica: un proyecto Python que no ignore `__pycache__` verá su gate salir 1 nombrando esos
  archivos hasta que los ignore.
- `tests/test_check_evidence.py` (REIN frente a salida real de pytest 9.2.0) no cargaba como lo invocaba CI, y
  su sustituto del gate descartaba el `tier` y la `base` que el driver le pasa, así que el gate no podía
  determinar el cambio (126, la regla de B01). Corregido (`e2926fd`); los 7 casos pasan con pytest real.

Sobre el commit de versión, la suite completa volvió a pasar aquí con Python 3.9 (2421 OK) y, tras el primer
arreglo, sin `PYTHONDONTWRITEBYTECODE` (2421 OK). En CI, el job de 3.12 pasó los 2421 tests en Linux.

**REIN sobre sí mismo** (`rein gate --timeout 3000` y `rein status`, base `main`; ejecutado sobre `91e2438`,
no repetido sobre `16918ba`):

```
test       [ok    ] exit=0  953551ms  $ python3 -m unittest discover -s tests -q
verify#1   [failed] exit=1      43ms  $ python3 -m unittest tests.test_backlog
gate exit 1 · status exit 1 · review: missing
```

El slot de test pasa por el gate propio. El gate no queda en verde y REIN **no** certifica su propia rama,
por tres motivos que conviene que decida el dueño, no yo:

- `verify#1` viene del plan de la **base** (`tasks.md` en `main`, un cambio de la era 2.5 cuya verificación
  nombra `tests.test_backlog`, módulo que 3.0 elimina). REIN lee el plan de la base a propósito: un cambio no
  adelgaza el plan con el que se le juzga. Retiré `tasks.md` en esta rama (commit `518f1d7`), lo que deja de
  fallar sólo después del merge.
- La rama modifica `flow.config.json`, así que exige un review registrado. La revisión independiente existe
  como informes ligados a SHA (sección 5), no como episodio `rein review record`.
- Con el presupuesto por defecto (900 s) el slot de test agota el tiempo en esta máquina cuando hay otra
  carga (126). La suite tarda entre 15 y 20 minutos; el repo no declara un presupuesto propio.

## 5. Auditoría independiente

Auditor: Claude Opus en sesión separada, sólo lectura, sin haber implementado nada. Informes en
`docs/research/2026-12-05-rein-lean/experiments/AUDIT-3.0-{3..13}.md`.

| Auditoría | Commit | Veredicto | Qué pidió |
|---|---|---|---|
| 3 | `ded60ad` | CHANGES REQUESTED | inicio nombrado silencioso; regex cuadrática; color |
| 4 | `2e9b148` | CHANGES REQUESTED | regex aún cuadrática; cualquier review borraba la nota |
| 5 | `63213d1` | CHANGES REQUESTED | archivos ocultos: sparse checkout y nombres no ASCII |
| 6 | `863e377` | CHANGES REQUESTED (nada bloqueante) | repo anidado ilegible; nombres con comodines |
| 7 | `d378d39` | **APPROVED** | dos menores |
| 8 | `e4c7407` | **APPROVED** | un menor |
| 9 | `d9ac58a` | CHANGES REQUESTED | un enlace identificado sólo por su texto |
| 10 | `91e2438` | **APPROVED** | ninguno (ni bloqueante, ni importante, ni menor) |
| 11 | `c9b09ea` | **APPROVED** | cuatro menores (sección 10); ninguno bloqueante ni importante |
| 12 | `333a206` | CHANGES REQUESTED | A1: dos árboles distintos con la misma identidad si un archivo sin rastrear imita la entrada siguiente (ya existía) |
| 13 | `16918ba` | **APPROVED** | tres menores, todos anteriores a esta fase (sección 10) |

Todo lo importante o bloqueante de cada informe se corrigió y lo re-revisó la auditoría siguiente.

## 6. E4 — Rust, Python, Node, Go

Evaluador adversarial: Claude Sonnet en sesiones separadas, sin poder tocar el código, con repos de prueba
aislados. Regla: es bloqueante cualquier forma de que `rein status` salga 0 para un árbol cuyo contenido, tal
como lo cargan los checks, difiere del que pasó el gate, con configuración por defecto y fuera de los límites
documentados. Informes: `experiments/E4-3.0-RESULTS-{4..13}.md`.

| Ronda | Commit | Veredicto | Qué quedó |
|---|---|---|---|
| 4–7 | `ded60ad`, `2e9b148`, `63213d1`, `863e377` | FAIL | cada una halló bloqueantes o regresiones que la siguiente confirmó corregidos (detalle en sus informes) |
| 8 | `d378d39` | FAIL | F8a (ruta rastreada que es enlace sólo en el working tree) y F8b; corregidos |
| 9 | `e4c7407` | FAIL | F9a: una forma más de la misma familia de enlaces (corregido) |
| 10 | `d9ac58a` | **PASS** | barrido completo, 5.052 comandos |
| 11 | `91e2438` | FAIL | F11a: enlace que vuelve al repo pasando por un enlace externo (corregido en `c9b09ea`) |
| 12 | `c9b09ea` | FAIL | F12a: bit ejecutable de un archivo sin rastrear (corregido en `333a206`) |
| 13 | `16918ba` | FAIL por la regla | F13a: renombrado sólo de mayúsculas de un archivo rastreado (aceptado por el dueño como límite, sección 1) |

**Ronda 13 sobre `16918ba`** (dirigida, no el barrido completo):

| Qué | Resultado |
|---|---|
| F12a (bit ejecutable) | cerrado: `status` 1 tras `chmod +x` y 0 al restaurar; 12 fixtures en cargo, unittest, `node --test` y go |
| A1 (colisión de identidad, auditoría 12) | cerrado de punta a punta: 4 formas dan verde falso en `c9b09ea` y `status` 1 en el candidato |
| F11a | cerrado: 14 de 14 |
| Evidencia que no se pierde cuando nada cambia | 70 de 70 y 50 de 50, en 5 ubicaciones (incluidos `/tmp` y `/var/folders`) |
| Matrices de enlaces | 198 + 68, mismos resultados que la ronda 12; 54 variantes, 0 verdes falsos |
| Comparación con la ronda 12 | 691 de 693 claves idénticas; las 2 distintas son F12a, ahora correcto |
| Flujos de control | las 9 filas en los 4 stacks, idénticas a la ronda 12 |
| Un nivel más allá (tipo y metadatos de archivo) | 48 fixtures: 37 correctos, 7 dentro de límites documentados, 3 que responden 126 o son conservadores, **1 verde falso (F13a)**; 0 cuelgues, 0 tracebacks |

Alcance real: las matrices de enlaces y de metadatos se ejecutaron con fixtures de Python/unittest (el código
de identidad no depende del runner); el bit ejecutable y los flujos de control, en los cuatro stacks (cargo
1.99.1, Python 3.13.15, Node 24.21.0 con `node --test`, Go 1.27.4) en macOS. **No ejecutado** en la ronda 13:
el resto del barrido completo de la ronda 10 (unas 1.500 claves), pytest, jest, vitest, mocha, rspec,
phpunit, pnpm/yarn, bun, Gradle/Maven, `rein ship`/`quick`/`done`/`watch`, Orca, `gate.execution`, Linux.
El último barrido completo es el de la ronda 10 (`d9ac58a`), con veredicto PASS; desde entonces el runtime
sólo cambió en `gate_cache.py`.

## 7. Orca real

Corrida 4, `d378d39`, Orca 1.4.280, workers Claude Sonnet, canarios aislados
(`rein3-ship-canary`, `rein3-quick-canary`). Evidencia: `experiments/E2E-3.0-RESULTS-4.md` y `orca-run-4/`.

| Escenario | Resultado |
|---|---|
| Ship con pregunta de producto | PASS: preguntó una vez, Orca avisó "coordinator stopped" a los 3 s, el worker esperó 2 min 49 s y usó la respuesta del dueño |
| Auditoría independiente | PASS: otra terminal y otra sesión; `rein status` 0 coincide con el estado del driver |
| Quick con Sonnet | PASS (`quick done` 0, `status` 0) |
| Cancelar con implementador activo | PASS: sin procesos huérfanos, nada aprobado, trabajo sin commitear intacto |

La corrida 3 (`abe3764`, `E2E-3.0-RESULTS-3.md`) cubrió además dos workers simultáneos en dos repos y
recuperación tras matar el driver; no se repitieron en la corrida 4. Abiertos, menores: el brief de Quick dice
a la vez "espera mi visto bueno" y "commitea y reporta" (el worker pregunta en su terminal y `quick answer`
no ve la pregunta); la pestaña del driver queda abierta tras cancelar hasta `rein done`.

## 8. Contrato con PROXIMA Engineering

Rama `rein-3-contract`. El certificador responde `status <change> --head <sha>` con el `head` real de la
cola, nunca el argumento; REIN sólo certifica si dice `integrated`/`published`, el `head` es el pedido y el
cambio es el pedido. Lee episodios de review de esquema 1 y 3; el motor de ejecución lee `REIN_EXEC_*`.

Canario (`experiments/proxima-canary/run.sh`, clones aislados, sin red, sin tocar ningún repo activo):

| REIN | Engineering | Escenarios | Tests propios de Engineering |
|---|---|---|---|
| `16918ba` | `cc664b1` | 56 de 56 PASS, 0 sin ejecutar | 259 ejecutados, 0 archivos con fallos (esquemas 1 y 3) |
| `16918ba` | `6a900cb` (con `main` D76) | 56 de 56 PASS, 0 sin ejecutar | 266 ejecutados, 1 fallo: un test nuevo de D76 sensible a la carga (abajo) |

Registros: `experiments/proxima-canary/rerun-16918ba.log` y `rerun-16918ba-eng-6a900cb.log`. El mismo
resultado de la primera fila se obtuvo antes con `c9b09ea` + `cc664b1` y con `91e2438` + `3045586`.

El fallo de la segunda fila es `test_a_job_under_critical_pressure_stays_queued_with_the_reason`, un test
que llegó con D76 desde `main` (afirma que una espera medida supera 0,3 s; midió 0,154 s). Con la máquina
cargada (load ~29: la ronda E4 corría a la vez) falla 1 de 15 veces en la rama **y** 1 de 15 en `main`
`185aca91` sin la rama; sin carga pasa 6 de 6 en ambos. No lo introduce el contrato. Fuera del canario, las
once suites de Engineering pasan sobre `6a900cb1` con esquemas 1 y 3 (motor: 59 tests).

El hook `quality-gate` de Engineering (regla D69) rechazó el primer push con 31 hallazgos en el código del
contrato (funciones sin anotar, complejidad, tamaño). No se saltó el hook: el commit `cc664b12` extrae
helpers y mueve tres funciones sin cambiar comportamiento. Un revisor independiente (Opus, sólo lectura)
comparó cada función con su original y lo aprobó (`experiments/ENGINEERING-REFACTOR-REVIEW.md`): ningún
camino cerrado quedó abierto, 218 tests en verde con esquemas 1 y 3, dos menores (cambió el texto de ayuda
de `--head`; dos funciones movidas ya no se parchean desde `queue`). No verificó `test-quality.py`. Después
el push pasó los hooks (`no-push-to-main`, `harness-sealed`, `quality-gate`; con el merge, también
`forjen-shadow`). El revisor vio `cc664b12`; el merge posterior no cambia esos scripts. En una ejecución anterior con la máquina cargada
(suite y evaluadores a la vez) la fila X1b, que ejercita sólo el motor de Engineering, agotó su cola de 20 s;
repetida sin carga pasa en 1,2 s.

Cubre: SHA correcto, incorrecto y ausente; evidencia pendiente, fallida y obsoleta; árbol modificado
después de certificar; develop forzado; compatibilidad 2.5.2; esquemas 1 y 3; motor de ejecución.
"CI completo una vez por candidato integrado" se conserva.

**Precondición Angular** (`docs/migration-3.0.md`): al quitar el selector Angular de REIN, la selección por
grafo de 2.5.2 queda en "spec hermano". `proxima-admin`, `proxima-hub` y `proxima-pos` deben migrar con
`gate.affected: "full"` o su propio comando. Sin eso la selección de tests se debilita.

## 9. Tamaño

| | 2.5.2 (`6a90aa8`) | 3.0 (`16918ba`) |
|---|---|---|
| Runtime (`plugins/rein/lib` + `bin`) | 43 archivos, 24.101 líneas | 36 archivos, 19.320 líneas |
| Tests | 140 archivos, 35.993 líneas | 118 archivos, 32.707 líneas |
| Skills | 7 | 5 |
| Archivos bajo `plugins/rein` | 75 | 55 |

El endurecimiento de esta fase añadió 630 líneas de runtime respecto a `0763517` (18.690 → 19.320); no hay capas,
frameworks ni subsistemas nuevos.

## 10. Limitaciones reales

Todas están escritas en `docs/reference.md` o en los informes que se citan; ninguna es un bloqueante
renombrado por mi cuenta. F13a entró en la lista por decisión expresa del dueño (sección 1).

- REIN lee la cuenta del runner. Son indistinguibles de una corrida real: paquetes go con `t.Skip`, `TestMain`
  sin `m.Run()`, `-list` o sólo benchmarks; `node --test` donde un patrón, `--test-only` o un
  `process.exit(0)` temprano no deja tests; unittest con todo `expectedFailure` o un `async def` no esperado;
  doc-tests de cargo o `harness = false` que salen 0; cadenas `a && b` donde una suite no corrió nada;
  un script que imprime a propósito el resumen de un runner. Remedio: `gate.testEvidence`.
- jest, vitest, mocha, rspec y phpunit no están instalados en esta máquina: sus reconocedores sólo se
  probaron con salida emulada. pytest se probó con salida real (9.2.0) sólo en los 7 casos de
  `tests/test_check_evidence.py`; las rondas E4 no lo ejecutaron.
- Las rondas E4 corrieron con `PYTHONDONTWRITEBYTECODE=1`: no ejercitaron proyectos Python que escriben
  `__pycache__` sin ignorarlo (sección 4).
- Los archivos ignorados por git, el entorno, las toolchains y los servicios externos no son parte de la
  identidad del árbol. Tampoco lo que git no registra: permisos distintos del bit ejecutable, dueño, fechas,
  atributos extendidos y directorios vacíos; con `core.fileMode=false`, el bit ejecutable de un archivo rastreado. Un repo anidado aporta su estado, pero sus archivos no se clasifican por riesgo.
- Un cambio a lo que ejecuta el comando de test (script de `package.json`, `Makefile`, borrar un test) sólo
  exige review si cae en una clase de riesgo.
- La clasificación de riesgo por nombre no cubre `.env`, `*.pem`, `policy.py` y similares: se declaran en
  `review.riskyPaths`.
- Un enlace hacia contenido sin rastrear dentro de `.rein/` no mueve la identidad: el estado propio de REIN
  se excluye a propósito, igual que lo ignorado por git (auditoría 11, menor, anterior a esta fase).
- Si un enlace interno se redirige mientras corre un gate, el gate no certifica, pero no nombra el archivo
  que cambió (auditoría 11, menor).
- Dentro del resumen de un directorio externo las entradas se separan con bytes nulos, sin longitudes; la
  auditoría 13 lo señala como ambigüedad teórica y no logró construir una colisión (menor).
- Un FIFO sin rastrear no entra en la identidad porque git no lo lista (nunca se abre, nada falla). Si el
  `.git` de un repo anidado es ilegible, sus archivos se leen como archivos sueltos sin rastrear (auditoría 13, menores).
- Un archivo rastreado reemplazado por un FIFO, o con `chmod 000`, responde 126 (nunca verde); en el caso
  del FIFO el mensaje culpa a "un repositorio que git no puede leer", que no es lo que pasó (E4 ronda 13, menor).
- Con `core.fileMode=false`, un `chmod +x` mueve la identidad de un archivo sin rastrear y no la de uno
  rastreado: es conservador, pero desigual (auditoría 12 y E4 ronda 13, menor).
- Con `core.sparseCheckout` activo, un archivo skip-worktree ausente se toma como excluido, no como borrado.
- Menores abiertos: traceback con una configuración anidada patológica (K08); `review check --base` con ref
  inexistente sale 1 (K09); `impl` se acepta como implementador (K11); primer gate de Rust sin `Cargo.lock`
  commiteado sale 1 (N10); `--base`/`--change` sin valor se aceptan (N11); `status` lento con miles de
  archivos ocultos (N5).
- El review de REIN sobre sí mismo no está registrado como episodio: la auditoría independiente existe como
  informes ligados a SHA, no como `rein review record` de los 246 archivos de `plugins/` y `tests/` que cambia 3.0.

## 11. Adopción progresiva y rollback

1. Hecho: el dueño decidió sobre F13a y pidió publicar REIN 3.0 en `main` (2026-12-07).
2. Merge de `rein-3-contract` en Engineering primero: es compatible con 2.5.2 (comprobado en el canario).
3. Un proyecto piloto sin Angular, con REIN 3.0 instalado en paralelo; seguir `docs/migration-3.0.md`.
   Declarar `gate.testEvidence` si su runner no es de los leídos.
4. Los tres proyectos Angular, sólo con `gate.affected: "full"` o comando propio.
5. Resto de proyectos; después, retirar 2.5.2.

Rollback: 2.5.2 queda intacto en `main`; volver es reinstalar ese plugin. Los episodios de review de
esquema 3 los lee Engineering sin REIN; `refs/rein/*` y los logs del gate son locales y se pueden borrar.

## 12. Cómo reproducir

```
git checkout 16918ba && python3 -m unittest discover -s tests            # suite
sh docs/research/2026-12-05-rein-lean/experiments/proxima-canary/run.sh \
   plugins/rein/bin/rein <checkout de proxima-engineering en rein-3-contract>   # contrato
```

Informes y registros crudos: `docs/research/2026-12-05-rein-lean/experiments/`.

## 13. Después de la certificación: un falso verde encontrado al publicar

El candidato `16918ba` entró a `main` como `86397d6` y se etiquetó `rein--v3.0.0`. La corrida de publicación
de esa etiqueta no publicó nada: su job de tests en Linux con Python 3.9 falló en
`test_C6_a_tracked_file_under_dot_rein_is_part_of_the_tree`, y los jobs de build y de PyPI se saltaron. El
mismo commit había pasado el CI dos veces, así que parecía una prueba inestable. No lo era.

**El fallo, que es del runtime.** `rein status` no escribe en el repositorio: le da a git una copia privada de
`.git/index`. La copia se hacía con `shutil.copyfile` y quedaba con la hora de la copia. Git sólo confía en
los metadatos de un archivo cuando el archivo es más viejo que el índice; si se escribió en el mismo segundo,
compara el contenido. Con una copia fechada después, un archivo rastreado editado **con el mismo tamaño** en
el **mismo segundo** en que se escribió el índice real se veía sin cambios, y `rein status` respondía
`evidence stands` (exit 0) para un árbol cuyo contenido había cambiado. `rein gate` lee el índice real y no
estaba afectado. Existe desde que existe `rein status` (`468eff0`); las auditorías 3 a 13 y las rondas E4 no
lo encontraron. Hace falta una edición a velocidad de máquina (un agente o un script que commitea y reescribe
enseguida); una persona no llega a hacerlo en un segundo.

**La corrección.** La copia conserva la hora del índice original, leída del mismo descriptor del que se
copian los bytes (`plugins/rein/lib/status.py`, `read_only_git`). Git decide entonces igual que sobre el
índice real. `tests/test_p0.py::test_C7_...` lo reproduce de forma determinista: en esta Mac falla 3 de 3
veces con el código de `86397d6` y pasa 3 de 3 con la corrección.

**Verificación.**

- Suite completa en el worktree con la corrección: `Ran 2422 tests in 900.147s`, `OK (skipped=9)` (macOS,
  Python 3.13). Linux con Python 3.9 y 3.12: el CI del PR de la corrección.
- Revisión independiente, una ronda acotada a este cambio: **APPROVED**
  (`docs/research/2026-12-05-rein-lean/experiments/AUDIT-3.0-14.md`). Un menor: la prueba nueva se salta, en
  vez de fallar, si una máquina no logra escribir dos archivos y el índice dentro de un segundo en cinco
  intentos. No verificó Linux ni Python 3.9.
- No se repitieron E4, Orca real ni la suite en un checkout separado sobre este commit. El canario con
  Engineering corrió sobre `86397d6`, antes de la corrección: 56 de 56 y 266 pruebas de Engineering con
  `rein-3-contract` en `6503ac37`.

**Etiqueta.** `rein--v3.0.0` apuntaba a `86397d6` y no llegó a publicar nada (PyPI no tiene 3.0.0). Se mueve
al commit de `main` que incluye esta corrección; la versión sigue siendo 3.0.0.
