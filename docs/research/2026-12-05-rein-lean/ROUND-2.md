# REIN Lean — Ronda 2: respuesta del arquitecto

2026-12-05 · escrita con acceso a la estación de trabajo del dueño

> **Nota posterior.** El consenso se cerró con seis precisiones en [CONSENSUS.md](CONSENSUS.md), que
> prevalece sobre este documento donde difieran: secciones E.2 a E.4, F.2, G.1, H.1 y H.2.

La arquitectura de tres piezas es correcta y ya se puede empezar a desarrollar por pasos. Esta
ronda cambia cuatro posiciones de la Ronda 1, mantiene siete objeciones a la contrapropuesta de
ChatGPT y no deja ninguna objeción que bloquee el inicio. No se implementó nada.

## Etiquetas y fuentes

| Etiqueta | Significado |
| --- | --- |
| **HECHO** | Leído en código o configuración. Lleva `EJEC` si lo leí o ejecuté yo, `SUB` si lo leyó un subagente y no lo recomprobé, `DOC` si es documentación |
| **EXPERIMENTAL** | Resultado de los laboratorios, con su tamaño de muestra |
| **INFERENCIA** | Razonamiento sobre hechos |
| **PROPUESTA** | Diseño sin prueba |
| **UNKNOWN** | Sin dato |

Leído en esta ronda, además de lo ya cubierto por la Ronda 1 y su addendum:

- **REIN `6a90aa8`** (EJEC): `plan.py` (campos), `plan_check.py` (clases bloqueantes),
  `gate_cache.py` (clave y estado de árbol), `integration_ready.py` (contrato), `gate_run.py` (niveles).
- **PROXIMA Engineering**, árbol local, 2 commits detrás de su remoto: `integration-queue.py`,
  `integration-candidate.py`, `integration_reviews.py`, `execution_evidence.py`,
  `execution_supervision.py`, `docs/development-execution.md`, `docs/ci-performance.md`,
  `docs/rein-adoption.md` (SUB). Recomprobé a mano la cobertura de la revisión, la regla de bytes
  tras rebase, las exclusiones de reutilización y el orden revisión → certificación (EJEC).
- **MOTIVE**: inventario de `motive` y `motive-connect`, con `rein detect` ejecutado en ambos (SUB).

No verificado: `worktree.baseRef` por ejecución; el cuerpo completo de `ship.py`, `ship_decide.py`
y `guard.py`; nada de MOTIVE se compiló ni se probó.

## A. Veredicto general

**ACCEPT con modificaciones.** Las veinte decisiones que ChatGPT acepta son correctas. La
arquitectura de la sección 5 de su documento es la de la Ronda 1 y no necesita piezas nuevas.

Cambio de posición en cuatro puntos, por evidencia nueva o porque la objeción de ChatGPT es correcta:

| Posición de la Ronda 1 | Posición ahora | Motivo |
| --- | --- | --- |
| Certificar el candidato y después auditarlo | **Auditar y después certificar**, como orden por defecto | La cola de PROXIMA exige la revisión aprobada antes de admitir, y cada ronda de arreglos invalida la certificación de todos modos |
| Una sola identidad de candidato para gates y auditorías | **Dos identidades**: estado de árbol para verificaciones, bytes de los archivos cambiados para revisiones | Es lo que ya hace cumplir la cola de PROXIMA, resuelve rebase y squash sin reglas nuevas y no rompe el formato que la cola lee |
| `rein plan units` calcula las unidades con un algoritmo | **El planificador propone `Unit`; el núcleo valida** | Objeción de ChatGPT correcta: es más simple y no hay evidencia para un algoritmo |
| «Merges deterministas, sin agente integrador» | **Integrador con nombre** cuando hay más de un implementador; sigue sin ser un agente aparte | Objeción de ChatGPT correcta en la responsabilidad; discrepo en cuánto mecanismo necesita |

Mantengo siete objeciones, detalladas en la sección M. La principal: el REIN Plan que describe
ChatGPT, con secciones de ejecución, verificación, integración y entrega, vuelve a poner en manos
del planificador la política que E4 demostró que redacta mal.

## B. Matriz de decisiones

### B.1 Las veinte decisiones aceptadas

Sin objeciones de fondo. Tres precisiones:

- **Decisión 14, evidencia ligada al candidato:** son dos identidades, no una (sección H).
- **Decisión 11, evolucionar `tasks.md`:** `Verify` ya es un alias de `Verification` en el parser
  (`plan.py:73`, EJEC). La Ronda 1 propuso `Verify` como campo distinto; eso rompería planes
  existentes. Se usa un solo campo con dos formas de valor (sección E).
- **Decisión 19, mantener 2.x:** el prototipo no puede añadir una cuarta ruta de instalación. Vive
  en el mismo paquete y no se instala aparte.

### B.2 Decisiones de esta ronda

| # | Decisión de ChatGPT | Clase | Justificación | Base |
| --- | --- | --- | --- | --- |
| 1 | Tres componentes: contrato, núcleo, driver de Orca | ACCEPT | Coincide con la Ronda 1 | – |
| 2 | Cinco verbos provisionales | MODIFY | En 2.x no se renombra nada: `context`, `plan-check`, `gate`, `review` ya existen. Solo se añade `rein status`. AGENTS.md pide preservar contratos del CLI | HECHO, EJEC |
| 3 | Adaptive Project Discovery | ACCEPT | `detect` ya resuelve casi todo; faltan cuatro cosas concretas (sección D) | HECHO, EJEC y SUB |
| 4 | Niveles básico, intermedio y avanzado como ejemplos, no clases | ACCEPT | Un proyecto es la lista de capacidades que tiene, no un nivel | INFERENCIA |
| 5 | Feature Discovery en tres escalones | ACCEPT | Igual que la Ronda 1; sigue sin datos sobre quién debe hacerlo | UNKNOWN |
| 6 | REIN Plan con secciones de ejecución, verificación, integración y entrega | MODIFY | El plan lleva lo que es propio del cambio. La política se referencia, no se redacta | HECHO, E4 |
| 7 | El planificador propone unidades; el núcleo valida | ACCEPT | Cambio de posición | – |
| 8 | Verification admite objetivos, comandos, guardas y manuales | ACCEPT | 66,6 % expresable como objetivo; 219 líneas son objetivo más guarda | HECHO, addendum |
| 9 | Mecanismo de ejecución dentro del plan «cuando sea necesario» | REJECT | Se decide al ejecutar, con el estado de Orca y de la cuota de ese momento | INFERENCIA |
| 10 | Native First, no Native Only; no descartar Orca | ACCEPT | Hay razones observadas para un supervisor externo que la Ronda 1 omitió | EXPERIMENTAL, protocolo del benchmark |
| 11 | Modelos por rol como hipótesis | ACCEPT | Tabla provisional en la sección G | EXPERIMENTAL, n = 1 |
| 12 | Cinco responsabilidades, no cinco agentes | ACCEPT | – | – |
| 13 | Integración explícita: un merge limpio no prueba integración | ACCEPT el principio; MODIFY el mecanismo | El mecanismo mínimo ya existe: gate completo sobre el árbol integrado y auditoría del candidato integrado | INFERENCIA |
| 14 | Seis niveles de verificación | MODIFY | Dos niveles con atestación (`task` y `full`), más un parámetro de base. El resto no necesita representación | HECHO, `gate_run.TIERS` |
| 15 | No imponer la suite completa por tarea cuando falta selector | MODIFY | Diferir es legal solo hacia un certificador declarado; el defecto por omisión no cambia | EXPERIMENTAL, X2 |
| 16 | Cinco estados de verificación distinguibles | ACCEPT | Ya existen casi todos como resultados de slot | HECHO, EJEC |
| 17 | Adaptive Testing como tabla de estrategias | MODIFY | Una sola regla obligatoria; el resto es recomendación en texto | HECHO, E6 |
| 18 | Auditoría por riesgo con disparadores | ACCEPT | Y la política de cuándo es obligatoria la fija el proyecto: la cola de la API la exige siempre | HECHO, SUB |
| 19 | Auditoría incremental sin aprobar lo no revisado | ACCEPT | La cobertura completa de archivos cambiados lo garantiza (sección H) | PROPUESTA |
| 20 | Cinco estados del candidato frente a la cola | ACCEPT | Mapean a lo que `integrationReady status` ya informa | HECHO, EJEC |
| 21 | El commit solo no basta como identidad | ACCEPT | – | HECHO, SUB |
| 22 | Identidad con diez atributos, incluida la política | MODIFY | La política se evalúa al consultar; no forma parte de la identidad | PROPUESTA |
| 23 | Engineering posee la reutilización de evidencia | ACCEPT | Engineering declara que suites, builds y E2E no se reutilizan sin prueba de equivalencia | HECHO, EJEC |
| 24 | No activar `gate.execution.cache` indiscriminadamente | ACCEPT | Corrige el addendum, que lo dejó como decisión abierta | HECHO, EJEC |
| 25 | Mantener `guard`; no automatizar autorizaciones | ACCEPT | No hay sandbox | HECHO, addendum |
| 26 | Reducir interrupciones con políticas y briefs | ACCEPT | 42 % de las preguntas son operativas y repetidas | HECHO, addendum |
| 27 | Inventario con siete verbos, sin métrica de líneas | ACCEPT | Sección I | – |
| 28 | No esperar 30 días para lo ya justificado | ACCEPT | El censo de uso ya existe en 117 archivos de estado; solo lo exclusivo de 2.5.x carece de exposición | HECHO, addendum |
| 29 | Cuatro experimentos mínimos | ACCEPT | Con criterios fijados antes (sección K) | – |
| 30 | Versiones e instalaciones como asunto operativo | MODIFY | Operativo, pero estampar la versión en cada registro es código y es previo a cualquier experimento | INFERENCIA |

## C. Arquitectura definitiva propuesta

| Componente | Responsabilidad | Depende de | No depende de |
| --- | --- | --- | --- |
| **Contrato** (ENTRY y skills) | Cuándo contrastar, cuándo planificar, cómo elegir mecanismo, cómo auditar | Nada. Es texto | Código |
| **Núcleo** | Resolver capacidades y comandos; validar el plan; ejecutar verificaciones declaradas y atestarlas; registrar y comprobar revisiones; informar el estado del candidato | git, biblioteca estándar de Python, los comandos del proyecto | Orca, Claude Code, proveedor de modelos, red |
| **Driver de Orca** (Quick y Ship) | Programar el grafo sobre Orca, estado durable de la corrida, supervisión, preguntas al dueño, freno de cuota | El núcleo, como biblioteca; el CLI de Orca | Política propia de verificación o auditoría |

**Regla de dependencia.** El driver importa al núcleo; el núcleo nunca importa al driver. Hoy hay
tres puntos que la violan (EJEC): `verify.py:671` importa de `ship`; `routing` importa `quota`;
`bin/rein` carga todos los módulos del driver al arrancar.

**Superficie pública.** Los comandos actuales se conservan con su nombre. El único comando nuevo es
`rein status`, de solo lectura, con salida 0 (cumple), 1 (no cumple) o 126 (no se pudo determinar).

**Qué se decide dónde.** Sin cambios respecto a la sección 6 de la Ronda 1, con una adición: el
integrador es quien ejecuta el plan, salvo que el dueño nombre a otro.

**Frontera de cumplimiento.** REIN atesta; no hace cumplir. El cumplimiento ocurre donde el
proyecto llama a `rein status` o reimplementa la comprobación: pre-push, CI o cola. PROXIMA ya lo
hace: su cola vuelve a comprobar por su cuenta la cobertura y los bytes de la revisión
(`integration-candidate.py:127-157`, EJEC).

## D. Contrato universal del proyecto

### D.1 Qué resuelve hoy `detect.py` (HECHO, EJEC)

- Precedencia: `flow.config.json` → task runner → detección por manifests.
- Stacks: Python, Node y TypeScript, Rust, Go. Runners: `just`, `make`, `mise`, Taskfile.
- Gestor de paquetes y prefijo de ejecución (`pnpm`, `yarn`, `bun`, `npm`).
- Monorepos: exige `subproject` cuando hay varios candidatos.
- Procedencia por comando (`commandSources`) y lista de ausentes (`missingCommands`).
- Stack desconocido devuelve vacío, no un error.

### D.2 Qué falta, medido sobre MOTIVE (HECHO, SUB)

`rein detect` en `motive` y `motive-connect` devolvió `cargo test`, `cargo clippy -- -D warnings`,
`cargo check` y `cargo build`, todos con origen `autodetect` y sin ausentes. Cuatro fallos:

1. **Cobertura parcial sin aviso.** `motive` tiene 9 crates anidados sin `[workspace]`; `cargo
   test` en la raíz no los ejecuta. Tampoco detecta sus 71 scripts `test_*.py`.
2. **Presencia de CI, hooks y archivos de agente.** `detect` no mira `.github/workflows`,
   lefthook, husky ni `AGENTS.md` (EJEC). En MOTIVE no existe ninguno de los tres primeros, y REIN
   no puede decirlo.
3. **Capacidades de la máquina presentadas como del repo.** `capabilities` listó `graphify`,
   `openspec` y similares en un repo que no los usa.
4. **Rama de integración.** MOTIVE usa `main`. Los valores por defecto `develop` y
   `origin/develop` de REIN son incorrectos ahí.

### D.3 Cambio mínimo

Extender la salida de `rein detect`, que es lo que `rein context` presenta. Sin módulo nuevo.

| Campo nuevo | Contenido | Cómo se obtiene |
| --- | --- | --- |
| `boundary` | `ci`, `hooks`, `queue`: presentes o ausentes, con el archivo | Presencia de archivos y de `gate.integrationReady` |
| `integrationBranch` | Rama de integración | `gate.integrationBranch`; si falta, la rama por defecto del remoto; si no hay remoto, la rama actual |
| `unknown` | Lista de lo que no se pudo determinar, cada entrada con su consecuencia | Reglas fijas, una por capacidad |
| `verified` por comando | Fecha del último pase registrado, o `never` | Historial de duraciones que `gate_cache` ya guarda |
| `capabilities` | Separado en `machine` y `repo` | Ya se distinguen en el código (`DIRECTORY_SCOPED_CAPABILITIES`) |

Ejemplos de consecuencia, que es lo que cambia el comportamiento:

- «sin CI ni cola: la certificación es local y nadie la hace cumplir».
- «sin estrategia de afectados: el gate de tarea corre la suite completa, 230 s de mediana».
- «`cargo test` detectado en la raíz; hay 9 `Cargo.toml` anidados fuera de un workspace: no se ejecutan».

### D.4 Configuración mínima y capacidades opcionales

Un repo funciona sin `flow.config.json`. Cada clave es opcional y su ausencia degrada de forma declarada.

| Clave | Para qué | Si falta |
| --- | --- | --- |
| `commands.*` | Corregir o completar la detección | Se usa lo detectado; lo ausente queda como desconocido |
| `gate.integrationBranch` | Rama de integración | Rama por defecto del remoto |
| `gate.affected` | Selector de tests afectados del proyecto | Suite completa en el nivel tarea, con aviso |
| `gate.taskTest` (nueva) | `affected`, `full` o `deferred` | `affected` si hay selector; si no, `full` |
| `gate.alwaysRun` (nueva) | Tests invariantes que corren en todo gate | Ninguno |
| `gate.areas` (nueva) | Mapa de rutas a tests de integración del área | El gate de tarea no corre integración |
| `gate.heavy` (nueva) | Comandos que son de nivel candidato, por ejemplo `mise run verify`. Coincide el comando entero, no un prefijo | Solo coincide `commands.test`, `commands.build` y `gate.fullVerify` |
| `gate.execution` | Motor de ejecución del proyecto | Los comandos corren directos |
| `gate.integrationReady` | Entrega a la cola o al pipeline | El nivel completo corre en local |
| `review.required` (nueva) | `risk`, `always` o `never` | `risk` |
| `ship.riskyPaths` | Rutas de riesgo | Lista corta por defecto |
| `ship.*` | Solo las lee el driver | El núcleo no las necesita |

`gate.heavy` sustituye al detector actual: tres comandos (`mise run verify`, `mise run test` sin
argumentos y `pnpm validate`) cubren 414 de las líneas pesadas del corpus (HECHO, addendum).
Lo declara el proyecto; no hay heurística.

### D.5 Degradación segura

- Sin comando de test: `rein status` sale con 126. Nunca aprueba por ausencia.
- Sin CI ni cola: el nivel completo corre en local y `rein status` informa «atestado localmente».
- Sin Orca: todo lo nativo funciona; `rein context` dice que Quick y Ship no están disponibles.
- Sin `flow.config.json`: detección, con cada desconocido listado.
- `rein context` no ejecuta comandos del proyecto. Solo lee archivos y el historial propio.

## E. REIN Plan

### E.1 Cuándo no hace falta

No se crea `tasks.md` cuando una sola sesión hace todo el cambio, en una sola unidad, y el dueño no
pidió aprobar el plan. Si ese cambio se audita, la intención escrita es el texto de la petición,
que va en el brief del auditor.

Se crea cuando lo leerá más de un ejecutor o más de una sesión, cuando hay más de una unidad, o
cuando el dueño quiere aprobar antes de ejecutar.

### E.2 Formato

Es el `tasks.md` actual. Se añaden dos campos y dos formas de valor. No hay DSL.

| Elemento | Estado | Significado |
| --- | --- | --- |
| `# Change`, `## Why`, `## Scope` (`In`, `Out`), `## Decisions` (`D1`…) | Existe | Contexto. Los hallazgos y restricciones van en `Decisions`, con cita cuando la tengan |
| Otras secciones `##` | Existe | Texto libre; el parser las ignora |
| `Type`, `Repo`, `Depends on`, `Paths`, `Acceptance` | Existe | – |
| `Gate: full` | Existe | La tarea corre el nivel completo. Es la forma de marcar una dependencia crítica |
| `Human review` | Existe | Verificación manual legítima: genera un gate del dueño |
| `Gate config` | Existe | La tarea puede cambiar la configuración del gate |
| `Verification:` con un comando entre comillas invertidas | Existe | Corre ese comando en el nivel tarea |
| `Verification:` con una ruta sin comillas invertidas | **Nuevo** | Objetivo de test; el núcleo compone el comando con `commands.testOne` |
| Varias líneas `Verification:` en una tarea | **Nuevo** | Corren todas, en orden. Hoy la segunda sobrescribe a la primera |
| `Verification [full]:` | **Nuevo** | No corre en la tarea; se da por cumplida cuando pasa el nivel completo sobre el candidato |
| `Unit: U1` | **Nuevo** | Unidad de ejecución que propone el planificador |
| `Risk: money, persistence` | **Nuevo** | Vocabulario cerrado: `money`, `persistence`, `permissions`, `concurrency`, `contract`, `irreversible` |

Sin `Unit`, todas las tareas de un repo forman una unidad secuencial. Es el defecto seguro.

**Lo que el plan no lleva.** Mecanismo de ejecución, modelo, estrategia de paralelismo, responsable
de integración, estrategia de auditoría, condiciones de entrega y comandos de certificación. Salen
de la configuración del proyecto, de `Risk` y de la decisión de quien ejecuta.

### E.3 Ejemplo completo

```markdown
# Change: cash-unification

## Why
Hay dos modelos de caja y el cierre cuadra distinto según cuál lea el reporte.

## Scope
- In: modelo de caja, migración, endpoint de cierre, pantalla de cierre
- Out: facturación, reportes históricos

## Decisions
- D1 Un solo modelo `CashSession`; la tabla `cash_legacy` queda de solo lectura (src/cash/models.py:CashSession)
- D2 El endpoint de cierre conserva su ruta; cambia el cuerpo de respuesta
- D3 Autorizado por el dueño: los turnos abiertos migran sin cerrarse

---
- [ ] T001 Unificar el modelo de caja
  - Repo: shop-api
  - Unit: U1
  - Depends on: none
  - Paths: src/cash/**, migrations/**
  - Risk: persistence, money
  - Verification: tests/cash/test_model.py
  - Verification: `mise run db:migrate:check`
  - Acceptance:
    - la migración tiene downgrade y pasa con turnos abiertos
    - ningún módulo importa `CashLegacy` fuera de migrations/

- [ ] T002 Cierre de caja sobre el modelo nuevo
  - Repo: shop-api
  - Unit: U1
  - Depends on: T001
  - Paths: src/cash/**
  - Risk: money
  - Verification: tests/cash/test_close.py
  - Acceptance:
    - el cierre con devoluciones posteriores cuadra al céntimo

- [ ] T003 Publicar el contrato del endpoint de cierre
  - Repo: shop-api
  - Unit: U1
  - Depends on: T002
  - Paths: openapi/**
  - Risk: contract
  - Gate: full
  - Verification: tests/contract/test_cash_close.py
  - Verification: `rg -q "CashCloseResponseV2" openapi/shop.yaml`
  - Acceptance:
    - el esquema publicado coincide con la respuesta real

- [ ] T004 Pantalla de cierre
  - Repo: shop-admin
  - Unit: U2
  - Depends on: T003
  - Paths: src/app/cash/**
  - Verification: src/app/cash/close.component.spec.ts
  - Verification [full]: `pnpm validate`
  - Acceptance:
    - muestra el descuadre con el formato de moneda del negocio

- [ ] T005 Texto del comprobante de cierre
  - Repo: shop-admin
  - Unit: U2
  - Depends on: T004
  - Human review: el dueño aprueba el texto legal antes de cerrar la tarea
  - Acceptance:
    - el texto aprobado aparece en el comprobante impreso
```

Dos unidades para cinco tareas. `U2` depende de `U1` porque `T004` depende de `T003`. `T003` lleva
`Gate: full`: `U2` no se desbloquea con un gate dirigido.

### E.4 Validaciones

| Quién | Comprueba | Estado |
| --- | --- | --- |
| Código | Dependencia circular o inexistente | Existe |
| Código | Una Verification que no puede confirmar su criterio (módulo reutilizado de otra tarea) | Existe |
| Código | El objetivo o el archivo que nombra la Verification no existe en su `Repo` | Existe (`unbacked_findings`) |
| Código | `Repo` desconocido | Existe |
| Código | Una unidad con tareas de repos distintos | Nuevo |
| Código | El grafo de unidades, derivado de `Depends on`, tiene un ciclo | Nuevo |
| Código | Dos unidades sin dependencia entre sí con `Paths` solapados | Nuevo; la comparación de `Paths` ya existe para carriles |
| Código | `Risk` fuera del vocabulario | Nuevo |
| Código | Un comando que coincide con `gate.heavy` sin marca `[full]` | Nuevo; sustituye a `verification_scope` |
| Código | Una Verification que no es comando ni ruta existente | Nuevo; hoy esa línea simplemente no corre |
| Modelo | Un criterio que ningún comando puede comprobar | Existe, en la skill |
| Modelo | Un criterio que contradice una decisión | Existe, en la skill |
| Modelo | Si la agrupación en unidades comparte contexto con sentido | Nuevo, en la skill |

### E.5 OpenSpec y reutilización

`plan.source: openspec` sigue funcionando: usa el mismo `tasks.md`. `plan.py` gana dos campos en
`FIELDS` y la lista de Verification; `plan_check.py` gana seis comprobaciones estructurales. Los
planes existentes conservan su significado, con una excepción que hay que anunciar: una
Verification escrita como ruta sin comillas invertidas hoy no corre y pasará a correr.

## F. Flujos

Abreviaturas: FD, Feature Discovery. «Gate tarea» es `rein gate --tier task --base <ref>`; «gate
completo» es `rein gate --tier full`.

### F.1 Corrección pequeña en MOTIVE, sin CI

| Aspecto | Qué ocurre |
| --- | --- |
| Descubre | Rust, `cargo`; comandos por detección; sin CI, sin hooks, sin cola; rama `main`. En `motive`, aviso de crates anidados sin cubrir |
| FD | La propia sesión contrasta las afirmaciones del prompt que condicionan el arreglo |
| Plan | No hay archivo. La sesión planifica en su cabeza |
| Mecanismo y unidades | Sesión directa. Una unidad implícita |
| Responsabilidades | La sesión orquesta, implementa e integra |
| Verificación | Test dirigido mientras edita; gate tarea al terminar; gate completo una vez, en local |
| Auditoría | Solo si el cambio toca una clase de riesgo: subagente nuevo, sin escritura |
| Certifica | `rein gate --tier full` en local |
| Fallos | Rojo en el gate: arregla y repite. Sin comando utilizable: `rein status` 126 y se informa al dueño |
| Evidencia | Atestación del gate sobre el estado de árbol; episodio de revisión si hubo auditoría. Garantía: «atestado localmente» |
| Se evita | Plan, worktree, Orca, skill de plan, configuración previa |

### F.2 Feature mediano en un proyecto convencional, con CI

| Aspecto | Qué ocurre |
| --- | --- |
| Descubre | Comandos del runner; CI presente; sin cola; sin selector de afectados, con su consecuencia |
| FD | El implementador contrasta. Discover acotado solo sobre lo que quede abierto |
| Plan | `tasks.md` de 3 a 5 tareas, una unidad. Lo escribe la sesión principal |
| Mecanismo y unidades | Subagente implementador único, continuado. Una unidad |
| Responsabilidades | Sesión principal: orquesta e integra. Subagente: implementa |
| Verificación | Por tarea, su Verification y los slots baratos. Al cerrar la unidad, gate tarea sobre `base..HEAD` |
| Auditoría | Si `Risk` o las rutas lo piden, sobre el candidato completo, antes de certificar |
| Certifica | Gate completo en local sobre el árbol aprobado. El CI del proyecto lo repite al recibir el push, por su cuenta |
| Fallos | Hallazgo bloqueante: el mismo implementador arregla; auditoría incremental; máximo dos rondas |
| Evidencia | Atestaciones por nivel, episodio de revisión con cobertura completa |
| Se evita | Un agente por tarea, la suite completa por tarea si el proyecto declara `gate.taskTest: deferred` |

### F.3 Diez tareas dependientes e independientes en un repo de PROXIMA

| Aspecto | Qué ocurre |
| --- | --- |
| Descubre | `gate.execution` (motor de Engineering), `gate.integrationReady` (cola), selector `test:impact`, revisión obligatoria para la cola |
| FD | El implementador de cada unidad contrasta lo suyo. Crítica independiente previa si el plan toca dinero, migraciones o contrato |
| Plan | `tasks.md` obligatorio, con `Unit` y `Risk`. Lo redacta la sesión principal; `rein plan-check` lo valida |
| Mecanismo y unidades | El dueño elige: subagentes nativos si está presente; Ship si quiere dejarlo corriendo. Tres o cuatro unidades |
| Responsabilidades | Orquestador e integrador: la sesión principal, o el driver más la sesión que lo lanzó. Un implementador por unidad |
| Verificación | Por tarea, su Verification. Por unidad, gate tarea con afectados, `alwaysRun` e integración del área. `Gate: full` en la tarea que produce un contrato |
| Integra | Merges en orden de dependencia. Después, gate tarea sobre el árbol integrado, con base en la rama de integración |
| Auditoría | Una, del candidato integrado, antes de entregar. La cola la exige para todo cambio |
| Certifica | La cola: compone el candidato sobre `origin/develop`, corre el CI en ese SHA exacto y publica |
| Fallos | La cola informa `failed` con su clase (`code`, `composition`, `review`, `infrastructure`). `code` vuelve al implementador; `infrastructure` lo reintenta la cola |
| Evidencia | Atestaciones locales, episodio de revisión, y el estado de la cola leído con `integrationReady status` |
| Se evita | Diez agentes, diez suites completas, una certificación local que la cola va a repetir |

### F.4 Feature en varios repositorios

| Aspecto | Qué ocurre |
| --- | --- |
| Descubre | Un contexto por repo. `plan.repos` resuelve cada `Repo` |
| FD | Crítica independiente previa: es un disparador (contrato compartido entre repos) |
| Plan | `tasks.md` en el repo del plan. Ninguna unidad cruza repos |
| Mecanismo y unidades | Al menos una unidad por repo. El repo que produce el contrato va primero |
| Responsabilidades | Un integrador para todo el plan. Un implementador por unidad |
| Verificación | La tarea que publica el contrato lleva `Gate: full` y un test de contrato. Las consumidoras no arrancan antes |
| Integra | Cada repo integra y certifica por separado. El integrador comprueba que el contrato publicado es el que consumen los demás |
| Auditoría | Una por repo con riesgo; el brief del auditor de la consumidora incluye el contrato de la productora |
| Certifica | Cada repo con su mecanismo: cola, CI o local |
| Fallos | Si la productora falla en certificación después de que una consumidora arrancó, la consumidora se detiene |
| Evidencia | Una por repo. `rein status` por repo; no hay estado agregado entre repos fuera del driver |
| Se evita | Un candidato compuesto entre repos, que ningún proyecto certifica hoy |

### F.5 Ejecución desatendida con Orca Ship

| Aspecto | Qué ocurre |
| --- | --- |
| Descubre | Lo anterior, más: Orca responde, anuncia el contrato del driver, los repos están registrados, hay observación de cuota |
| FD | Antes de lanzar. Ship no descubre; ejecuta un plan ya validado |
| Plan | Obligatorio y aprobado por el dueño |
| Mecanismo y unidades | El dueño eligió Ship. Un worker nuevo por tarea, como hoy; las unidades agrupan el orden y el gate |
| Responsabilidades | El driver programa y supervisa. Los workers implementan. Un auditor aparte |
| Verificación | La del núcleo: gate tarea por tarea, con `--defer-full-test` cuando hay certificador |
| Integra | El driver, por merge; el gate del repo corre sobre el árbol integrado |
| Auditoría | Antes de la entrega. Modelo según `ship.models` |
| Certifica | La cola si existe; si no, gate completo |
| Fallos | Reintentos acotados; después, gate del dueño. Las preguntas operativas se contrastan antes con el brief permanente |
| Evidencia | Estado durable en `.rein/ship/`, con versión de REIN en cada registro |
| Se evita | Supervisión manual; perder la corrida si la sesión se cierra |

### F.6 Candidato que falla en la certificación

1. El certificador informa el fallo sobre un árbol concreto: gate completo local, o `failed` de la cola.
2. Se confirma el rojo: el test que falla se repite solo. Si pasa solo o falla igual en la base, es
   entorno o test inestable; se informa y no se toca el código.
3. Si es del cambio: el implementador arregla y añade el test que lo reproduce.
4. El arreglo cambia archivos, así que la revisión queda obsoleta para esos archivos. Auditoría
   incremental del arreglo.
5. Se certifica otra vez. La atestación anterior no corresponde al árbol nuevo.
6. Evidencia: el fallo, el arreglo y la segunda certificación quedan como registros separados. Nada
   se sobrescribe.

### F.7 Candidato con correcciones tras la auditoría

1. El auditor registra `CHANGES_REQUESTED` con hallazgos estructurados: esperado, observado, evidencia.
2. Una ambigüedad de especificación va al dueño como pregunta. No consume ronda.
3. El implementador original corrige y entrega, por cada hallazgo bloqueante reproducible, un test
   que falla antes y pasa después.
4. El auditor revisa solo el arreglo y ejecuta el test nuevo en el commit anterior para ver el rojo.
5. El episodio nuevo cubre todos los archivos cambiados del candidato: los que no cambiaron
   conservan su huella anterior, los del arreglo llevan la nueva.
6. Dos rondas como máximo. A la tercera decide el dueño.
7. La certificación corre después de la aprobación, una vez.

### F.8 Proyecto nuevo, sin configuración de REIN

| Aspecto | Qué ocurre |
| --- | --- |
| Descubre | Lo que haya: manifest, runner, o nada. Sin test: lo dice y `rein status` saldrá 126 |
| FD y plan | Según el tamaño, como en F.1 o F.2 |
| Mecanismo | Sesión directa |
| Verificación | Los comandos detectados. Si el proyecto aún no tiene tests, el contrato pide escribir el del cambio; no finge una certificación |
| Certifica | Local, si hay con qué |
| Evidencia | Atestaciones locales. Garantía mínima, declarada como tal |
| Qué no hace REIN | No crea CI, no escribe `flow.config.json` por su cuenta, no instala hooks. Puede proponer la configuración mínima y el dueño decide |

## G. Testing, auditoría y certificación

### G.1 Niveles

| Nivel de ChatGPT | Representación | Motivo |
| --- | --- | --- |
| Iteración | Ninguna | Es del agente; no produce evidencia |
| Tarea | Las Verification de la tarea más los slots baratos | Ya existe |
| Unidad | `rein gate --tier task --base <inicio de la unidad>` | Mismo comando, otra base. No es un nivel nuevo |
| Dependencia crítica | `Gate: full` en la tarea productora | Ya existe |
| Candidato | `rein gate --tier full`, o la cola | Ya existe |
| Release | Fuera de REIN | – |

Los nombres coinciden con los de Engineering: iteración, gate de tarea, gate de integración y gate
de release (`docs/development-execution.md:19-24`, SUB). No se renombra nada.

### G.2 Reglas de verificación

1. **Los afectados nunca certifican.** Solo el nivel completo.
2. **Suite completa en la tarea si no hay selector ni declaración.** Es el defecto. El proyecto
   puede declarar `gate.taskTest: deferred`; entonces el test pesado queda pendiente y visible
   hasta que el certificador lo corra. Diferir todo dejó 32 escapes residuales en la repetición de
   91 corridas (EXPERIMENTAL, X2).
3. **Diferir exige un certificador con nombre.** Gate completo local o `integrationReady`. Sin uno,
   no se difiere.
4. **Estados distinguibles:** `passed`, `failed`, `deferred` (con a quién), `unavailable` (126) y
   `not_required`. «Certificado» solo existe cuando todo lo exigido pasó sobre el árbol actual.
5. **Un rojo se confirma** antes de culpar al cambio.
6. **`alwaysRun` e integración por área** corren en el gate de unidad.
7. **Cualquier cambio de contenido** invalida las atestaciones de verificación.

### G.3 Orden por defecto

Gate de unidad → auditoría, si corresponde → certificación → entrega.

Es el orden de PROXIMA (`docs/ci-performance.md:56-58`, EJEC) y sirve como defecto universal por
una razón que no depende de PROXIMA: una ronda de arreglos invalida la certificación, así que
certificar antes de auditar corre la suite una vez más por ronda. El costo es auditar a veces un
candidato que la suite completa habría rechazado; lo acotan las reglas 6 y 2. Es un defecto
reversible, no una imposición: un proyecto cuyo CI certifica en cada push ya tiene su propio orden.

### G.4 Estrategia de tests

Una regla obligatoria y una tabla de recomendaciones.

**Obligatorio:** un arreglo de bug reproducible, o de un hallazgo bloqueante de auditoría, trae un
test que falla sin el arreglo y pasa con él. Lo comprueba el auditor en la auditoría incremental,
ejecutando el test nuevo en el commit anterior. No hay módulo nuevo; si la regla demuestra valor,
el núcleo puede automatizar la comprobación. Base: de 47 corridas con ronda de arreglos, 13
volvieron a bloquearse, y cada segundo bloqueo venía del arreglo anterior (HECHO, E6).

**Recomendado, en el texto de la skill de plan:** la tabla de ChatGPT tal cual (TDD para lógica
definida, caracterización para refactorizaciones, contrato entre servicios, evidencia visual en
UI). Se expresa en `Acceptance` y `Verification`; no es una fase.

**Configurable por proyecto:** qué clases de `Risk` exigen integración en el gate de tarea
(`gate.areas`) y qué invariantes corren siempre (`gate.alwaysRun`).

**Contra tests cosméticos y tests manipulados.** El brief del auditor incluye dos listas calculadas
del diff: tests existentes modificados o borrados, y archivos fuera de `Paths`. Son avisos para el
auditor, no bloqueos.

### G.5 Auditoría

| Aspecto | Decisión |
| --- | --- |
| Cuándo | `review.required`: `risk` por defecto; `always` donde la frontera del proyecto lo exige, como la cola de la API |
| Disparadores de riesgo | `Risk` del plan, rutas de riesgo, y más de un implementador sobre un contrato declarado |
| Independencia | Contexto nuevo, sin escritura (agente con herramientas de lectura), actor distinto del implementador. Modelo distinto es preferencia, con aviso si coincide |
| Qué recibe | Intención (plan o petición), diff completo, listas calculadas de G.4 |
| Hallazgos | `BLOCKING` exige esperado, observado y evidencia; ya se rechaza el incompleto. Ambigüedad de especificación: pregunta al dueño |
| Incremental | Solo el arreglo; el episodio cubre el candidato entero (sección H) |
| Rondas | Dos |
| Desenlace | Cada hallazgo registra cómo terminó: corregido, disputado o riesgo aceptado. Hoy la tasa de falsos positivos no se puede medir |

### G.6 Modelos, provisionales

| Rol | Valor provisional | Base |
| --- | --- | --- |
| Orquestación | El de la sesión del dueño | Sonnet como orquestador: una corrida por tarea, sin arbitrar |
| Feature Discovery | El implementador | A completó con un orquestador delgado (n = 1) |
| Planificación | El de la sesión | Sin datos |
| Implementación | Sonnet | Completó la cadena en A, D y E (n = 1 cada uno); 399 workers históricos |
| Integración | La sesión que orquesta | Sin datos |
| Auditoría local | Sonnet, en contexto nuevo | 3 de 3 semillas de una línea, que miden atención y no razonamiento |
| Auditoría con riesgo entre módulos | Opus | Bloqueó 2 de 5 frente a 0 de 3, un candidato, post hoc |
| Problema complejo | Sin regla | El escalado nunca se configuró |

Nada de esto se extrapola a modelos que los laboratorios no evaluaron. El núcleo no conoce nombres
de modelo; son configuración del driver y texto del contrato.

## H. Contrato de evidencia

### H.1 Dos identidades

| | Verificación | Revisión |
| --- | --- | --- |
| Afirma | «Este comando pasó sobre este contenido» | «Un actor independiente revisó estos cambios» |
| Identidad | Estado de árbol (`HEAD`, estado, diff, no rastreados) + comando exacto + entorno del gate | Huella de cada archivo cambiado desde la base + la base y el `HEAD` revisados |
| Se invalida | Con cualquier cambio de contenido, comando o entorno | Cuando cambia un archivo revisado, o aparece un archivo cambiado que el episodio no cubre |
| Estado hoy | Existe (`gate_cache.tree_state`, EJEC) | Existe a medias: la lista de archivos la declara el revisor |

**El único arreglo necesario** es que el núcleo calcule la lista de archivos de la revisión desde
git (`diff --name-only` desde la base) en lugar de aceptar la que declara el revisor, y que
`review check` exija cobertura completa. Es la comprobación que la cola de PROXIMA ya hace por su
cuenta (`integration-candidate.py:150-156`, EJEC), y la que el addendum demostró que falta en REIN.

El cambio es aditivo. El episodio conserva `schema`, `reviewed_files`, `reviewed_state_hash` y
`reviewer_actor`, que la cola lee; gana `base` y `head`.

### H.2 Casos que había que resolver

| Caso | Resultado | Por qué |
| --- | --- | --- |
| Arreglo tras auditoría | Revisión obsoleta para los archivos tocados; verificación obsoleta entera | Cambian bytes y árbol |
| Rebase sin conflictos | La revisión se conserva si los archivos del cambio tienen los mismos bytes; la verificación no | Es la regla de Engineering (`integration_reviews.py:26-28`, EJEC). Lo que el rebase trae lo cubre la certificación |
| Squash del propio cambio | Revisión conservada: mismos bytes. Verificación: se repite, porque `HEAD` forma parte del estado de árbol | – |
| Cambio de base | Igual que rebase |
| Cambio apilado | La base registrada es el `HEAD` del padre, por SHA. Los archivos cambiados son los propios | Sin base registrada, X5 mostró 89 archivos frente a 34 según el padre se integre por merge o por squash |
| Padre integrado por squash | El hijo se rebasa; se aplica la regla de rebase | – |
| Base registrada inexistente | 126: no se puede determinar | Nunca se asume |
| Candidato compuesto por la cola | REIN no lo atesta. La cola lo certifica en su SHA y REIN lee el estado | Es del proyecto |
| Archivos borrados | El episodio debe poder cubrir un borrado. Hoy no puede, y la cola rechaza esos cambios y pide un push manual (EJEC) | Defecto del contrato actual; exige un cambio coordinado con Engineering |

### H.3 Procedencia y nivel de garantía

Una atestación es un registro, no una prueba. `rein status` informa de dónde viene cada una:

| Procedencia | Qué prueba | Quién la produce |
| --- | --- | --- |
| `local` | Que `rein gate` ejecutó el comando en esta máquina. El agente controla el proceso | `rein gate` |
| `engine` | Que el motor del proyecto lo ejecutó y lo informó | El informe de `gate.execution` |
| `pipeline` | Que la frontera del proyecto certificó ese SHA | `integrationReady status`, o el CI |

Sin `pipeline`, el nivel de garantía es «atestado localmente», y así se muestra.

**La política no forma parte de la identidad.** Las atestaciones son hechos; `rein status` aplica
la política vigente a esos hechos en el momento de consultar. Si el proyecto endurece la política,
el mismo candidato deja de cumplir sin tocar ningún registro. Cada atestación guarda un resumen de
la configuración con la que se produjo, para auditoría, no para decidir vigencia.

### H.4 Estados frente a la frontera del proyecto

| Estado | Condición | Fuente |
| --- | --- | --- |
| Implementado | Gates de unidad pasados sobre el árbol actual | Atestaciones locales |
| Aprobado | Revisión vigente con cobertura completa | Episodio |
| Entregado | La frontera aceptó el candidato | `integrationReady enqueue` |
| Certificado | La frontera certificó su candidato | `status`: `verifying` → `integrated` |
| Publicado | La rama de integración contiene el SHA | `integration_ready.contains` |

Sin frontera, «entregado» y «certificado» colapsan en el gate completo local, con procedencia `local`.

### H.5 Reutilización

- **Con un Engineering System, la reutilización es suya.** Engineering reutiliza solo recetas
  declaradas (`deterministic-v1`, `deterministic-v2`) y excluye suites, builds, codegen y E2E: «Un
  commit o un lockfile por sí solo no acredita esas condiciones»
  (`docs/development-execution.md:182-185`, EJEC). Ningún slot de test declara receta (SUB).
- **La caché global de REIN queda apagada en repos con `gate.execution`.** Es el defecto de 2.5.2 y
  es correcto. No se activa `gate.execution.cache`.
- **Corrección al addendum.** Los 2.158 minutos «ahorrados» incluían reutilizar pases de suites
  sobre una clave de árbol, comando y entorno, que según la política de Engineering no acredita
  dependencias instaladas, entradas ignoradas ni servicios externos. La caída de aciertos no es una
  pérdida por recuperar.
- **El ahorro legítimo era otro.** El 72 % de aciertos del nivel completo viene de que el auditor
  repetía el gate que el driver acababa de pasar sobre el mismo árbol. Con atestaciones, el auditor
  lee el resultado en lugar de repetirlo. Eso no es una caché: es no ejecutar dos veces.
- **Sin Engineering System**, la caché de árbol de REIN se conserva como está, con sus límites
  documentados en `gate_cache.py`.
- **REIN muestra `reused`** cuando el motor lo informa, y no guarda encima.

## I. Inventario de refactorización

| Módulos | Acción | Justificación |
| --- | --- | --- |
| `plan`, `plan_check` | **Conservar** y ampliar: `Unit`, `Risk`, varias Verification | Aceptado por el árbitro; pasó a la primera en las dos tareas del benchmark |
| `gate`, `gate_run`, `gate_env`, `gate_log` | **Conservar** | Semántica 0 / 1 / 126 validada: los 38 rojos de infraestructura fueron 126 |
| `gate_execution`, `integration_ready`, `delivery` | **Conservar** | Son la frontera con el proyecto |
| `gate_cache` | **Conservar** sin cambio de política | Sección H.5 |
| `detect`, `doctor`, contexto | **Simplificar** y ampliar la salida | Sección D.3. Quitar las sondas de `graphify`, `serena`, `codegraph` |
| `verify.task_verification_command` y `verification_refusal` | **Extraer** de `ship` al núcleo | Único import del núcleo hacia el driver; 14 líneas |
| `bin/rein` | **Simplificar**: cargar los módulos del driver solo al usarlos | Frontera |
| Vigencia de revisión: `gate.check_review`, `quick_driver._approval_stands`, cierre nativo | **Fusionar** en una comprobación con cobertura completa | Tres parches para un invariante ausente |
| `ship_done` (cierre) y cierre nativo con manifiesto | **Fusionar** la decisión en `rein status`; el borrado de worktrees se queda en el driver | Dos cierres hoy |
| `verification_scope` | **Sustituir** por `gate.heavy` y la marca `[full]` | Exhaustividad 0,01 (EXPERIMENTAL, X4) |
| `affected`, `angular_impact`, `failure_triage` | **Congelar** las heurísticas; conservar estrategias declaradas | 82 % y 95 % de correcciones sobre correcciones |
| `ship`, `ship_decide`, `ship_state`, `ship_answer`, `ship_watch`, `quick*`, `orca_client`, `quota`, `worker_leases`, `startup_dialog`, `run_events` | **Congelar** como driver: solo correcciones y las cuatro mejoras de la sección J, paso 6 | Sin comparación con lo nativo |
| `guard` | **Conservar** bloqueante | No hay sandbox |
| `lanes`, `launch_profile`, escalado de modelo, sonda de confianza | **Congelar**; el dueño decide con el censo que ya existe | Uso observado: 2 corridas, sin dato, 0 de 118 |
| `routing`, `impact`, `roles`, `rein route` | **Congelar**; cortar el import de `quota` desde `routing` | Uso no medido |
| `token_report`, `usage_report`, `ledger`, `baseline`, `benchmark`, `serve` | **Conservar** en 2.x | El árbitro rechazó moverlos |
| Clave `retrieval.codegraph` | **Eliminar** | Sin lector; aceptado por el árbitro |
| Valores por defecto `develop` y `origin/develop` | **Sustituir** por la rama por defecto del remoto; PROXIMA lo declara en su configuración | MOTIVE usa `main` |
| Prefijo `PROXIMA_EXEC_` | **Eliminar** cuando los runners de Engineering lean `REIN_EXEC_` | Suposición de un proyecto |
| `ship_state.load` que renombra al leer | **Sustituir** por una lectura pura y una reparación explícita | Renombró 16 archivos en un análisis de solo lectura |
| Referencias a PROXIMA en `rein-ship` y `rein-quick` | **Eliminar** | Kit universal |
| 2.600 tests | **Conservar** | Son el conocimiento acumulado del núcleo |

## J. Roadmap

Cada paso es publicable y reversible por separado. Ninguno renombra un comando.

| Paso | Cambio | Criterio de aceptación observable | Reversión |
| --- | --- | --- | --- |
| 0 | Versión de REIN en cada registro que escribe: estado de Ship, log de gates, episodio | Ningún registro nuevo sin versión durante 7 días. En paralelo y fuera del código: el plugin deja de leerse en vivo del checkout de desarrollo | Quitar el campo |
| 1 | Frontera: test que falla si el núcleo importa el driver; mover las dos funciones; carga diferida en `bin/rein`; cortar `routing` → `quota` | La suite pasa. El test de frontera falla al reintroducir el import | Borrar el test |
| 2 | Vigencia de revisión con cobertura completa calculada de git; `base` y `head` en el episodio; borrados cubiertos | El caso del addendum (editar un archivo no declarado) da obsoleta. La cola de PROXIMA admite un episodio nuevo sin cambios en su lado. **Exige auditoría independiente**: toca estado de aprobación | Volver a la lista declarada |
| 3 | `rein status`, de solo lectura, con procedencia | Sobre un candidato de PROXIMA y uno de `motive-connect` informa los cinco estados correctos; 126 sin comando de test | Quitar el comando |
| 4 | Verificación declarada: `gate.alwaysRun`, `gate.areas`, `gate.heavy`, `gate.taskTest` | Repetición sobre las cabeceras A, B y D del benchmark: `alwaysRun` alcanza el escape de A en menos de 10 s; el mapa de áreas alcanza los 33 de B | Quitar las claves |
| 5 | Plan: varias Verification, objetivos, `[full]`, `Unit`, `Risk` y sus validaciones | `plan-check` sobre los 690 cambios históricos: ninguno pasa a bloqueante salvo por líneas que hoy no corren | Aceptar solo la forma actual |
| 6 | Driver: brief permanente del proyecto en cada dispatch; clase de pregunta (`operational`, `scope`, `product`); línea base de `guard` para trabajo de otra sesión; reglas del repo disponibles en el worktree | Repetición de las 65 preguntas históricas: al menos 20 de las 27 operativas quedan respondidas por el brief | Quitar el brief |
| 7 | Contexto: salida ampliada de `detect` | En `motive` informa los crates sin cubrir y la ausencia de CI; en `proxima-api`, la cola y el motor | Volver al esquema anterior |
| 8 | Valores por defecto neutrales y limpieza de referencias a PROXIMA | PROXIMA sigue funcionando con su configuración explícita; `motive-connect` funciona sin configuración | Restaurar los valores |
| 9 | Separar paquetes | Solo si E1 lo justifica. Es el único paso que rompe el contrato del CLI | No hacerlo |

Orden: 0 y 1 primero. Los pasos 2 a 8 son independientes entre sí, salvo que 3 necesita 2.

## K. Incógnitas y experimentos

| Experimento | Qué decide | Diseño mínimo | Criterio, fijado antes de medir | ¿Bloquea? |
| --- | --- | --- | --- | --- |
| **E4 Portabilidad** | Si REIN es universal o tiene la forma de PROXIMA | Flujos F.1 y F.2 en `motive-connect`: workspace de 6 crates, 51 tests, sin servicios ni secretos | Completa sin editar código de REIN y sin `flow.config.json`; todo desconocido aparece listado; ningún valor por defecto de PROXIMA interviene | **Sí, antes de publicar como universal** |
| **E3 Verificación por niveles** | Los defectos de G.2 y el orden de G.3 | Repetición, sin tokens, de las 91 corridas de X2 con la política nueva; más las cabeceras del benchmark | Escapes hasta certificación ≤ los de la política actual; minutos de gate menores | **Sí, antes de cambiar un defecto de verificación** |
| **E2 Recuperación** | Si lo nativo se puede recomendar para corridas largas | Matar el grupo de procesos a mitad de corrida, en nativo y en Ship | Llega a certificado sin intervención, repite menos de una unidad y no deja procesos huérfanos | No. Hasta tenerlo, lo desatendido va por Ship |
| **E1 Nativo frente a Ship** | Invertir en el driver, congelarlo o reducirlo | El mismo plan de unas diez tareas con paralelismo real, dos repeticiones, orden alternado, mismos modelos, misma verificación y auditoría | Ship es modalidad recomendada si gana en tiempo hasta certificado o en intervenciones sin costar más de un 20 % adicional | No. Hasta tenerlo, el driver sigue congelado |

`motive` no sirve para E4: su `build.rs` falla sin `.deps/OBS.app` y sus comprobaciones necesitan
interfaz gráfica, captura de pantalla y llavero (HECHO, SUB).

Comprobaciones pequeñas, sin laboratorio:

- `worktree.baseRef: "head"` por ejecución. Decide si las unidades dependientes se pueden apilar en
  worktrees nativos.
- Tras el paso 6, la tasa real de preguntas operativas.
- Con 2.5.2 en uso, cuántas veces se reutiliza la evidencia dentro de una corrida.

Provisionales sin bloquear: selección de modelos, un implementador por cadena frente a uno por
tarea, regla de severidad del auditor, ubicación de Discover.

## L. Estado del consenso

**Cerradas**

- Python, sin reescritura, tres componentes, sin Router, Adapter ni Profile persistido.
- El núcleo no depende de Orca ni de un proveedor.
- La configuración explícita gana; un repo funciona sin configuración.
- `tasks.md` evoluciona; OpenSpec es opcional.
- El planificador propone unidades y el núcleo las valida.
- Verification admite objetivos, comandos, guardas y verificación manual.
- Auditoría por riesgo, independiente, sin escritura, con dos rondas como máximo.
- La revisión cubre todos los archivos cambiados, calculados de git.
- La reutilización de evidencia es del Engineering System cuando existe.
- `guard` se queda. REIN no cambia cuentas.
- 2.x sigue operativo; ningún comando se renombra.

**Provisionales y reversibles**

- Orden auditoría → certificación como defecto.
- Suite completa en la tarea cuando no hay selector ni declaración.
- Regla obligatoria del test de reproducción.
- Modelos por rol.
- Nombres de las claves nuevas de configuración.
- La forma de `[full]` y de `Unit` en el plan.

**Objeciones bloqueantes**

Ninguna impide empezar por los pasos 0 a 3. Dos condicionan pasos concretos:

- El paso 4 no cambia ningún defecto de verificación antes de E3.
- Nada se publica como «universal» antes de E4.

**Resolubles durante la implementación**

- Cómo cubre el episodio un archivo borrado, coordinado con la cola de Engineering.
- La redacción de cada consecuencia en `rein context`.
- El formato del brief permanente del driver.
- Qué funciones congeladas retira el dueño con el censo existente.

## M. Contraargumentos a ChatGPT

1. **El plan no debe llevar ejecución, verificación de niveles, integración ni entrega.** La
   sección 8 de la contrapropuesta lista cinco bloques. Tres de ellos son política. Cuando el
   planificador redactó política, falló de forma medida: 519 de 544 Verification pesadas tratadas
   como dirigidas, 400 compuestas de las que solo corre el primer segmento, 68 con el trabajo en
   prosa que nunca se ejecuta (HECHO, E4). El propio documento dice que el plan debe «referenciar
   las políticas del proyecto, no duplicar»; lo coherente es que esos bloques no existan en el plan.

2. **Seis niveles de verificación son cuatro de más.** Unidad y dependencia crítica no son niveles:
   son el mismo gate con otra base, y un campo que ya existe. Cada nivel con representación propia
   es una atestación más que mantener vigente.

3. **La identidad de diez atributos mezcla tres cosas.** Qué se evaluó (contenido), con qué
   (comando y entorno) y bajo qué reglas (política). Meter la política en la identidad obliga a
   invalidar evidencia cuando cambia la configuración, que es justo la lógica de invalidación que
   la decisión 8 rechazó para el Project Profile.

4. **«No imponer la suite completa por tarea» necesita un certificador con nombre.** Aceptarlo como
   opción declarada, sí. Como defecto, no: el árbitro ya rechazó el diferimiento general con datos.

5. **El mecanismo de ejecución no se escribe en el plan.** Depende de si Orca responde, de la cuota
   y de si el dueño estará presente. Nada de eso se sabe al planificar.

6. **La integración no necesita mecanismo nuevo.** El principio es correcto y lo acepto. Pero la
   comprobación semántica ya tiene dos instrumentos: el gate sobre el árbol integrado y la
   auditoría del candidato integrado. Lo que faltaba era nombrar al responsable y añadir «más de un
   implementador» como disparador de auditoría.

7. **La tabla de Adaptive Testing no puede ser política.** Ocho estrategias por tipo de trabajo,
   aplicadas por un agente, se convierten en ceremonia: el agente escribirá el test que la tabla
   pide. Una regla comprobable y siete recomendaciones es lo que la evidencia sostiene.

**Donde ChatGPT tenía razón y la Ronda 1 no:** el orden revisión → certificación en PROXIMA; que un
merge limpio no prueba integración; que las unidades las propone el planificador; que el commit
solo no identifica al candidato; que no todas las verificaciones son tests.
