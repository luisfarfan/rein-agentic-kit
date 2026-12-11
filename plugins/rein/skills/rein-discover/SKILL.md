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

Scale the investigation to what could still change the decision: a local question needs a few
batched reads; cross-service, persistence or permission impact needs more. Count earlier
investigation, batch reads, and do not repeat an inventory or read without a new question or
changed evidence. Separable read-only searches may go to native subagents when that saves time or
context; keep the conclusions here. No workers, indexes or writes. Backstop: the user's limit if
they set one, otherwise report what is known before passing about fifteen minutes or twenty
investigation calls, and continue only with a named question that could change the decision.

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
4. Stop when the path, boundaries and verification are understood. At the backstop,
   retain UNKNOWN and the next check rather than silently expanding research. Ask the
   user only for decisions code cannot answer.

Close briefly with the supported behavior, evidence, risks, uncertainties and
verification. Reconsider only affected conclusions.

An explicit Discover invocation is read-only: do not implement, write a plan
or start workers. Suggest native work, `/rein:rein-plan` or independent audit as
justified.
Resume implementation only when the missing evidence and required controls permit it.
