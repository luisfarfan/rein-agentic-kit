# REIN

[English](README.md) | **Español**

**De una petición de código a un cambio que puedes verificar.**

REIN ofrece a **Claude Code y Codex** un método compartido para inspeccionar un
cambio, planificar cuando hace falta, comprobar el resultado y obtener una
revisión independiente. El trabajo permanece en tu sesión actual por defecto;
**Orca** ejecuta workers delegados cuando la coordinación aporta valor.

[![CI](https://github.com/luisfarfan/rein-agentic-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/luisfarfan/rein-agentic-kit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)
[![Runtime dependencies](https://img.shields.io/badge/runtime%20deps-none-success.svg)](pyproject.toml)

[Ver un ejemplo](#una-petición-tres-decisiones-de-ingeniería-distintas) ·
[Probar una comprobación](#prueba-tres-controles-sin-iniciar-un-agente) ·
[Empezar](#empezar) · [Referencia](docs/reference.md)

```mermaid
flowchart TB
    task["Tu petición"] --> inspect["Inspeccionar código<br/>y pruebas"]
    inspect --> native["Sesión actual<br/>por defecto"]
    inspect -->|"conviene delegar"| workers["Workers en Orca<br/>Quick / Ship"]
    native --> verify["Pruebas + evidencia<br/>revisión cuando se requiere"]
    workers --> verify
    classDef entry fill:#e0e7ff,stroke:#6366f1,color:#1e1b4b
    classDef local fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef delegated fill:#fef3c7,stroke:#d97706,color:#78350f
    class task,inspect entry
    class native,verify local
    class workers delegated
```

**Empieza por el código. Añade el proceso que el cambio necesita.** Discover
resuelve preguntas que pueden cambiar la solución. Plan organiza requisitos y
dependencias. Audit incorpora un revisor independiente para cambios sensibles.
Quick y Ship permiten delegar explícitamente mediante Orca.

**Estructura Mínima Efectiva.** *Máxima autonomía del agente. Mínimo proceso
impuesto. Garantías verificables.* REIN da al agente objetivos, criterios de
aceptación e invariantes en lugar de guiones de razonamiento; un paso sólo se
mantiene si aporta una garantía o un valor medido, y la planificación, delegación
y gestión de contexto del propio proveedor van primero (Native First). Lo que no
debe depender del juicio sigue siendo determinista: gates, evidencia ligada al
árbol, revisión independiente de cambios sensibles, aislamiento por worktree y
frenos de cuota. Una comprobación que ya pasó sobre el mismo árbol se reutiliza,
no se repite. Ver [la decisión 3.3](docs/decisions.md#33--minimum-effective-structure).

## Qué cambia en la práctica

| Problema a resolver | Qué aporta REIN | Qué puedes inspeccionar |
| --- | --- | --- |
| Una petición oculta comportamiento existente o impacto en consumidores | Inspeccionar código, pruebas, productores y consumidores antes de elegir la solución | Hallazgos, incertidumbres y un cambio delimitado |
| Es difícil definir cuándo está terminado | Tareas con criterios de aceptación, dependencias, repositorio y comando de verificación | Un plan con una comprobación para cada tarea |
| Una comprobación falló o nunca llegó a ejecutarse | Gates deterministas que distinguen éxito, fallo y problemas de entorno | Códigos de salida, salida de comandos y registros de los gates |
| Una aprobación es anterior a las últimas ediciones | Veredictos vinculados a hashes de los archivos revisados | La aprobación pierde vigencia al cambiar esos archivos |
| El trabajo delegado necesita coordinación | Dependencias, estado guardado, reintentos acotados y decisiones del usuario | Ejecuciones recuperables en Orca y preguntas pendientes visibles |

## Una petición, tres decisiones de ingeniería distintas

> **«Agrega soporte para EUR».**

La misma petición necesita trabajo distinto según el código. En la
[evaluación de la política de entrada](docs/research/2026-11-01-entry/RESULTS.md)
registrada en este repositorio, sesiones con la guía de REIN inspeccionaron tres
fixtures de desarrollo:

| Qué encontró la inspección | Qué hizo la sesión | Por qué importa |
| --- | --- | --- |
| EUR ya funcionaba; la configuración lo deshabilitaba | Cambió la configuración y añadió una prueba de regresión persistente | Reutilizó una capacidad existente |
| El checkout llegaba a un ledger que solo almacenaba USD | Conservó EUR deshabilitado y añadió una protección; el soporte completo y la revisión independiente quedaron pendientes | Expuso una invariante monetaria antes de afirmar que existía soporte |
| Faltaba el contrato del proveedor real | Probó el límite conocido y dejó el soporte real de EUR como UNKNOWN | Identificó la evidencia necesaria para continuar |

El informe incluye las comprobaciones de los fixtures y el trabajo pendiente.
El control nativo sencillo también completó su cambio; estos casos acotados
muestran comportamiento observado, sin establecer superioridad general frente
a una sesión sin esa guía.

## Prueba tres controles sin iniciar un agente

Desde este checkout, con Python 3.9 o superior, ejecuta:

```sh
python3 -m unittest -v \
  tests.test_gate_decision.DecideGateTestCase.test_nothing_ran_is_never_green \
  tests.test_gate_decision.DecideGateTestCase.test_uninvocable_test_is_setup_not_red \
  tests.test_gate.TestCheckReview.test_editing_a_reviewed_file_makes_the_approval_stale
```

**Resultado esperado: tres pruebas correctas.** Demuestran que un gate vacío no
puede pasar, que la ausencia de una herramienta se informa como problema de
entorno y que una edición invalida la aprobación del estado anterior. Usan
fixtures temporales y no requieren una llamada al modelo ni un worker de Orca.

## Cómo se mantiene vigente una revisión

```mermaid
flowchart TB
    reviewed["Un revisor independiente<br/>aprueba un estado del código"] --> current["Aprobación vigente"]
    current -->|"cambia un archivo revisado"| stale["Aprobación desactualizada"]
    stale -->|"revisar el nuevo estado"| reviewed
    classDef approved fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef changed fill:#fef3c7,stroke:#d97706,color:#78350f
    class reviewed,current approved
    class stale changed
```

El método requiere revisión para cambios en seguridad, permisos, dinero,
persistencia, concurrencia o contratos entre servicios. Un hallazgo bloqueante
necesita un defecto confirmado y evidencia. El revisor debe ser independiente
del implementador. La auditoría puede omitir defectos; la aprobación se limita
al estado y al alcance revisados.

## Qué ejecuta cada parte

| Parte | Responsabilidad |
| --- | --- |
| **Tu sesión de Claude Code o Codex** | Inspeccionar la tarea, razonar sobre el impacto, elegir las skills útiles y normalmente implementar en la sesión actual |
| **Skills de REIN** | Guiar investigación, planificación, límites de implementación, revisión y delegación |
| **CLI de REIN** | Resolver comandos, comprobar planes, ejecutar gates, validar vigencia de evidencia, registrar revisiones y coordinar trabajo delegado |
| **Orca, al delegar** | Ejecutar workers y gestionar sus worktrees, terminales, observaciones de cuentas y gates de decisión |

Discover explícito solo investiga. Plan muestra el borrador antes de escribir.
Quick delega un cambio pequeño cuando lo solicitas. Ship coordina un plan cuando
el paralelismo o la recuperación lo justifican. Answer y Watch devuelven las
decisiones a la sesión que inició el trabajo. [Detalle operativo](docs/reference.md).

## Cómo elegir la ejecución

Son opciones, no fases. Si el prompt ya trae hallazgos, decisiones y criterios, basta
una comprobación rápida antes de implementar.

| Usa | Cuándo |
| --- | --- |
| **Nativo** (por defecto) | Una sesión puede hacer el trabajo |
| **Nativo + delegación** | La sesión principal decide e integra; subagentes nativos con modelos más económicos hacen trabajo separable lo bastante grande para compensar la coordinación (no ahorró en [una prueba pequeña y no controlada](docs/research/2026-11-29-native-first/RESULTS.md)) |
| **Discover / Plan** | Una incógnita puede cambiar la solución / los requisitos o dependencias necesitan un plan comprobable |
| **Quick** | Quieres un worker aparte para un cambio pequeño |
| **Ship** | Las tareas paralelas, varios proveedores, la recuperación o el estado guardado compensan la coordinación |

**Modelos.** Indica el modelo en cada subagente. En Claude Code, si no lo indican la
llamada, la definición ni `CLAUDE_CODE_SUBAGENT_MODEL`, usa el de la sesión principal.
En Quick y Ship, [`ship.models`](docs/reference.md#model-policy) define las opciones
permitidas para implementar, escalar y auditar.

**Verificación.** El proyecto es dueño de sus pruebas, certificación, integración y
despliegue. `flow.config.json` define los comandos. Con un handoff
[`gate.certifier`](docs/reference.md#configuration) válido, Ship ejecuta la
comprobación de nivel de tarea y tu pipeline hace la completa. Sin él, el gate completo
corre localmente. Si falta evidencia, nunca se da por aprobado.

**Sesiones largas.** Cada turno relee todo el contexto y, por defecto, los modelos con
1M nativo compactan cerca de 967K tokens. Para otro tema, abre una sesión nueva, o baja
el límite con `/autocompact` de Claude Code.

## Empezar

### 1. Exponer las skills a tu agente

Para Claude Code, desde el marketplace:

```sh
claude plugin marketplace add luisfarfan/rein-agentic-kit
claude plugin install rein@rein-agentic-kit --scope project
```

Para actualizar esa instalación:

```sh
claude plugin marketplace update rein-agentic-kit
claude plugin update rein@rein-agentic-kit
```

También puedes cargar el plugin directamente desde un checkout local:

```sh
claude --plugin-dir /ruta/absoluta/rein/plugins/rein
```

Para Codex, este repositorio expone las mismas seis skills mediante
[`.agents/skills`](.agents/skills) y el manifiesto del plugin. Para usarlas en otro
proyecto, sigue la [guía de instalación local y proveedores](docs/native-providers.md).
Ambos proveedores comparten el mismo núcleo en `plugins/rein`, con las mismas
reglas de alcance, verificación y revisión independiente.

### 2. Adoptar la guía de entrada en el proyecto

Integra una sola copia de [`ENTRY.md`](plugins/rein/ENTRY.md) en el `AGENTS.md`
del proyecto, conservando sus instrucciones. Para Claude, añade `@AGENTS.md` al
`CLAUDE.md` vecino cuando sea necesario. Abre una sesión nueva en el checkout o
worktree correcto y describe la tarea normalmente.

**Instalar el plugin expone las skills; adoptar la guía habilita la orientación
compartida para las tareas habituales.** REIN no modifica esos archivos
automáticamente. La guía es una instrucción para el agente, cuyo cumplimiento
depende también del proveedor y del resto de instrucciones del proyecto.

Puedes invocar una capacidad directamente:

| Skill | Claude Code | Codex |
| --- | --- | --- |
| Investigar | `/rein:rein-discover` | `$rein:rein-discover` |
| Planificar | `/rein:rein-plan` | `$rein:rein-plan` |
| Delegar un cambio pequeño | `/rein:rein-quick` | `$rein:rein-quick` |
| Coordinar un plan y responder sus preguntas | `/rein:rein-ship` | `$rein:rein-ship` |
| Auditar | `/rein:rein-audit` | `$rein:rein-audit` |
| Instalar, actualizar o diagnosticar REIN | `/rein:rein-maintain` | `$rein:rein-maintain` |

La instalación independiente puede exponer nombres sin prefijo; consulta el
selector de skills si hay ambigüedad.

### 3. Instalar la CLI y, si vas a delegar, Orca

La CLI requiere **Python 3.9 o superior** y no tiene dependencias de ejecución. Un
plugin no puede poner `rein` en el PATH de una terminal; instala la CLI con un gestor:

```sh
brew install luisfarfan/tools/rein      # Homebrew (macOS Apple Silicon)
uv tool install rein-agentic-kit        # uv
pipx install rein-agentic-kit           # pipx
```

Para instalarla desde este checkout en un entorno aislado:

```sh
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/rein context .
```

También puedes ejecutar el código directamente:

```sh
python3 plugins/rein/bin/rein context .
```

Las herramientas de pruebas y construcción del proyecto se instalan por separado.

Quick y Ship necesitan **Orca**, su CLI y los repositorios registrados allí.
Ship no necesita un agente supervisor: `rein watch <cambio> --root <root>` espera sin
gastar turnos y las preguntas quedan pendientes hasta que respondas. Si la sesión se
reactiva sola depende del host: consulta la [supervisión](plugins/rein/SHIP-WATCH.md).
Ship se ejecuta dentro de un terminal de Orca; `rein ship <change> --detach` abre
ese terminal. Las comprobaciones locales, como `context`, `plan` y `gate`, pueden
usarse sin Orca.

## Mantener REIN al día

Los comandos de ciclo de vida imprimen el comando del gestor; REIN nunca reescribe sus archivos:

```sh
rein doctor            # versión, método de instalación, `rein` en PATH, deriva plugin vs CLI (sin red)
rein self check        # ¿hay una versión nueva en PyPI? (caché de 1 h)
rein self update       # imprime p. ej. `uv tool upgrade rein-agentic-kit`; --yes lo ejecuta
rein self rollback     # el comando que vuelve a la versión que reemplazó la última actualización
```

**La CLI y el plugin se actualizan por separado.** `rein self update` actualiza la CLI;
las skills vienen del plugin (`claude plugin update rein@rein-agentic-kit`, arriba).
`rein doctor` avisa si sus versiones difieren. `rein self update` se niega (exit 3)
mientras corre un `rein ship`, `watch`, `quick` o `gate`.

## Configuración y comprobaciones

REIN respeta esta precedencia: **`flow.config.json` → task runner del proyecto →
detección del stack**. Reconoce Python, Node/TypeScript, Rust y Go, además de
subtipos de frontend e infraestructura. En monorepos con varios candidatos requiere
seleccionar el subproyecto.

La [configuración de ejemplo](plugins/rein/flow.config.example.json) y la
[referencia operativa](docs/reference.md#configuration) describen los comandos,
el entorno por worktree, los límites de ejecución y las protecciones.

```sh
rein context .                           # Qué sabe REIN del proyecto, y cómo
rein gate .                              # Ejecutar comprobaciones y decidir si pasan
rein plan --plan tasks.md --gate         # Validar mecánicamente un plan
rein review check                        # Consultar si la revisión sigue vigente
rein watch mi-cambio --root /repo/plan   # Espera sin gastar turnos hasta una pregunta o el final
```

`rein gate` devuelve `0` si pasa, `1` si falla y `126` si no puede comprobarlo
(un comando que no puede ejecutarse es un problema de entorno, nunca una prueba
fallida). Consulta la [referencia de comandos](docs/reference.md#cli) para flags y
flujos completos.

## Qué está demostrado y qué sigue abierto

El repositorio incluye pruebas de regresión, fixtures de Orca y evaluaciones con
informes y trazas. La [validación de entrada](docs/research/2026-11-01-entry/RESULTS.md)
registra casos acotados de ejecución nativa e investigación selectiva en Codex.
La [matriz de aceptación](docs/research/2026-11-01-evolution/ACCEPTANCE.md) distingue
pruebas automatizadas de integraciones reales; conserva pendientes de Claude y
Quick entre proveedores.

La [comparación con ejecución nativa](docs/research/2026-11-01-followup/RESULTS.md)
obtuvo el mismo comportamiento funcional en una tarea pequeña, con más trabajo de
proceso al añadir informes y routing. Las
[evaluaciones de planificación, auditoría y orquestación](docs/research/2026-10-28-post-sdd/CIERRE-PROVISIONAL-FASE2.md)
orientan el uso selectivo de esas capas. La evidencia disponible no establece una
mejora general de calidad, velocidad o ahorro.

Conviene tener presentes estos límites:

- La auditoría puede omitir defectos; una aprobación se limita al estado y al
  alcance revisados.
- Las protecciones de worktree observan los checkouts vigilados mediante Git.
  Los archivos ignorados y los cambios fuera de esos repositorios quedan fuera
  de esa detección.
- Ship termina en revisión: publicar, abrir una PR, integrar y desplegar quedan
  fuera de su ejecución.
- Las cuotas dependen de observaciones utilizables de Orca. REIN puede reanudar
  despachos cuando llegan datos válidos, pero no garantiza que la fuente se
  actualice ni que quede capacidad para terminar toda una tarea.

Los estudios históricos están enlazados en la documentación de investigación.

## Documentación y desarrollo

- [Instalación, proveedores y adopción por proyecto](docs/native-providers.md).
- [Referencia de CLI, configuración y ejecución delegada](docs/reference.md).
- [Migración de 2.5.2 a 3.0](docs/migration-3.0.md) (en inglés).
- [Estructura del núcleo compartido](plugins/rein/README.md).
- [Decisiones del proyecto](docs/decisions.md).
- [Evolución y registro de evidencia](docs/research/2026-11-01-evolution/README.md).

Preguntas o errores: [issues de GitHub](https://github.com/luisfarfan/rein-agentic-kit/issues).

Para ejecutar la regresión desde la raíz del repositorio:

```sh
python3 -m unittest discover -s tests -q
```

Licencia [MIT](LICENSE).
