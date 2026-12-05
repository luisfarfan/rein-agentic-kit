---
name: rein-discover
description: "Codex: $rein:rein-discover. Deepen investigation when unresolved architecture or impact could change the solution, or when explicitly asked to investigate before implementing. Reuse current findings. Explicit Discover is read-only: no implementation or plan."
---

Read [provider setup](PROVIDERS.md) once when using REIN in this session.

# Discover

Deepen the unresolved question in this session using existing findings, inspected
paths and checks. Do not restart reconnaissance. Use `rein context <actual-repo-root>`
only for missing commands; confirm the working directory first. Use
targeted `rg` searches, bounded reads and existing tests/config.

Budget: at most eight investigation tool calls or three minutes, whichever comes
first, unless the user sets another limit. Count earlier investigation toward this
budget. Batch reads. Do not repeat inventory or reads without a new question or
changed evidence. Do not create workers, indexes or model calls, or switch models.

1. Locate the entry point and identify **existing capability** versus **missing
   behavior**. Trace the relevant consumer, storage, permissions and tests before
   declaring existing support sufficient. An empty search does not prove absence.
2. Follow only relationships that can change the decision: callers, data flow,
   service contracts, persistence/migrations, money, security/tenant permissions,
   concurrency/idempotency, side effects and rollback. Name producer and consumer;
   check negative cases as well as happy paths.
3. Report evidence, risks, unresolved questions and the verification that can change
   the decision. Cite concrete files/symbols/tests; distinguish observations from
   inferences and checks read from checks executed.
4. Stop when the path, boundaries and verification are understood. Otherwise make
   one targeted follow-up within the remaining budget. At exhaustion retain UNKNOWN
   and the next check; do not silently expand research. Ask the user only for
   decisions code cannot answer.

Close briefly with the supported behavior, evidence, risks, uncertainties and
verification. Reconsider only affected conclusions.

An explicit Discover invocation is read-only: do not implement, write a plan
or start workers. Suggest native work, `/rein:rein-plan` or independent audit as
justified.
Resume implementation only when the missing evidence and required controls permit it.
