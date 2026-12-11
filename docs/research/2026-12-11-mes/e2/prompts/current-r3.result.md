Gate check passed with no findings. The only warning is that this repo sits under `/private/tmp`, so the plan is lost if the machine restarts. I did the critique myself. I didn't run a separate critique agent, and it found no blocking issues.

**Dry run: nothing is written yet**

Target: `tasks.md` in this repo, as `flow.config.json` declares. Both tasks are in one unit, `U1`, with one gate after T002. Both are marked `Risk: permissions`, and `app/access.py` and `app/share.py` are in `riskyPaths`, so an independent audit is required.

| Task | Repo | Depends on | Verification | What it does |
|---|---|---|---|---|
| T001 | `fixture` | none | `tests/test_access.py` | Adds `can_view_shared(user, doc, link)` to `app/access.py`. The tenant check stays in this rule. `can_view` is unchanged. |
| T002 | `fixture` | T001 | `tests/test_share.py` (new, inside its `Paths`) | Adds `app/share.py` to create, resolve and revoke links. |

**Decisions to confirm** (a worker could reverse any of these without anyone noticing):
- **D1:** A link grants read only. It works only for users whose tenant equals the document's tenant, so a link never lets a document cross tenants.
- **D2:** Only the document's owner can create a link. Admins and other members can't.
- **D3:** `can_view` stays as it is. Shared reads go through the new `can_view_shared`.
- **D4:** Each link is bound to one document and carries an unguessable token (`secrets.token_urlsafe`). Tokens are kept in an injectable in-memory store, and the owner can revoke a link.

**Out of scope:** persistence, HTTP routes, a link UI, and expiry.

**Open items:**
- **Repo name:** I used `Repo: fixture`, which is the directory name. If the registered Orca name is different, tell me.
- **Revoke:** I'll add an explicit criterion to T002 that only the owner can revoke a link.
- **Gate setup:** `rein context` reports that `sh scripts/test.sh` output isn't a runner REIN reads. `rein gate` and `rein status` will exit 126 until `gate.testEvidence` is declared. A base commit also has to be named. I haven't planned a task for this. Say so if you want one.

Should I write this to `tasks.md` with the revoke criterion added?