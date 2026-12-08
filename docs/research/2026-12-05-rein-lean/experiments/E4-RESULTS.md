# E4 — Portabilidad: ¿funciona el núcleo de REIN, sin configurar, en un proyecto que no se parece a donde nació?

Fecha: 2026-12-05. Ejecutó: un agente (Claude Sonnet 5.5) que **no escribió código de REIN ni configuración**.
Todo lo producido está en `/private/tmp/claude-501/s/216109119386/scratchpad/e4/`.

## 0. Veredicto (versión corta)

**FAIL.** REIN no puede llamarse «universal» con la evidencia de E4.

Criterio de aprobación de E4 (ROUND-2, sección K, fila E4), citado literalmente:

> «Completa sin editar código de REIN y sin `flow.config.json`; todo desconocido aparece listado; ningún valor por defecto de PROXIMA interviene» — ¿Bloquea? «**Sí, antes de publicar como universal**».

| Cláusula | Resultado | Evidencia |
| --- | --- | --- |
| Completa sin editar código de REIN y sin `flow.config.json` | **Parcial.** El flujo F.1 llegó mecánicamente a `rein status` exit 0, sin tocar REIN ni crear config. Pero llegó con evidencia de integridad rota: el gate de tarea dio PASS sin ejecutar ni un test (F01) y `status` acepta ese PASS como evidencia (F04) | §3.3, §3.4, §4 |
| Todo desconocido aparece listado | **NO.** Dos de las tres consecuencias que `detect` lista son falsas o están incompletas: «el gate de tarea corre la suite completa» (no la corre, F07) y «`rein status` sale con 126» sin comando de test (sale con 1, F06). Faltan desconocidos reales (F18) | §3.1, §4 |
| Ningún valor por defecto de PROXIMA interviene | **Sí, en lo observable.** Ninguna salida menciona PROXIMA, `develop`, pnpm; rama `main` resuelta por `remote-default`. Matiz: el defecto que rompe es la forma de Python/JS (mapeo de tests hermanos), no el de PROXIMA | §3.1 |

No es INCONCLUSIVE: hay un control negativo directo (§3.3). Con un test rojo **commiteado** en la rama,
`rein gate --tier task --base main` termina `PASS`, exit 0. Solo el nivel `full` lo pone rojo.

Condición bloqueante del consenso que sigue en pie: «Nada se publica como "universal" antes de E4» (ROUND-2 §L).

## 1. Método

- **Sujeto**: `/Users/luisfarfan/Developer/products/motive-connect` (Rust, workspace de 6 crates, sin CI, integra en `main`). **Nunca se escribió ahí**: se verificó al final (`git status` limpio, `HEAD` = `d8ac7d5`).
- **Clon**: `git clone --bare <sujeto> origin.git` y `git clone origin.git motive-connect`, de modo que `origin` apunta a un bare local de e4 (nunca al GitHub real) y `origin/HEAD` = `main`. Para `detect` también se clonó `~/Developer/products/motive` (9 `Cargo.toml` anidados).
- **REIN bajo prueba** (solo lectura): `/Users/luisfarfan/Developer/labs/agents/rein/.claude/worktrees/rein-lean`, `rein 2.5.2`, invocado como `python3 plugins/rein/bin/rein <cmd>`.
  - **Aviso de reproducibilidad**: ese worktree se movió durante la corrida. Empecé sobre `a67756b` (13:51); a las 14:00:39 entró el merge `60713dc` (`lean/c-context`). `git diff a67756b 60713dc` toca **solo documentación** (ENTRY.md, skills, README, PROVIDERS, `flow.config.example.json`, AGENTS.md); `lib/` y `bin/` son idénticos. Los hallazgos de comportamiento valen para los dos commits. Los de documentación (F11) se evalúan contra ambas versiones.
- **Aislamiento de estado**: `REIN_CACHE_DIR`, `REIN_GATE_LOG_DIR` y `REIN_STATE_DIR` apuntan a `e4/state/` (variables documentadas, no config del proyecto) para no escribir en `~/.cache/rein` ni `~/.claude/rein`. Verifiqué después que ninguna escritura mía cayó ahí. Sí se escribió, y no se puede evitar, en `~/.cargo/registry` (descarga de crates).
- **Registro**: `tools/run.py <etiqueta> <cwd> -- <cmd>` guarda cada comando en `commands.log` (cmd, exit, tiempo de pared) y su salida completa en `out/NNN-etiqueta.txt` (81 archivos). Las referencias `[NNN]` de este documento son esos números.
- **El agente**: leí ROUND-2 (D, E.2, F.1, J, K), CONSENSUS (§3, §4), `reference.md` y `ENTRY.md` + skills, y actué como los dos dicen. Elegí el cambio leyendo código.
- **Herramientas**: cargo/rustc 1.99.1, git 2.55.0, Python 3.13.15, macOS 27.2.1. Git en español (`LANG` vacío): relevante para F19.

## 2. El cambio real (F.1)

**Bug encontrado leyendo `crates/schema/src/validate.rs`**: `Observation::validate` rechaza un mensaje de chat vacío con `body.is_empty()`, pero `sanitize_text` conserva `\n` y `\t` a propósito, así que un mensaje `"\n"` o `"   "` entra al journal como evento en blanco. El `display_name` del viewer ya usa `trim().is_empty()` (línea 97).

Parche (`change.patch`, +13/−1): `body.is_empty()` → `body.trim().is_empty()` más el test `rejects_text_that_is_only_whitespace` (3 casos en blanco y un caso con texto que debe seguir aceptándose). Rama `fix/whitespace-only-chat-message` desde `main`, commit `3cc2e0e`.

Plan (`plans/plan-*.md`): `Risk: contract` (el crate `schema` es la frontera adaptador→journal y se acepta menos), `Paths: crates/schema/src/validate.rs`. Escribí **tres variantes** de `Verification` porque la skill actual dice «Prefer a test target (a path, optionally `::test_id`)»:

| Variante | `Verification:` | `plan-check --gate` | `verify --plan` (test aún rojo) |
| --- | --- | --- | --- |
| A, ruta | `crates/schema/src/validate.rs::rejects_text_that_is_only_whitespace` | sin hallazgos, exit 0 [006] | **`ok`** — `every verification can prove something` [011] |
| B, nombre | `rejects_text_that_is_only_whitespace` | IMPORTANT: «never runs» [007] | `skipped`, y aun así imprime «every verification can prove something» [014] |
| C, comando | `` `cargo test -p motive-connect-schema rejects_text_that_is_only_whitespace` `` | sin hallazgos [008] | `failed` (correcto: rojo antes del arreglo) [015]; `ok` tras el arreglo [017] |

La variante A es la que la skill recomienda y es **ciega** en Rust (F02, F03): compone `cargo test crates/schema/src/validate.rs::rejects_…`, que cargo trata como un filtro de nombre que no coincide con nada. Comprobación manual [012]: 9 binarios, `running 0 tests`, exit 0. Adopté C y lo declaro: sin haberlo comprobado a mano, A habría pasado todo el flujo sin ejecutar el test.

## 3. Transcripción de lo medido

### 3.1 Contexto sin configuración (roadmap filas 7 y 8)

`doctor` [001], `detect` [002], `context` [003] sobre `motive-connect`; `detect`/`doctor` [004][005] sobre `motive`. Tiempos: 0,2–0,55 s.

```
integration branch : main (remote-default)
unknown (what REIN could not determine, and what follows):
  - CI and integration queue: certification is local and nothing enforces it
  - gate.affected strategy: the task gate runs the whole suite
```
```
"boundary": {"ci": {"present": false, "files": []}, "hooks": {"present": false, "files": []}, "queue": {"present": false}}
"integrationBranch": {"name": "main", "source": "remote-default"}
"commands": test=cargo test · testOne=cargo test {target} · lint=cargo clippy -- -D warnings · typecheck=cargo check · build=cargo build   (todos "autodetect")
"capabilityScope": {"machine": ["openspec","bd","git","node","python3"], "repo": []}
```

| Criterio (fila 7/8) | Resultado |
| --- | --- |
| Stack y comandos detectados | OK. Rust/cargo, 5 comandos con origen `autodetect`, sin ausentes |
| Rama de integración `main` con su fuente | OK. `remote-default` |
| Sin CI/hooks/cola, informado como tal | OK en `detect`/`context` (`boundary.*.present=false`). `doctor` en texto no muestra `boundary`, solo la línea de `unknown` |
| `unknown` sensato | **Parcial**. La entrada `gate.affected` es falsa (F07); faltan desconocidos (F18) |
| `motive`: crates anidados sin cubrir | OK: «9 nested Cargo.toml are not run by `cargo test`» (coincide con los 9 reales). Solo el conteo, sin rutas; los 71 `test_*.py` no se mencionan (F18) |
| Referencias a PROXIMA, `develop`, pnpm | **Ninguna** en las 81 salidas (`grep`). Sondeo estático: ni `ENTRY.md` ni las skills nombran PROXIMA; en `lib/` quedan `PROXIMA_EXEC_` (se sigue exportando junto a `REIN_EXEC_`, no ejercitado aquí) y `AMBIGUITY_WITNESS = "develop"` (F22) |

Sondas extra (`probes/`):
- Directorio vacío no-git: `detect` stack `unknown`, `unknown` lista «test command»; `status` 126, `gate` 126 [041–043].
- Git sin remoto en rama `trunk`: `integrationBranch` = `trunk`/`current` [044].
- `main` + `origin/develop` en el remoto: `ambiguous`, mensaje «both main and develop exist on the remote; declare gate.integrationBranch» [047]. Rechaza adivinar y dice qué clave poner: buen comportamiento.

### 3.2 Flujo F.1: línea de tiempo con tiempos

| # | Paso | Comando | exit | pared |
| --- | --- | --- | --- | --- |
| 009 | `status` base en `main` | `rein status` | 1 | 0,36 s |
| 011 | plan A contra el test rojo | `rein verify --plan` | 0 | 15,5 s (primera compilación completa) |
| 016 | `status` antes del gate | `rein status --base main` | 1 | 0,23 s |
| 017 | task verification verde (plan C) | `rein verify --plan` | 0 | 0,94 s |
| 018 | `verify` de todos los comandos | `rein verify` | 0 | 28,7 s |
| 020/021 | gate de tarea | `rein gate --tier task --base main` | 0 | 1,3 s / 0,7 s |
| 023 | **gate completo n.º 1** (ruta larga) | `rein gate --tier full` | **1** | 10,6 s |
| 025 | **gate completo n.º 2** (target corto) | `rein gate --tier full` | 0 | 19,2 s |
| 026 | `status` tras gate | `rein status --base main` | 1 | 0,22 s |
| 028/031 | review `APPROVED` con `--files` incompleto (2 intentos) | `rein review record --base main …` | 1 | 0,16 s |
| 032 | review completo | `rein review record --base main --files <4>` | 0 | 0,13 s |
| 033 | `review check` | | 0 | 0,14 s |
| 034 | `status` tras review | `rein status --base main` | **0** | 0,30 s |
| 036 | `status` tras 1 edición sin commitear | | **1** (`stale`) | 0,26 s |

Sobre «gate completo exactamente una vez»: corrió **dos veces**. La primera falló por entorno, no por el código [023]: los tests `e2e` de `motive-connect` crean un socket Unix en `target/tmp/<dir>/run/connect.sock` y en macOS `sun_path` admite 104 bytes; la ruta de e4 es más larga (106). Moví el target a `e4/t` con `CARGO_TARGET_DIR` y repetí. Es un límite del sujeto más mi ruta, no de REIN; REIN solo lo vuelve opaco (F08). Verde = una ejecución real; el resto de las pasadas fue de caché.

Salida de los dos estados clave del `status` (extracto):

```
[026] verification: passed [local] tier=full exit=0 · review: missing coverage=missing · => evidence is missing or stale   (exit 1)
[034] verification: passed [local] tier=full exit=0 · review: approved [local] coverage=covered · => evidence stands for this tree (exit 0)
[036] verification: stale — the 5 recorded gate(s) judged a different tree
      review: stale — changed since approval: crates/schema/src/validate.rs        (exit 1)
```

### 3.3 Control negativo del gate de tarea (el hallazgo central)

Primer gate de tarea [020]/[021] (con el cambio ya commiteado en [021]):

```
test       [skipped      ] exit=-  0ms  $
affected tests: none (0 file(s)) -- no test is affected by the changed files
PASS: passed: lint, typecheck                                              (exit 0)
```
`--json` [022]: `"affected": {"strategy": "testOne", "mode": "none", "reason": "no test is affected by the changed files"}`.

Para saber si es ceguera o acierto, en una copia (`probes/mc-rebase`) reintroduje el bug **manteniendo el test nuevo**, commiteado:

| Comando sobre la misma rama con test rojo | Resultado |
| --- | --- |
| `rein gate --tier task --base main` [074] | **PASS, exit 0** (`test [skipped]`) |
| `rein gate --tier task` sin `--base` [075] | `affected tests: full … no --base was given` → `FAIL`, exit 1 |
| `rein gate --tier full` [076] | `FAIL`, exit 1 |

Causa (lectura de `lib/affected.py`): `strategy()` devuelve `"testOne"` ante cualquier `commands.testOne` con `{target}` (líneas 140–172) y `compute()` mapea archivos cambiados a tests con `_sibling_tests` (nombres `test_*.py`, `*.test.js`). En Rust los tests viven en el mismo archivo, así que el mapa es vacío y `run([])` devuelve `mode="none"`. El flujo F.1 de ROUND-2 («gate tarea al terminar») queda sin test alguno en Rust. Lo mismo ocurrirá con cualquier stack sin esa convención de nombres.

### 3.4 `rein status` acepta cualquier nivel como «pasado»

Tras el gate completo verde y la review aprobada (`status` exit 0), ejecuté un gate de tarea sobre el mismo árbol [065] y volví a pedir `status` [066]:

```
verification: passed [local] tier=task exit=0
  slots: lint=ok (cached), typecheck=ok (cached), test=skipped
review      : approved [local] coverage=covered
=> evidence stands for this tree                                           (exit 0)
```
`lib/status.py:_verification` toma la última entrada del log para ese árbol y exige solo `exit == 0`. Con F01, un repo Rust llega a `status` exit 0 con gate de tarea (sin tests) más una review, sin haber corrido jamás la suite.

### 3.5 Mecanismo de revisión (lo que sí funciona)

| Prueba | Resultado |
| --- | --- |
| `APPROVED` con `--files crates/schema/src/lib.rs` (no incluye lo cambiado) [028] | Rechazado: «missing crates/schema/src/validate.rs, tasks.md»; no se escribió episodio [029] |
| `APPROVED` con `validate.rs` + `lib.rs` [031] | Rechazado: «missing tasks.md» |
| `--reviewer implementer` [035] | Rechazado |
| Edición posterior de un archivo declarado [036][037] | `stale`, exit 1; al revertirla [038], vuelve a vigente |
| Edición posterior de un archivo **no declarado** (`core/src/ops.rs`) [039][040] | `coverage: incomplete`, exit 1 (el caso del addendum) |
| Rebase sobre `main` movida con un archivo ajeno [067] | Vigente con nota «base moved … none reviewed or inside the plan Paths: the review stands» |
| Rebase sobre `main` movida que toca un archivo de contexto declarado [069] | `stale`, nombra `crates/schema/src/lib.rs` |
| `--base` inexistente en árbol limpio [071] | exit 126, `undeterminable` (correcto) |

Honestidad: el episodio lo grabé yo, autor del cambio, con `--reviewer e4-self-review-NOT-independent`. REIN lo aceptó y `status` lo mostró como `approved [local]`: **la independencia no es verificable** (solo se rechaza el literal `implementer`). Se grabó únicamente para ejercitar el mecanismo; no es una auditoría.

## 4. Registro de fricción

Clases: BUG (comportamiento erróneo) · GAP (falta algo para una herramienta universal) · DOC (texto erróneo o poco claro) · OK-BY-DESIGN. Severidad entre corchetes.

| ID | Clase | Qué pasó | Evidencia |
| --- | --- | --- | --- |
| F01 | **BUG [alta]** | `rein gate --tier task --base <ref>` da PASS sin ejecutar ningún test en Rust, incluso con un test rojo commiteado. `strategy()`→`testOne` + mapa de hermanos de Python/JS → `mode none`. El PASS final no distingue «pasó» de «no corrió» (`skipped` queda en `ignored`) | [020][021][022][074] vs [075][076]; `lib/affected.py:140-172, 484-520` |
| F02 | **BUG [alta]** | `rein verify --plan` marca `ok` un target que no selecciona ningún test en cargo. La guarda `proves_nothing` solo reconoce frases de pytest/jest/vitest y el exit 5 de pytest, sobre las primeras 20 líneas de salida; cargo imprime `running 0 tests … 0 passed` tras líneas `Compiling`. Contradice CONSENSUS §4 («cero tests es `proves_nothing`»). `rein verify` también da `[ok]` a `testOne` con `running 0 tests` | [011][012][018]; `lib/verify.py:137-142, 860-880` |
| F03 | **GAP [alta]** | `plan-check` acepta un target de ruta si el archivo existe, sin saber que en Rust `{target}` es un filtro de nombre. La skill pide «prefer a test target (a path)». Sin una forma de selector por stack, la forma recomendada pasa en silencio | [006]; skill `rein-plan` (60713dc) |
| F04 | **BUG [alta]** | `rein status` cuenta como verificación `passed` la última entrada del log de ese árbol con `exit==0`, sea cual sea el nivel (`tier=task`, `test=skipped`). Un gate de tarea posterior pisa al gate completo. Contradice F.1/CONSENSUS §3 (la certificación es el completo) | [065][066]; `lib/status.py:60-100` |
| F05 | **GAP [media]** | `status` solo da exit 0 con review `approved`; no existe `review.required` (D.4: `risk` por defecto). Un cambio sin `Risk` (el caso de F.1, «Auditoría: solo si toca una clase de riesgo») queda en exit 1 «evidence is missing or stale» sin decir que la review es opcional. `status` no lee el plan ni `Risk` | `lib/status.py:222-230`; [016][026] |
| F06 | **BUG [media]** | Sin comando de test, `rein status` sale **1** («verification missing»), no 126. `detect.unknown` dice «rein status exits 126» y roadmap fila 3 exige 126. `gate` sí da 126 | [044]–[046] |
| F07 | **BUG [media]** | `unknown` dice «gate.affected strategy: the task gate runs the whole suite (median 18.8s…)». Es falso siempre que `testOne` tenga `{target}` (cualquier stack): el gate de tarea elige `testOne`/`none`, no `full`. Incumple «todo desconocido aparece listado» (el listado afirma lo contrario de lo que ocurre) | [002][081] vs [021] |
| F08 | **GAP [media]** | Un rojo no dice cuál test falló ni cómo verlo: `FAIL: failed: test [failed] exit=101` más 5 líneas de cabecera de cargo (`Compiling…`). Existe `error_lines()` en `verify.py`, pero no se usa en la salida. Con mi rojo de entorno tardé en dar con la causa ejecutando cargo a mano | [018][023] |
| F09 | **GAP [baja]** | `rein gate` sin comando de test: «SETUP: no gate command ran — fix the environment». No dice «stack desconocido / defina `commands.test` en flow.config.json», que `detect` sí sabe | [043][046] |
| F10 | **BUG [media]** | `--help` no es ayuda: `gate --help` **ejecuta el gate y registra una entrada** que luego `status` presenta como evidencia (`tier=default`); `verify --help` ejecuta los 5 comandos (17,7 s); `status/detect/doctor/context/tasks/env --help` ejecutan el comando; `review --help` → «unknown subcommand», exit 2; `plan-check --help` → JSON de error con exit 0; `gate-log/role --help` → uso con exit 2. El reference dice «Every command below exists in `rein --help`» (el global sí funciona) | [049]–[060] |
| F11 | **DOC [media]** | (a) `ENTRY.md` en `a67756b` no nombraba ningún comando de REIN; en `60713dc` (14:00:39) ya dice «unit gate `rein gate --tier task --base <ref>`, audit, certification, `rein status`»: resuelto a mitad de corrida, **pero** ahora prescribe como primer paso el gate que falla en F01. (b) La skill `rein-plan`, paso 3, dice escribir en `<repo>/openspec/changes/<c>/` mientras `rein context` resuelve `plan.source: tasks-md`, `tasks.md` en la raíz. (c) Nuevo orden «auditoría → certificación»; el encargo de esta corrida pedía gate y luego review, así que el orden se invirtió respecto al contrato nuevo | `diff a67756b 60713dc`; [003] |
| F12 | **DOC [baja]** | Cuatro nombres de nivel (`task`, `integration`, `release`, `full`); ROUND-2/CONSENSUS dicen `--tier full`, `reference.md` dice «Legacy `--tier full`». Sin `testIntegration` los tres últimos son idénticos (comprobado: `integration` salió 100 % de caché sobre `full`) y no se dice cuál escoger | [061][062] |
| F13 | **GAP [baja]** | `.rein/` se escribe dentro del repo al grabar la review y queda como `?? .rein/` en `git status`; el repo del sujeto no lo ignora y nada lo avisa. Además un `tasks.md` sin commitear cuenta como archivo cambiado que la review debe declarar (el rechazo lo nombra). Ambos razonables, pero sorpresa para quien no leyó el reference | [031][032] |
| F14 | **GAP [baja]** | `rein doctor` de un proyecto muestra el `ledger` de 338 corridas ajenas y un «latest workflow run» de la sesión de Claude de **otro** proyecto (REIN); lista capacidades de la máquina (`openspec`, `bd`, `node`) sin la separación que `detect` sí tiene; imprime `models: haiku/sonnet/opus` y `maxReviewRounds=3` (la skill dice dos rondas; la clave de ship es `maxAuditRounds=2`) como si fueran del proyecto | [001][005] |
| F15 | **OK-BY-DESIGN** | La independencia del revisor es una cadena libre; solo se rechaza `implementer`. REIN «atesta, no hace cumplir» (ROUND-2 §C). Aun así `status` muestra `approved [local]` sin indicar que no hay prueba de independencia | [032][035] |
| F16 | **DOC [baja]** | `rein verify` sale 0 aunque `test` haya fallado (documentado: exit 0 si todos se pudieron invocar). Un agente que lea solo el exit concluye verde | [018] |
| F17 | **BUG [baja]** | `verify --plan` con una tarea `skipped` (no se ejecutó) imprime igualmente «every verification can prove something» | [014] |
| F18 | **GAP [media]** | `unknown` de `motive` informa «9 nested Cargo.toml» sin rutas y no menciona los 71 `test_*.py` (D.2.1, segunda mitad). En `motive-connect` no lista que **no hay selector de tests por estilo del stack**, ni la ausencia de política de revisión, ni que `testOne` es filtro de nombre y no ruta | [004][002] |
| F19 | **DOC [baja]** | Con un `--base` inexistente: «git rev-parse failed: fatal: Se necesitó una revisión singular» (stderr de git localizado, sin el nombre del ref ni qué hacer). Con `LC_ALL=C` sale en inglés [072] | [071][073] |
| F20 | **OK-BY-DESIGN** | `AMBIGUITY_WITNESS = "develop"`: cualquier repo con `origin/develop` y `main` por defecto queda `ambiguous`. Es convención gitflow, no PROXIMA; rechaza adivinar y nombra la clave a declarar | [047] |
| F21 | **Premisa obsoleta** | ROUND-2 describe `motive-connect` con «51 tests». Hoy: workspace de 6 crates, 67 pasan + 1 ignorado con mi test (66 + 1 antes) | [080] |
| F22 | **OK-BY-DESIGN** | `plan-check`/`doctor` advierten que la raíz está bajo `/private/tmp` (se pierde `.rein/` al reiniciar). Cierto por mi ubicación de trabajo | [006] |

Hipótesis que **descarté**: «el gate de tarea ignora cambios sin commitear». Falso: `affected.changed_files` incluye `base...HEAD`, el árbol de trabajo y los archivos no rastreados. Lo comprobé en el código antes de reportarlo.

Contaminación propia que **detecté y corregí**: usé el mismo `CARGO_TARGET_DIR` (`e4/t`) para el clon y para la copia de sondeo. Cargo reutilizó un artefacto de `schema` de la copia con el bug reintroducido y mi recuento [077] mostró un test rojo espurio. Limpié `-p motive-connect-schema` y repetí [080]: 67/0/1. El gate completo verde [025] ocurrió **antes** de crear la copia y compiló todo desde cero en `e4/t`; es válido.

## 5. Veredicto contra el criterio, y qué tendría que ser cierto para decir «universal»

**FAIL** (§0). El defecto que decide no es un valor por defecto de PROXIMA: es que las barreras que protegen el flujo (gate de tarea, guarda `proves_nothing`, `status`) se diseñaron con la forma de Python/JS y fallan **en silencio** en otro stack. Que no falle ruidosamente es lo grave: F.1 asegura «gate tarea al terminar; gate completo una vez» y en Rust la primera mitad no verifica nada y la segunda la acepta `status` igualmente.

Para llamar «universal» a REIN haría falta, como mínimo:

1. **Selección de afectados que no mienta**: `mode none` solo cuando el mapeo es fiable para ese stack. Sin mapeador (Rust, Go, …), el gate de tarea corre la suite o dice `unknown`, jamás PASS silencioso (F01, F07).
2. **Cero tests detectado por runner** (`cargo`: `running 0 tests`; `go test`: `no test files`; etc.) en `verify --plan` y en el gate, sobre la salida completa, no sobre 20 líneas (F02).
3. **Semántica de `{target}` por stack** y `plan-check` que la valide; la skill no puede recomendar «ruta» donde `testOne` es filtro de nombre (F03).
4. **`status`** que exija el nivel de certificación (completo, o el del certificador declarado), que modele `review.required: risk` (F05) y que devuelva 126 sin comando de test (F04, F05, F06).
5. **`unknown` generado por el mismo código que decide el comportamiento**, con un test por stack que compare lo anunciado con lo ejecutado (F07, F18).
6. **Salida de rojo accionable** y `--help` que no actúe (F08, F09, F10).
7. **Una suite de conformidad por stack**: F.1 y F.2 sobre al menos Rust, Go, Python y Node con un gestor distinto de pnpm, cada una con un **control negativo** (un test rojo debe poner rojo cada nivel que dice cubrirlo). Esta corrida demuestra que un solo stack distinto del original encontró cuatro defectos altos.

## 6. Límites de esta corrida

- **Un proyecto, un stack** (Rust), una máquina (macOS), una sesión. No se midieron Go, Python ni Node con un gestor distinto de pnpm; que otros stacks sufren lo mismo que Rust es una inferencia por lectura de `affected.py`, no una medición.
- **F.2 no se ejecutó**: requiere CI, 3–5 tareas y un implementador subagente; `motive-connect` no tiene CI. Solo se midió F.1 (el encargo). La rama «certificador declarado» (`gate.integrationReady`) tampoco, por exigir config.
- **Autorrevisión**: la review es mía y no independiente; ejercita el mecanismo, no su valor. Tampoco se probó `rein status` con `deferred`/`[full]`.
- **Orca estaba disponible y no se usó** (F.1 es nativo): no se evaluó que `rein context` diga «Quick y Ship no disponibles» (D.5).
- **Entorno**: el rojo de los `e2e` por ruta larga y la contaminación de `CARGO_TARGET_DIR` son de mi montaje, no de REIN. Redirigí tres variables de estado de REIN a `e4/state/`; una corrida con los defectos de HOME podría mostrar diferencias de caché.
- **Documentación móvil**: ENTRY.md y las skills cambiaron a las 14:00:39 mientras corría. El código no.
- **Comprobaciones por lectura de código** (no por ejecución dedicada): F05 (`status.py`), el mecanismo de F01/F07 (`affected.py`), la lista de patrones de F02 (`verify.py`).

## 7. Cómo reproducir

```bash
E4=/private/tmp/claude-501/s/216109119386/scratchpad/e4
R=/Users/luisfarfan/Developer/labs/agents/rein/.claude/worktrees/rein-lean/plugins/rein/bin/rein
mkdir -p $E4/state/{cache,gatelog,state} && cd $E4
git clone --bare ~/Developer/products/motive-connect origin.git && git clone origin.git motive-connect
export REIN_CACHE_DIR=$E4/state/cache REIN_GATE_LOG_DIR=$E4/state/gatelog REIN_STATE_DIR=$E4/state/state
export CARGO_TARGET_DIR=$E4/t              # ruta corta: los e2e abren un socket Unix de <104 bytes
cd motive-connect
python3 $R doctor; python3 $R detect; python3 $R context                 # §3.1
git switch -c fix/whitespace-only-chat-message
git apply $E4/change.patch && git commit -am "fix(schema): reject whitespace-only chat"
cp $E4/plans/plan-C-command.md tasks.md                                   # (plan-A-target-path.md reproduce F02/F03)
python3 $R plan-check tasks.md --root . --gate; python3 $R verify --plan
python3 $R gate --tier task --base main                                   # PASS sin tests (F01)
python3 $R gate --tier full                                               # una vez
python3 $R status --base main                                             # exit 1: sin review
python3 $R review record --change whitespace-only-chat-message --base main \
  --verdict APPROVED --files crates/schema/src/validate.rs,tasks.md --reviewer someone   # rechazado si falta un archivo
# control negativo F01: revertir la línea a body.is_empty(), commitear, y repetir los dos gates:
sed -i '' 's/body.trim().is_empty()/body.is_empty()/' crates/schema/src/validate.rs && git commit -qam probe
python3 $R gate --tier task --base main   # PASS (falso)      ·    python3 $R gate --tier full   # FAIL
```

## 8. Archivos

- `/private/tmp/claude-501/s/216109119386/scratchpad/e4/E4-RESULTS.md` este documento
- `/private/tmp/claude-501/s/216109119386/scratchpad/e4/commands.log` y `.../out/NNN-*.txt` registro crudo (81 comandos, con cmd, exit, tiempo)
- `.../change.patch` el parche; `.../plans/` las tres variantes del plan y el `tasks.md` usado
- `.../motive-connect/` el clon; `.../probes/` sondas (`empty`, `trunk-noremote`, `amb`, `mc-rebase`); `.../tools/run.py` el ejecutor con registro
