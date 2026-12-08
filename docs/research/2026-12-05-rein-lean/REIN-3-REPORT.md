# REIN 3.0 — Informe final

Fecha: 2026-12-06. Rama: `feat/rein-3` (en remoto; sin merge a `main`, sin release). Versión: `3.0.0.dev0`.
Bases de comparación: REIN 2.5.2 = `6a90aa8` (sigue operativo e intacto en el checkout principal) y
REIN Lean = `29f6876` (`feat/rein-lean`, conservada). Commit final: ver `git log -1` de la rama.

## 1. Veredicto honesto

- La simplificación arquitectónica **se materializó** (§3): menos mecanismos, menos comandos, menos claves, una
  sola fuente de verdad por responsabilidad, runtime −22 % frente a 2.5.2 y −30 % frente a Lean.
- Los **tres P0 están corregidos** con pruebas de regresión (`tests/test_p0.py`, 66 pruebas) y sus 19
  instancias originales reproducidas fallan cerrado.
- **E4 no llega a PASS: queda en PARTIAL** (§5). Los cuatro stacks completan el flujo sin configuración y todos
  los controles negativos cierran con runners reales; lo impide un límite declarado (H01: un runner que REIN no
  reconoce y que imprime algo sin ejecutar tests cuenta como ejecutado). REIN 3.0 **no debe presentarse como
  universal** mientras ese límite exista.
- La auditoría independiente pidió cambios dos veces (§6). Tras la segunda quedaron tres hallazgos: dos
  corregidos y verificados con su reproducción; el tercero (B01) queda como **límite declarado y visible**, no
  como corrección. **Esas últimas correcciones no tienen una tercera auditoría independiente**: las cubren sus
  pruebas, sus reproducciones y la suite completa.
- Las pruebas reales de Quick/Ship contra Orca se hicieron sobre el candidato anterior a las correcciones del
  driver; **las correcciones D1–D10 del driver no se han vuelto a ejecutar contra Orca real** (solo con la suite).

## 2. Arquitectura resultante

Tres componentes, con la frontera probada por `tests/test_core_boundary.py` (AST + subproceso):

1. **Contrato y skills**: `ENTRY.md` (espejado en `AGENTS.md`) y cinco skills: `rein-plan`, `rein-audit`,
   `rein-discover`, `rein-quick`, `rein-ship`.
2. **Núcleo determinista** (funciona sin Orca ni proveedor de IA): `rein context`, `rein plan`, `rein gate`,
   `rein review`, `rein status`, `rein env`.
3. **Driver Orca opcional**: `rein quick`, `rein ship`, `rein answer`, `rein watch`, `rein done`,
   `rein accept-outside`.

Fuentes de verdad únicas: lista de checks requeridos (`gate_run.requirements`, usada por gate y status);
regla de riesgo (`lib/risk.py`, usada por status, plan, Quick y Ship); decisión de "aprobado"
(`gate.check_review`); claves de configuración (`lib/config_keys.py`); rama de integración y base
(`gate.change_base`); invocación de git (`lib/gitcmd.py`).

Modelo de evidencia: por check y por árbol; identidad del árbol tomada antes y después de la corrida (si
cambia, la corrida no es evidencia de ningún árbol); sin caché de resultados; un solo log; política leída del
commit base (el cambio no escribe su propia política); el certificador se consulta por commit, nunca se asume.

## 3. Métricas antes/después

| | 2.5.2 (`6a90aa8`) | Lean (`29f6876`) | 3.0 |
|---|---|---|---|
| Runtime (`lib/*.py` + `bin/rein`), líneas | 24.101 | 26.815 | **18.690** |
| Módulos en `lib/` | 42 | 47 | 35 |
| Comandos | 27 | 28 | 12 |
| Claves de configuración | 52 | — | 38 |
| Skills | 7 | 7 | 5 |
| Pruebas, líneas / archivos | 35.993 / 124 | 41.378 / 139 | 31.205 / 113 |
| Documentación `.md` (sin `docs/research`), líneas | 5.309 | 5.594 | 5.149 |
| Suite completa | 2.623 pruebas, 4 fallos de entorno | 3.090, 4 fallos | 2.320 pruebas: 1 fallo en la corrida completa (una prueba que fijaba el comportamiento anterior a B02), ajustada y verde en re-ejecución dirigida; sin nueva corrida completa |

### Clasificación del inventario

| Mecanismo | Decisión | Qué quedó |
|---|---|---|
| `routing`, `impact`, `roles`, `discover-check` | REMOVE | El enrutado es juicio del agente (contrato), no código |
| `token_report`, `usage_report`, `run_events`, benchmarks, telemetría | REMOVE | Nada; no protegían ningún invariante |
| `serve`, `migrate_config`, modo manual, `done --native`, tolerancia a estados/formatos antiguos | REMOVE | Solo existen en 2.5.2 |
| Acoplamiento a OpenSpec y adaptador Angular | REMOVE | `plan.path` con `{change}`; `gate.affected` como plantilla de comando |
| `doctor`, `detect`, `tasks`, `plan-check`, `close`, `next`, `gate-log` | MERGE | `rein context` y `rein plan [--check] [--gate]` |
| `verify` (comando) | MERGE | `rein gate` es el único ejecutor; `verify.py` queda como ejecutor compartido |
| `gate` / `gate_run` / `verification_scope` / tiers | SIMPLIFY | Una lista de requisitos; dos niveles (`task` y completo) |
| `gate_cache` (caché de resultados, evidencia por corrida de ship) | REMOVE | Solo identidad de árbol e historial de duraciones |
| `gate_log`, mecanismos de estado y cierre | SIMPLIFY | Un log; `rein status` de solo lectura |
| `review_required` + reglas de riesgo dispersas | MERGE | `lib/risk.py` |
| `integrationReady` | REPLACE | `gate.certifier {command, covers}`, consultado por commit |
| Lectores de configuración por clave | REPLACE | `config_keys`: clave retirada o desconocida = error (126) |
| `lanes`, `worker_leases`, tope por host | MERGE | Un limitador: `ship.maxConcurrentWorkers`, una tarea por repo |
| Esperas de admisión y reutilización de verificación | REMOVE | Un timeout de cola es un check bloqueado que decide el dueño |
| `startup_dialog`, `launch_profile`, reenvío de brief | REMOVE | Acuse de brief a los 2 min → decisión esperar/reintentar |
| Re-ejecución de pre-commit en el guard | REMOVE | La certificación ya corre lint y tests; se mantiene commit-msg |
| Protección de `flow.config.json`, escrituras fuera del worktree, frenos de cuota, recuperación, `failure_triage` | KEEP | Protegen garantías de Quick/Ship |
| Enrutado de modelos (`ship.models.*`, `requireReportedModel`) | KEEP | Hace cumplir los modelos autorizados por el proyecto |
| `gate_execution` (`REIN_EXEC_*`) | KEEP | Contrato con el motor de ejecución del proyecto |

Complejidad que permanece y por qué: el driver sigue siendo ~52 % del runtime (`ship.py` ≈ 3.000 líneas,
`ship_decide.py` ≈ 1.500). Es la máquina de estados de recuperación, decisiones del dueño y guardas; se
recortó lo que eran caminos alternativos, no se reescribió. La duplicación Quick/Ship solo se unificó donde el
código era idéntico. Separar núcleo y driver en paquetes distintos no se hizo: la frontera se hace cumplir por
prueba, sin paquetes nuevos.

## 4. Los tres P0

| P0 | Corrección | Evidencia |
|---|---|---|
| P0-1 certificación parcial aceptada como completa | Evidencia por check; un subconjunto verde nunca limpia un check rojo o ausente; `Verification` del plan (comandos) entra en el gate completo; multi-repo: el más débil gana | `test_p0.py` 1a–1g; scripts `p01_*` |
| P0-2 evidencia ligada a un árbol no probado | Identidad antes/después; cubre submódulos, symlinks externos, archivos `skip-worktree` y archivos versionados bajo `.rein/`; sin caché | `test_p0.py` 2a–2h, C6; scripts `p02_*` |
| P0-3 bypass de la política de riesgo | Una regla; rutas de riesgo por clase + globs del proyecto + `Risk` del plan (unión de base y cabeza); política desde el commit base; cualquier cambio a `flow.config.json` exige revisión; `rein done` exige resultado de auditoría | `test_p0.py` 3a–3e, C1–C5, C13; `test_driver_trust.py` |

## 5. Experimentos

**E4 (portabilidad, sin configuración)** — dos rondas completas, por un evaluador que no escribió REIN.
Ronda 1 sobre `7e69895`: FAIL (5 aperturas, G01–G05). Ronda 2 sobre `e88c907`: **PARTIAL**.

| Sujeto | Flujo positivo | Controles negativos N1–N10 |
|---|---|---|
| Rust (clon de MOTIVE Connect) | status 0 | cierran |
| Python (`unittest`) | status 0 (antes 126) | cierran |
| Node (`node --test`) | status 0 | cierran |
| Go (vía `mise`; requiere `go` en el PATH) | status 0 | cierran |

Abierto: H01 (límite declarado, ver §7); H02 corregido después de la ronda (binario fuera del PATH ya no figura
como verificado; sin re-ejecutar E4); H03, H04 menores. No ejecutado: pytest, TypeScript, certificador real.
Detalle: `experiments/E4-3.0-RESULTS.md` y `E4-3.0-RESULTS-2.md`.

**E3**: se mantiene el resultado negativo; ningún valor por defecto difiere la suite completa.
**E1/E2**: no ejecutados.

**Quick y Ship reales contra Orca** (repos canario nuevos, sobre `7e69895`): camino feliz de Quick y de Ship
(2 tareas, gates, auditoría, `done`), auditoría obligatoria en ruta de riesgo, decisiones del dueño y
recuperación tras matar el driver: PASS. Cancelación: parcial (no había comando; añadido después). Los
defectos encontrados (evidencia de `quick done` no aceptada por `status`, briefs con `rein` sin ruta
absoluta, `status --change` sin estado de entrega, `Verification` no arrancable descartada, brief no
entregado detectado tarde) se corrigieron en la ronda del driver, **sin nueva corrida real**.
Detalle: `experiments/E2E-3.0-RESULTS.md`.

**PROXIMA Engineering** (todo en clones; ningún proyecto real tocado): rama local `rein-3-contract` que acepta
episodios de esquema 1 y 3 en la cola; tres repos migrados en clon; un gate real (lint + suite completa) en
verde; controles negativos del episodio rechazados. Contrato: `experiments/PROXIMA-CONTRACT.md`.
Pendiente tras esa prueba: el certificador ahora recibe `--head <sha>` y debe devolverlo; el hook de la cola
aún no lo hace en la rama de contrato.

## 6. Auditorías independientes

| Ronda | Alcance | Resultado |
|---|---|---|
| 1 | Candidato completo `7e69895` | CHANGES_REQUESTED: 9 bloqueantes, 11 importantes. Los 19 casos originales cerrados; vías nuevas en los tres P0 y en el driver (auto-aprobación en Quick; un worker podía responder decisiones del dueño, también en 2.5.2) |
| 2 | Diff de correcciones `7e69895..e88c907` | CHANGES_REQUESTED: 17 de 20 cerrados, A12/A13 aceptados como límites documentados; nuevos B01, B02 (bloqueantes), B03 (importante) |
| — | Tras la ronda 2 | B02 y B03 corregidos y verificados con la reproducción del auditor. B01 declarado como límite (§7). Sin tercera auditoría |

Informes: `experiments/AUDIT-3.0-1.md`, `AUDIT-3.0-2.md`.

## 7. Límites reales

- **Runner no reconocido** (H01/A13): un comando de test que sale 0 con salida no vacía de un runner que REIN
  no reconoce cuenta como ejecutado; `status` lo dice ("tests observed: unrecognised runner"). Reconocidos:
  cargo, pytest, unittest, `node --test`, jest/vitest, go.
- **Base = HEAD** (B01): en un repo sin remoto, un commit hecho directamente en la rama de integración es
  historia. Con árbol limpio `status` sale 126; con trabajo sin commitear encima juzga solo ese trabajo y lo
  dice (`base.isHead`). El auditor lo calificó de bloqueante; se dejó como límite visible porque endurecerlo
  rompe el uso local de una sola rama.
- **Atestación local**: el log de gates es un archivo local (quien puede escribirlo puede falsificarlo);
  archivos ignorados por git, entorno del proceso, toolchains y servicios externos no forman parte de la
  identidad del árbol. Solo un certificador es autoridad.
- **El driver no es un sandbox**: un worker corre como el mismo usuario del sistema; el estado del driver vive
  fuera de los worktrees pero sigue siendo escribible por él.
- **Sin corrida real posterior a las correcciones del driver**; `--cancel` contra un driver vivo y la
  reanudación de un estado cancelado no están probados.
- **Sin configuración deja de bastar** en un repo sin remoto con varias ramas: 126 hasta declarar
  `gate.integrationBranch` en la base o pasar `--base <sha>`.
- Vocabulario de riesgo: quedan fuera nombres como `admin`, `models`, `webhooks` y homoglifos.
- Código muerto conocido sin retirar: `plan.close_task`, `gate_log.ship_state_path`.

## 8. Migración y vuelta atrás

`docs/migration-3.0.md`: configuración antigua → nueva, comandos retirados y su reemplazo, formato de plan,
evidencia y revisión, driver, PROXIMA Engineering y vuelta a 2.5.2. Ningún proyecto activo se migró; la
instalación estable no se tocó. Volver atrás es no adoptar: 2.5.2 sigue en `main` y fijada en PROXIMA.

## 9. Condiciones de término

| Condición | Estado |
|---|---|
| Arquitectura simplificada; duplicados consolidados | Cumplida |
| P0 corregidos con regresiones | Cumplida |
| Portabilidad validada | **Parcial** (E4 PARTIAL) |
| Contrato con PROXIMA Engineering comprobado | Cumplida en clones; falta `--head` en el hook |
| Garantías de Quick/Ship | Probadas en real antes de las correcciones; después solo por suite |
| Documentación y configuración | Cumplida |
| Suite final | 2.320 pruebas: 1 fallo en la corrida completa (una prueba que fijaba el comportamiento anterior a B02), ajustada y verde en re-ejecución dirigida; sin nueva corrida completa |
| Auditoría independiente del candidato completo | Hecha (ronda 1) |
| Correcciones re-verificadas y re-revisadas | Ronda 2 hecha; las últimas tres, sin re-revisión |
| Guía de migración y rollback | Cumplida |
| Commit y push | Cumplida |
