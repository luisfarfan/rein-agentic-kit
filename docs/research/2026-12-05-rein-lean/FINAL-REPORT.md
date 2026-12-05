# REIN Lean — Informe final de ejecución

Fecha: 2026-12-05. Rama: `feat/rein-lean` (pusheada, sin merge a `main`, sin cambio de versión).
Base: `6a90aa8` (REIN 2.5.2). Cabecera: ver `git log -1`. Contrato: `CONSENSUS.md`, que prevalece.

Tamaño: 79 commits, 87 archivos, +12.506 / −648 líneas. Suite completa sobre el árbol final:
3.090 pruebas, 4 fallos, 27 omitidas. Los 4 fallos son de entorno (`tests/test_round6.py`,
`pnpm` sin versión fijada en `mise` dentro de directorios temporales) y fallan igual en `6a90aa8`
(línea base: 2.623 pruebas, los mismos 4).

REIN 2.5.2 sigue operativo: el checkout principal nunca cambió de rama y el plugin instalado lo lee
en vivo desde ahí.

## 1. Qué cambió, por paso del roadmap

| Paso | Estado | Qué quedó |
|---|---|---|
| 0 Versión en cada registro | Hecho, con límite | `lib/version.py` es la única fuente; `reinVersion`/`rein_version` en estado de ship, gate-log, registro quick y episodio de revisión. Límite: la versión no se subió, así que los registros de esta rama dicen `2.5.2` igual que los publicados |
| 0b Lectura pura del estado | Hecho | `ship_state.load` ya no renombra archivos corruptos; `quarantine()` es explícito. Consecuencia: un estado corrupto bloquea `rein ship` (126) hasta que el dueño lo mueva |
| 1 Frontera núcleo/driver | Hecho | El núcleo no importa el driver; `tests/test_core_boundary.py` lo prueba por AST y por subproceso |
| 2 Evidencia de revisión | Hecho | Conjunto REQUERIDO (derivado de git, base..head) frente a REVISADO (declarado por el auditor); el núcleo solo compara. `rein review record --base`; `base`, `head`, `deleted_files` (provisional) en el episodio; base movida cruzada con archivos revisados y `Paths`; indeterminable → 126; episodio de 2.5.2 → cobertura "unverified"; episodio nuevo sin `--base` no aprueba |
| 3 `rein status` | Hecho | Único comando nuevo. Solo lectura (probado byte a byte). Salidas 0/1/126. Procedencia local/engine/pipeline. Exige pase de nivel completo con tests realmente ejecutados |
| 4 Verificación declarada | Hecho, solo opt-in | `gate.alwaysRun`, `gate.areas`, `gate.taskTest`, `gate.heavy`. Valor malformado = error de configuración (126). Lo diferido queda visible como diferido, nunca como pasado |
| 5 Formato de plan | Hecho | `Unit`, `Risk` (vocabulario cerrado), varias `Verification:`, ruta suelta = target vía `commands.testOne`, `Verification [full]:`. Ejecución de la lista en `verify` y Ship |
| 6 Driver | Parcial | Brief permanente del proyecto en cada dispatch; clase de pregunta (`operational`/`scope`/`product`) registrada; aviso de reglas que no llegan al worker. Línea base del guard: **no implementada** (ver §5) |
| 7 Contexto (`detect`) | Hecho | `boundary` (CI, hooks, cola), `agentFiles`, `integrationBranch`, `unknown`, historial verificado |
| 8 Valores neutrales | Hecho, con excepción | Rama de integración resuelta (config → remoto por defecto → actual solo sin remoto; ambigua o sin resolver se niega). Excepción: el prefijo `PROXIMA_EXEC_` se mantiene porque los runners de PROXIMA lo leen |
| 9 División en paquetes | No aplicable | Condicionado a E1, que no se ejecutó |
| Contrato y skills | Hecho | `ENTRY.md`/`AGENTS.md`, `rein-plan`, `rein-audit`, `rein-role`, README con "Upgrading from 2.5", ejemplo de configuración |

## 2. Experimentos

**E3 — FAIL.** Repetición sin tokens de las 91 corridas de X2 más las cabeceras del benchmark.
Diferir la suite completa sube los escapes hasta certificación de 19 pares corrida/repo a 39
(contando desconocidos en contra) o 28 en el mejor caso. El ahorro de minutos de gate desaparece
frente a 2.5.2 al contar reparaciones. **Consecuencia aplicada:** ningún valor por defecto de
verificación cambió; las claves nuevas son solo opt-in. Detalle: `experiments/E3-RESULTS.md`.

**E4 — FAIL.** REIN sin configuración sobre un clon de `motive-connect` (Rust, sin CI). Con control
negativo: el gate de tarea daba PASS sin ejecutar ningún test, incluso con un test rojo commiteado.
Lo que sí pasó: ninguna suposición de PROXIMA en la salida, rama `main` resuelta sola, y el mecanismo
de revisión rechazó toda lista incompleta. **Consecuencia aplicada:** nada se presenta como
universal. Los fallos de tipo "aprueba sin evidencia" se corrigieron en la rama (§3), pero **E4 no se
repitió completo** tras las correcciones: solo sus reproducciones puntuales. Detalle:
`experiments/E4-RESULTS.md`.

E1 y E2: no ejecutados (no bloqueantes según el consenso).

## 3. Auditorías independientes (Opus) y correcciones

Cuatro rondas; el auditor nunca fue el implementador.

| Ronda | Alcance | Hallazgos | Resultado |
|---|---|---|---|
| 1 | Pasos 0–3 | 1 bloqueante (archivo declarado borrado y recreado quedaba aprobado), 2 importantes (aprobación sin `--base`; llamadores sin base actual) | Corregidos; reproducciones re-ejecutadas |
| 2 | Rama completa contra el consenso | 0 bloqueantes, 2 importantes (rama actual tomada como integración con remoto sin `origin/HEAD`; salto de suite bajo `taskTest: affected` no marcado diferido), 3 menores | Corregidos |
| 3 | Correcciones de E4 | 2 importantes (gate pasaba con 0 tests en cargo; `status` relajaba la revisión sin plan leído), 3 menores | Corregidos |
| 4 | Cierre | 3 importantes (caché y gate-log anteriores aún contaban; falso positivo "not found"), 2 menores | Corregidos |

**La última ronda de correcciones (C1–C5) no tiene auditoría independiente posterior**: está
cubierta por sus pruebas y por la suite completa, no por un auditor.

Correcciones de E4 verificadas por reproducción sobre el clon Rust:

| Caso | Antes | Después |
|---|---|---|
| Gate de tarea con test rojo commiteado | 0, PASS | 1, corre la suite completa y dice por qué |
| Target que no selecciona ningún test | `ok` | 1, `proves_nothing` |
| Crate sin tests, `rein gate --tier full` | 0, PASS | 1, "the test command ran no tests" |
| `status` tras gate solo de tarea + revisión aprobada | 0 | 1, "task-tier only" |
| `status` sin comando de test | 1 | 126 |
| `gate --help` | ejecutaba el gate y escribía en el log | imprime uso, no escribe nada |

## 4. Cambios de comportamiento que afectan a quien actualice desde 2.5

1. Un repo que integra en `develop` con otra rama por defecto en el host debe declarar
   `gate.integrationBranch`. **Ningún repo de PROXIMA lo declara hoy**: con esta rama, REIN se negaría
   a operar en ellos hasta que lo hagan.
2. Un repo con remoto pero sin `origin/HEAD` ya no usa la rama actual: declarar la clave o ejecutar
   `git remote set-head origin -a`.
3. Un APPROVED debe registrarse con `--base`; sin él no aprueba.
4. Un estado de ship corrupto ya no se renombra solo.
5. En stacks que el selector de afectados no mapea (todo salvo Python y Node), un cambio no mapeable
   hace correr la suite completa en el gate de tarea. Python y Node no cambian de selección.
6. El JSON del gate gana dos campos aditivos por slot de test (`zeroTests`, `zeroRunner`), también
   con las claves nuevas ausentes. La prueba de "salida idéntica" ignora esos dos campos.
7. El caché del slot de test usa una clave nueva: las entradas anteriores no se reutilizan.

## 5. Limitaciones y pendientes reales

- **E4 completo sin repetir** tras las correcciones; no ejecutado en Go, Python ni Node sin
  configuración. La salida de `go test` sin tests se reconoce por patrón, sin Go instalado para
  probarlo.
- **Línea base del guard (paso 6): no implementada.** `guard.py` atribuye por comparación
  antes/después y no conoce la identidad del escritor; cualquier línea base que el worker pudiera
  falsificar ocultaría escrituras reales. Queda como diseño pendiente.
- **Respuesta automática a preguntas operativas: sin efecto medible.** De 44 preguntas históricas
  reales, 0 coinciden con una formulación canónica. La ganancia esperada es que el brief evite la
  pregunta; no se midió.
- **`deleted_files` es provisional**: falta acordar el nombre con la cola de PROXIMA Engineering, cuyo
  `source_review` sigue rechazando borrados. Además el campo queda fuera de `reviewed_state_hash`.
- **Cobertura declarada del certificador (precisión 4): no existe.** Con `gate.integrationReady`, una
  `Verification [full]` queda "deferred" y `status` no llega a 0.
- **"Gate completo una sola vez" en flujo nativo** es texto en `ENTRY.md`; solo Ship lo hace cumplir.
- **`Unit` y `Risk` solo se validan** en `plan-check`; el driver no enruta por ellos.
- **Cambio solo de permisos de archivo** tras una aprobación no se detecta (anterior a esta rama).
- **Límites conocidos del selector**: un proyecto Python/Node con un archivo de otro lenguaje
  modificado sigue sin seleccionar tests (se mantuvo por compatibilidad).
- **Abiertos de E4**: F08 (un rojo no dice qué test falló), F11–F16, F18.
- **Versión**: al publicar hay que subirla; hasta entonces los registros de la rama no se distinguen
  de los de 2.5.2.
- **Ruta de instalación del plugin**: se lee en vivo del checkout principal; se recomienda fijarla a
  una versión antes de mezclar.
- **`worktree.baseRef`** de Orca: sin verificar.
- **Sin ejecución real de Ship ni Quick de extremo a extremo** contra Orca en esta rama: la capacidad
  no se consultó, así que no se lanzaron workers. La cobertura del driver es la de la suite.
- **E1, E2 y el paso 9**: no ejecutados.
- Las ramas de trabajo `lean/a-evidence`, `lean/b-plan` y `lean/c-context` y sus worktrees son
  locales y pueden borrarse; todo su contenido está en `feat/rein-lean`.
