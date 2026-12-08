# E3 — Verificación por niveles: repetición sin tokens de las 91 corridas de X2 y de las cabeceras del benchmark

Fecha: 2026-12-05. Rama evaluada: `feat/rein-lean` (worktree `rein-lean`). Nadie escribió código de producto; todo lo
producido está en este directorio (`/private/tmp/claude-501/s/216109119386/scratchpad/e3/`).

## 0. Veredicto

**FAIL** frente al criterio fijado antes de medir (ROUND-2 §K, fila E3): «escapes hasta certificación ≤ los de la política
actual; minutos de gate menores».

| Criterio | Política actual (C) | Política nueva (N) | Resultado |
| --- | --- | --- | --- |
| Escapes que llegan a certificación, por gate rojo | **23** | **78** conservador (los 34 sin nombre de test cuentan contra N); **44** en el mejor caso (se excluyen esos 34) | **No se cumple** en ninguno de los dos |
| Lo mismo, por par (corrida, repo) | **19** | **39** conservador; **32** mejor caso | **No se cumple** |
| Minutos de gate sobre las 91 corridas | 1.210,5 min tal como se registró; **934,8 min** con el código vigente (2.5.2, sin el falso positivo de `requirements.py`) | 1.165,9 (supuestos medidos); 902,4 (lista estrecha de invariantes); 621,3 (cota inferior: `alwaysRun` y `areas` gratis) | **Depende del supuesto**: menor que lo registrado en las tres, menor que el código vigente solo con la lista estrecha (−3 %) o con costo cero. Con el costo de reparar los escapes, N pierde frente al código vigente en todo menos en la cota inferior |

El FAIL es **robusto frente a lo que no se pudo determinar**: aun si se supone que `alwaysRun` contiene *todos* los tests
de reglas transversales que fallaron (conocimiento a posteriori) y que los 34 gates sin nombre se habrían atrapado,
quedan 15 gates (11 pares corrida-repo) que solo la suite completa ve: 4 regresiones colaterales de dominio, 8 fallos de
entorno/tiempo y 3 heredados de la base. N seguiría por encima de C (28 frente a 19 pares).

La evidencia **no basta** para dos cosas, y se dice aparte (§7): qué ocurre *después* de certificación (los registros no
contienen nada posterior a la entrega) y cuántos de los 34 gates sin nombre eran defectos reales del cambio.

Qué aguanta y qué no, en una línea: **diferir la suite completa por defecto no es defendible con estos datos**; lo que sí
queda demostrado en el benchmark es que un invariante declarado atrapa el defecto de A, que el mapa de áreas atrapa los
defectos de integración de B (31 de 33 con un mapa estructural), y que D necesita la suite completa después de su ronda de
arreglos. Los tres cuestan más de lo que el plan suponía (§5).

## 1. Método y fuentes

Repetición sin tokens, solo lectura sobre copias.

* **Datos de X2** (copiados a `data/`, sin modificar): los 91 registros de gates (`*.gates.jsonl`) y los 118 estados de
  Ship (`*.json`) de R1; `r2.json` y `b2.py` de R2; `x2*.py`, `x2.json`, `_red_gates.json`. 91 de 118 corridas tienen log
  de gates (oct 42, nov 40, dic 9).
* **Reproducción de X2**: `scripts/x2lib/` es el cargador y clasificador de X2 sin cambios salvo la ruta de datos. Reproduce
  1.210,5 min (observado), 934,8 (2.5.2), 96 gates rojos de tarea, 65 «escapes», 44 pares (corrida, tarea), 25 pares
  (corrida, repo). Ninguna función de REIN se llama en esta parte.
* **Qué registra cada corrida**: por gate, el tipo (tarea, repo, auditoría), el nivel, la decisión, las ranuras
  (`lint`, `typecheck`, `test`, `build`) con duración, cola, resultado y comando, el modo de selección de tests
  (`run`, `full`, `none`) y su razón, y la línea de Verification con su código de salida. **No registra qué test falló.**
  Solo el último fallo de cada tarea queda como texto en el estado (`last_failure`), de ahí los nombres de tests de 31 de
  los 65 escapes.
* **Benchmark** (§5): clones locales de `t3-A`, `t3-B`, `t3-D` (candidatos del lab) en `repos/`, el CLI de la rama
  (`plugins/rein/bin/rein`) con una configuración declarada en la copia, entorno de pruebas del lab (`scripts/env.sh`,
  valores de prueba del propio benchmark).
* **Definición de «escape hasta certificación»** (fijada antes de mirar el resultado): un defecto que el gate de tarea no
  ve y que primero ve el gate completo del repo (la certificación dentro de REIN: el `repo full gate`). Se cuenta en tres
  granularidades, como X2: gate rojo, par (corrida, tarea) y par (corrida, repo). Para C se cuentan los 23 gates completos
  rojos observados; para N, esos mismos 23 más los gates rojos de tarea que N ya no ve.

## 2. La política actual (C): totales reconstruidos de X2

| | Valor |
| --- | --- |
| Corridas con log | 91 (oct 42, nov 40, dic 9) |
| Gates de tarea ejecutados | 487 (391 verdes, 96 rojos) |
| Minutos de gate, cola + ejecución, sin aciertos de caché | **1.210,5**: tarea 828,0 (test 781,4; lint/typecheck/build 46,6) + repo 382,6 (test 353,7; resto 28,9). Cola incluida: 82,3 |
| Con el código vigente (2.5.2: el falso positivo de `requirements.py` ya no fuerza la suite completa) | **934,8** (mediana por corrida 6,92 min) |
| Gates rojos de tarea | **96**: 5 lint/typecheck, 23 tests dirigidos (modo `run`), **68 con la suite completa** (3 también rojos en la Verification; 65 solo la suite completa los vio) |
| Gates rojos completos de repo (certificación) | **23** en 19 pares (corrida, repo): 22 de `test`, 1 de `build`; api 20, storefront-v2 2, app 1 |

Dónde se atrapó cada defecto en C:

| Punto | Gates rojos |
| --- | --- |
| Gate de tarea (lint/typecheck 5, tests dirigidos 23, suite completa 68) | 96 |
| Certificación (gate completo del repo, tras un gate de tarea que no vio nada) | 23 (19 pares corrida-repo) |
| Escapó más allá de certificación | **No observable**: los registros terminan en el gate del repo; la cola de integración y el CI no están en los datos |

Los 65 gates con la suite completa roja y la Verification verde, por repo: admin 36, api 27, intelligence-v2 1,
builder-v2 1. Por mes: oct 46, nov 19, dic 0 (dic: 9 corridas, ningún rojo de código). 22 de los 65 existían solo por el
falso positivo de `requirements.py` (api, 2.5.2 ya lo corrige); por eso se compara también contra C vigente.

**Aviso sobre el número «32» de ROUND-2 §G.2** («diferir todo dejó 32 escapes residuales»): no sale de la repetición de
X2. X2 da 65 gates / 44 pares (corrida, tarea) / 25 pares (corrida, repo). El 32 coincide con la línea `with extractable
ids: 32` que imprime `x2_escape.py` (escapes cuyo texto de fallo permite extraer archivos de test). No pude confirmar la
procedencia; conviene corregir la cifra en ROUND-2.

## 3. La política nueva (N): configuración declarada y supuestos

Derivada solo de la estructura de pruebas de cada repo (HEAD actual), sin mirar qué tests fallaron. Archivo:
`scripts/e3_replay.py` (`N_CONFIG`, `N_COST`).

```jsonc
// proxima-api  (flow.config.json, clave gate)
"gate": {
  "taskTest": "affected",
  "alwaysRun": ["uv run pytest -m architecture --noconftest -q -p no:cacheprovider <44 archivos con pytest.mark.architecture>"],
  "areas": {                        // una entrada por módulo <m> con tests/integration/<m>
    "src/modules/<m>/infrastructure/persistence/**": ["sh scripts/with_test_db.sh uv run pytest tests/integration/<m>"]
  }
}
// proxima-admin
"gate": { "taskTest": "affected", "alwaysRun": ["pnpm run test:architecture"] }   // sin areas: no hay tier de integración bajo Playwright
// intelligence-v2, builder-v2, app, pos, storefront-v2, engineering: nada declarado (no hay un tier propio)
```

Por qué esas listas y no otras:

* **api**: la marca `pytest.mark.architecture` («guarda pura de fuente/AST», 45 archivos) la introdujo el propio proyecto
  el 2026-11-29 (commit `139928ca2`), sin relación con REIN. Es lo más cercano a «los invariantes del repo» que existe sin
  elegirlos yo. El mapa de áreas solo se dispara por cambios de persistencia (paso 1c del plan de migración).
* **admin**: el 2026-11-28 (commit `cfb3f50d5`) el proyecto movió 38 specs de `src/app/**` a `checks/` y creó `pnpm run
  test:architecture` («guardas estáticas sin compilar Angular»). Es la lista de invariantes del propio proyecto.
* Esto **no** incluye varios specs transversales que sí fallaron (`native-controls-ceiling`, `design-system-ceiling`,
  `color-token-classes`, `contract-dto-ceiling`, `feature-tree-pilot`; en api, `test_error_contract`), porque el proyecto no
  los clasificó como estáticos. Una lista hecha a posteriori los incluiría; se mide aparte (cota «a posteriori», §4.3).

Supuestos (todos con su efecto probado en §4):

1. `taskTest: affected`: en un gate de tarea cuya selección dice «completa» (sin estrategia, sobre `affectedMax`) la suite
   no corre y la Verification de la tarea la sustituye (como `rein ship`). Donde la selección funciona (modo `run`) no cambia nada.
2. Los gates completos del repo (certificación) son idénticos en C y N: se conservan **todos** los observados, incluidas las
   repeticiones tras rondas de arreglos (conservador; X2 las quitaba en su hipótesis).
3. Costo de `alwaysRun` por gate de tarea ejecutado (pared, incluye el arranque del proceso): api **80 s** (el tier completo
   `-m architecture`: 199 tests, 1 corrida medida, 79,97 s de pytest) o **17 s** (un solo proceso pytest con una lista corta);
   admin **31 s** (3 corridas: 31,1; 31,0; 31,4 s). Medido en esta máquina con carga 8-17 (otras sesiones); no hay medición en
   reposo.
4. Costo de un área disparada: segundos de `tests/integration/<m>` del lab en la base (serie, `l2/integ/base.xml`).
5. Qué cambia en un gate: «cambios del gate» = archivos que la tarea tocó (`touched` del estado de Ship).
6. El precio de un escape que N manda a certificación es el de X2 (reparación + gate dirigido + repetición de certificación;
   cuatro escenarios).
7. La Verification se ejecuta igual en C y N; su tiempo no está en ningún log (hallazgo de R2) y se excluye de ambas.
8. El tier de arquitectura/estático **existía** en el momento de cada corrida. No es cierto (api: antes del 29-nov no había
   marca; admin: antes del 28-nov esos specs corrían dentro de `ng test`). Es el supuesto de «un proyecto que lo declara
   hoy» y favorece a N.

## 4. Repetición de las 91 corridas

Tabla por defecto: `out/e3_per_defect.csv` (119 filas: 96 gates rojos de tarea + 23 rojos de repo; columnas C_obs, C_252,
N, razón). Tabla por corrida: `out/e3_per_run.csv` (91 filas). Todo en `out/e3_summary.json`.

### 4.1 Dónde atrapa cada política los 68 gates rojos con la suite completa

Los 28 restantes de los 96 (lint, typecheck, tests dirigidos) corren igual en C y N.

| Resultado para N | Gates | Qué son |
| --- | --- | --- |
| Atrapado en el gate de tarea | **13** | 3 por la Verification de la misma pasada; **8 por `alwaysRun` de admin** (`track-identity-ceiling`, `file-size-ceiling`, `component-size-ceiling`, `contract-drift`, `one-service-per-endpoint`, `page-heading`, `track-by-identity`); **2 por `alwaysRun` de api** (`test_migrations_do_not_lock_live_tables`) |
| Llega a certificación, nombre conocido y fuera de `alwaysRun`/`areas` | **21** | 6 reglas transversales no clasificadas como estáticas por el proyecto; 8 fallos de entorno/tiempo; 4 regresiones colaterales de dominio; 3 fallos heredados de la base |
| Llega a certificación, **nombre desconocido** (contado contra N) | **34** | los logs no dicen qué falló |

Los 34 desconocidos son el conteo separado que pedía el encargo: 21 pares (corrida, tarea), 13 pares (corrida, repo);
admin 17, api 17; 29 de octubre y 5 de noviembre; 17 de ellos son gates que en 2.5.2 correrían tests dirigidos y no la suite
completa (falso positivo de `requirements.py`), con lo que su destino depende además de la selección.

### 4.2 Escapes hasta certificación

| Granularidad | C (23 / 19 observados) | C vigente, desconocidos como atrapados | C vigente, desconocidos como escape | **N conservador** | N mejor caso (sin los 34) | N − C |
| --- | --- | --- | --- | --- | --- | --- |
| Gates rojos | 23 | 23 | 45 | **78** | **44** | +55 / +21 |
| Pares (corrida, repo) | 19 | 19 | 21 | **39** | **32** | +20 / +13 |
| Origen en gates de tarea (solo N) | – | – | – | 55 gates, 34 pares corrida-tarea, 22 pares corrida-repo (19 sin el falso positivo) | – | – |

N por repo (gates que llegan a certificación): api 25, admin 28, intelligence-v2 1, builder-v2 1.

Solo 3 de los 25 pares (corrida, repo) con una suite completa roja en C quedan completamente atrapados por N en el gate de tarea.

### 4.3 Cotas

| Supuesto sobre la lista de invariantes | Gates que llegan a certificación (de 65) | Pares (corrida, repo) de N frente a 19 de C |
| --- | --- | --- |
| Estructural (la configuración de §3) | 21 conocidos + 34 desconocidos = 55 | 39 |
| A posteriori: `alwaysRun` incluye **todo** test de regla transversal que falló; desconocidos contados contra N | 49 | – |
| A posteriori + desconocidos supuestos atrapados (la cota más favorable posible) | **15** (8 entorno, 4 colateral, 3 heredado) | **28** (23 si se descartan entorno y heredado como no-defectos) |

No existe una lectura de los datos en la que N iguale a C en este criterio.

### 4.4 Minutos de gate

Suma sobre las 91 corridas, minutos (cola + ejecución, sin caché). «Antes de escapes» = solo lo que ejecutan los gates;
«con escapes» suma el precio de reparar lo que N manda a certificación (escenarios de X2).

| Variante de N | C registrado | C vigente (2.5.2) | N antes de escapes | `alwaysRun` | `areas` | Suite completa quitada | Neto vs C vigente con escapes (optimista / central / pesimista) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Primaria: api 80 s, admin 31 s, áreas | 1.210,5 | 934,8 | **1.165,9** | 409,6 | 135,0 (54 disparos) | 313,5 | −264,8 / −440,3 / −745,7 |
| Estrecha: api 17 s, admin 31 s, áreas | 1.210,5 | 934,8 | **902,4** | 146,0 | 135,0 | 313,5 | −1,3 / −176,7 / −482,2 |
| Primaria sin `areas` | 1.210,5 | 934,8 | 1.030,9 | 409,6 | 0 | 313,5 | −129,8 / −305,3 / −610,7 |
| Cota inferior (`alwaysRun` y `areas` gratis) | 1.210,5 | 934,8 | **621,3** | 0 | 0 | 313,5 | +279,8 / +104,3 / −201,1 |

Precios de los 55 gates que N manda a certificación: optimista 33,7 min, central 209,2, pesimista 514,6, estrés (p90 en todo)
2.108,8 (cálculo de X2, sin cambios).

Lectura honesta:

* La suite completa quitada de los gates de tarea (313,5 min) es **menos de la mitad** de lo que X2 contaba (604 min):
  los otros ~290 min son el falso positivo de `requirements.py`, que 2.5.2 ya corrige sin cambiar la política.
* Contra el código vigente, el ahorro bruto de N (313,5 min) lo consume `alwaysRun` (146-410 min) y `areas` (135 min) antes de
  pagar un solo escape.
* Por repo (primaria): api quita 177,5 min de suite completa en 33 gates y añade 334,7 min de `alwaysRun` en 251 gates;
  admin quita 108,7 min en 139 gates y añade 74,9 min. La suite completa de admin cuesta 41,6 s de mediana; `test:architecture`
  cuesta 31 s: casi nada que ahorrar, con 28 gates que dejarían de ver.
* Variantes por repo (`out/e3_summary.json`, `variants`): diferir solo en admin da 901,1 min antes de escapes (−34 frente a
  934,8) pero 28 gates a certificación; diferir solo en api (estrecha) da 963,4 (+29).

Los costos de `alwaysRun` y `areas` son medidos o tomados del lab (§3, supuestos 3 y 4), pero con carga de máquina alta; los
signos de las celdas cercanas a cero (estrecha, optimista) no son fiables. Los de las celdas lejos de cero sí.

## 5. Cabeceras del benchmark (validaciones 1b, 1c y 2 del plan de migración)

El plan está en `/private/tmp/claude-501/s/216109119386/scratchpad/d/b_MIGRATION-PLAN.md` (no en `_engineering/`). Corridas
hechas con el CLI de la rama y una configuración declarada en una copia (`repos/A`, `repos/B`, `repos/D`; las fuentes del
bench no se tocaron). Entorno: pruebas del lab, Postgres de pruebas del lab (puerto 5437), bases `proxima_test_e3_*`.

### 5.1 Validación 2 — `alwaysRun` en la cabeza de A antes de la recuperación (`2fd73c837`)

Invariante declarado: `tests/unit/core/test_datetime_query_params_are_normalised.py` (una guarda de convención del repo).

| Cabeza | Resultado del test | Tiempo de pared (3 corridas) |
| --- | --- | --- |
| base `6b2baa1c5` | 3 pasan | 21,5 s |
| **A pre-recuperación `2fd73c837`** | **1 falla**: `test_every_datetime_query_param_is_normalised_or_documented` | 29,9 / 20,9 / 21,0 s (pytest informa 0,35-0,57 s) |
| A final `101db63a9` | 3 pasan | 16,3 s |

`rein gate . --only alwaysRun --json` con esa configuración: **exit 1, rojo, ranura `alwaysRun#1`**, 23 s de pared
(`out/v2_A_gate.json`). El defecto se atrapa.

**El criterio «añade menos de 10 s» NO se cumple en esta máquina**: 17-21 s de pared por un proceso pytest, de los cuales
~15 s son CPU de usuario al importar la aplicación (`tests/conftest.py`), no los 0,3 s de test. Carga de máquina 9-17, sin
medición en reposo. Es un costo fijo por proceso pytest: una lista de invariantes debe ir en **un solo comando** y aun así
cuesta ese arranque en cada gate. El tier `-m architecture` completo (el que usa mi configuración de §3) tarda ~80 s.

Aviso adicional: `sh scripts/static_guards.sh` (el comando que el repo ofrece para ese tier) **sale con error en mi clon de
HEAD** (`no test marked architecture was collected from` 21 archivos); usé `pytest -m architecture` directo con las variables
de entorno del lab. No investigué si es un defecto del repo o de mi entorno.

### 5.2 Validación 1c — integración de las áreas tocadas en la cabeza de B (`8665438`)

B cambió persistencia de commerce y de pos (`models.py`, `repositories.py`; `migrations/versions/com10_cash_unification.py`),
no de invoicing.

| Medición | Resultado |
| --- | --- |
| Base (junit del lab): `tests/integration/{commerce,invoicing,pos}` | 1.407 tests, **29 fallan** (conocidos, entorno) |
| **B pre-recuperación (esta corrida)** | 1.407 tests, **62 fallan: 33 nuevos** respecto de la base; el mismo conjunto exacto que en la cabeza final de B del lab (62 / 33) |
| Nuevos por archivo | `commerce/test_cash_closing_certificate_pdf` 16, `commerce/test_cash_closing_certificate` 9, `commerce/test_postsale_cancel_and_attempts` 6, `invoicing/test_credit_note_closes_order` 2 |
| Con el mapa **estructural** (disparo por persistencia → commerce y pos) | atrapa **31 de 33** (los 2 de invoicing no se disparan: invoicing no cambió su persistencia) |
| Con el mapa que usó el lab (commerce + invoicing + pos a mano) | atrapa los 33 |
| `rein gate --tier task --base 6b2baa1c5` con `gate.areas` declarado | casó `commerce/...persistence/**` (models.py, repositories.py) y `pos/...persistence/**` (repositories.py); `invoicing` no se disparó; **rojo, `areas:src/modules/commerce/infrastructure/persistence/**#1`**, 85 s con una sola área corta (`out/v1c_B_rein_gate.json`) |

**Costo: no queda «por debajo de una suite unitaria».** Las tres carpetas, en serie: 887 s de pared (854 s de test) en esta
máquina cargada; el lab midió 548-560 s sobre la base y la cabeza final. La suite unitaria de certificación son 528-549 s
(CI, 4 workers). Solo commerce + pos (lo que dispara el mapa estructural): 553 s de test (356 s en la base del lab). El
cociente depende de la carga y del paralelismo (el lab corrió serie); con estos datos va de ~1,0 a ~1,6 suites. El conteo
de «33 nuevos» sí es firme: reproducido dos veces (lab y aquí) con el mismo conjunto.

### 5.3 Validación 1b — D después de su ronda de arreglos (`d58ef3844`)

| Cabeza | Los dos tests | Selección estática de REIN (`affected._pytest_targets`) |
| --- | --- | --- |
| antes de la auditoría `956d0b766` | 16 pasan | 41 archivos cambiados → 19 tests; ninguno de los dos |
| **después de la auditoría `d58ef3844`** | **2 fallan** (`test_cancelling_releases_every_reservation_and_cancels_linked_transfers`, `test_cancelling_an_order_refreshes_the_storefront_after_committing`) | 43 archivos cambiados → 21 tests; **ninguno de los dos** |

Esas dos regresiones no las atrapa ni la selección estática, ni `alwaysRun` (los tests no llevan la marca de arquitectura),
ni el mapa de áreas por persistencia: el arreglo de la auditoría sí tocó la persistencia de commerce (`repositories.py`) y habría disparado `tests/integration/commerce`, pero los dos tests rotos son unitarios (`tests/unit/commerce/`) y el cambio que los rompe está en `commerce/application/use_cases.py`. **Solo las ve
la suite unitaria completa.** Con el orden de G.3 (gate de unidad → auditoría → certificación) esa suite corre *después* de la
ronda de arreglos, así que las atrapa antes de declarar el candidato: `1b` queda satisfecha por el orden, no por una regla de
verificación nueva.

La suite unitaria completa sobre `d58ef3844` (`pytest tests/unit -n 4 --dist loadfile`, sin cobertura): **5 fallan, 20.240
pasan, 19 se saltan**. Los 5 son los 3 fallos conocidos de la base del t3 (`test_manual_order_dispatch_guide[credit]`,
`test_dunning_states::test_case_15…`, `test_ops_guardrails::test_toda_conexion_lleva_corte_de_consulta`, según `tasks/t3/meta.json`)
más **las 2 regresiones de D**. Costo: 754 s de pytest, 778 s de pared, con carga de máquina 18-23 (la certificación del lab,
a 4 workers y menos carga: 461-681 s). Es decir, el costo de «una suite completa tras la ronda de arreglos» es real y se paga
una vez por ronda; G.3 lo paga una sola vez porque certifica después de auditar.

## 6. Veredicto, con los números

| Pregunta | Respuesta |
| --- | --- |
| Escapes hasta certificación ≤ los de la política actual | **No.** 78 (44 mejor caso) frente a 23 gates; 39 (32) frente a 19 pares. Con la lista más favorable posible: 28 frente a 19 pares |
| Minutos de gate menores | **Solo con supuestos de costo bajos.** Frente a lo registrado: −3,7 % (primaria), −25,4 % (estrecha), −48,7 % (gratis). Frente al código vigente (934,8): +24,7 %, −3,5 %, −33,5 %; solo la cota gratis gana de forma clara; con los escapes pagados, frente al código vigente ninguna variante medida gana (frente a lo registrado gana solo la estrecha: +274 / +99 min optimista / central) |
| Criterio completo | **FAIL** |

Lo que el resultado permite decir, y lo que no:

* Permite decir que el defecto por omisión de ROUND-2 §G.2 («diferir, con `alwaysRun` y áreas») **no puede adoptarse** como
  cambio de defecto con esta evidencia: en las 91 corridas habría movido 55 gates rojos (21 pares corrida-tarea más los
  desconocidos) de un gate de 1-3 minutos a la certificación, donde cuestan una reparación y una repetición de certificación.
* Permite decir que la parte «un invariante declarado y un mapa de áreas atrapan defectos reales» **sí está probada** en el
  benchmark (A, B) y en 10 de los 31 gates con nombre.
* No permite decir que N pierde en seguridad *final*: C y N comparten el mismo gate completo de certificación, y no hay
  datos posteriores. «Escapes hasta certificación» mide trabajo movido más tarde, no defectos entregados.
* No permite decir cuántos de los 34 gates sin nombre eran defectos reales. Los 31 con nombre sugieren que no todos: 11 de
  ellos (35 %) son fallos de entorno/tiempo o heredados de la base. Es una observación sobre los 31, no una extrapolación a
  los 34.

Qué condiciones harían falta para volver a medir E3 con una posibilidad real de PASS: registrar los tests que fallan en cada
gate (hoy no se guardan), confirmar el tiempo de `alwaysRun` en una máquina en reposo, y comparar contra C vigente (2.5.2),
no contra los logs de octubre.

## 7. Límites de la evidencia

1. **Un producto, un dueño, 91 corridas.** Diciembre son 9 corridas sin ningún rojo de código; no aporta información sobre N.
2. **Los logs no guardan qué test falló.** 34 de los 65 gates con la suite completa roja no tienen nombre; 31 sí, y solo del
   último intento de cada tarea (`last_failure`). Cuenta contra N por instrucción; la cota sin ellos está en §4.2-4.3.
3. **Una clasificación de «defecto» por gate, no por identidad del fallo.** Fallos de entorno (8) y heredados de la base (3)
   también fallarían en certificación y se cuentan como escapes de N; en C costaron un gate rojo.
4. **El tier de invariantes se toma de HEAD.** No existía en el momento de las corridas (§3, supuesto 8); favorece a N.
5. **Costos de `alwaysRun` medidos en una máquina cargada** (carga 8-17), una sola corrida del tier de api (80 s), tres de admin
   (31 s) y tres del test de A (17-30 s). Los costos de `areas` son los tiempos serie de la base del lab (no hay paralelismo);
   en la cabeza de B las mismas carpetas tardaron ~1,5 veces más que en el lab.
6. **Gate vigente no repetido.** C vigente (2.5.2) se modela como X2 (misma selección, falso positivo corregido); no se
   re-ejecutó REIN sobre las 91 corridas (las selecciones de tests de aquellos días no se guardan).
7. **Los 22 gates del falso positivo de `requirements.py`** corren tests dirigidos tanto en C vigente como en N: su destino es
   el mismo en ambos, pero se cuentan contra N (conservador). Sin ellos: 33 gates y 19 pares corrida-repo de N llegan a
   certificación (`esc_counts.task_level_only`).
8. **Los 23 rojos de repo** se tratan iguales en C y N (la certificación es el mismo gate); no se pudo saber si algún
   invariante de N los habría visto antes (no hay nombres).
9. **Un solo candidato por cabeza del benchmark y una sola corrida de cada medición** (n = 1); el conteo de 33 de B es
   reproducido, el tiempo no.
10. **`sh scripts/static_guards.sh` falla en el clon de HEAD** (§5.1): el comando que el repo ofrece para el tier de arquitectura
    no se pudo usar tal cual.
11. El comando `rein gate --help` **ejecuta un gate** en el directorio actual en vez de mostrar ayuda (lo corrí por error en el
    worktree de REIN; lo detuve a los pocos segundos y no dejó cambios, `git status` limpio). Hallazgo menor sobre la CLI.

## 8. Cómo reproducir

```
cd /private/tmp/claude-501/s/216109119386/scratchpad/e3
python3 -B scripts/x2lib/x2.py && (cd scripts/x2lib && python3 -B x2_escape.py && python3 -B x2_final.py)   # X2 sin cambios, datos en data/
python3 -B scripts/e3_replay.py        # política N sobre las 91 corridas -> out/e3_per_defect.csv, e3_per_run.csv, e3_summary.json
python3 -B scripts/e3_tables.py        # tablas dinámicas -> out/e3_tables.txt
scripts/v2_alwaysrun_A.sh              # validación 2 (A); usa repos/A
scripts/v1c_B.sh && python3 scripts/v1c_analyze.py   # 1c: 3 carpetas de integración sobre B (≈15 min)
scripts/v1c_rein_gate_B.sh             # 1c con el CLI y gate.areas declarado
scripts/v1b_D.sh; scripts/v1b_D_full.sh # 1b: los dos tests de D y la suite unitaria completa
```

Requisitos: `uv`, Python 3.12 (uv), Docker con el Postgres de pruebas del lab en el puerto 5437, `node`/`pnpm` para
`pnpm run test:architecture` en `repos/admin-head` (con `node_modules` copiado). Los clones en `repos/` salen de los clones
del bench con `git clone --no-hardlinks`; los datos de entrada de la parte de 91 corridas están copiados en `data/`.

Archivos:

| Ruta | Contenido |
| --- | --- |
| `out/e3_per_defect.csv` | 119 filas: cada gate rojo con su punto de captura en C observado, C vigente y N, y la razón |
| `out/e3_per_run.csv` | 91 filas: minutos de C observado, C vigente y N por corrida, y rojos por tipo |
| `out/e3_summary.json` | todos los conteos y minutos, variantes por repo |
| `out/e3_tables.txt` | tablas dinámicas usadas arriba |
| `out/v2_A_gate.json`, `out/v2_A_base_final.txt` | validación 2 |
| `out/v1c_B_pre.xml/.log/.summary`, `out/v1c_result.json`, `out/v1c_dir_seconds.json`, `out/v1c_B_rein_gate.json` | validación 1c |
| `out/v1b_D.txt`, `out/v1b_D_full.*` | validación 1b |
| `out/api_integration_dir_seconds.json` | segundos por carpeta de integración (base del lab) |
