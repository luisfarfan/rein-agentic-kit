I wrote the plan for `share-links` to `tasks.md` and implemented nothing. `rein plan --gate` reported no findings. The re-parse with `rein plan . --change share-links` read the header and decisions back correctly. I only read the first 40 lines of that output, so I didn't see the task list parsed.

**Tasks, in dependency order** (`Repo: fixture`, one unit, both with `Risk: permissions`):
1. **T001** adds `can_view_via_share(user, doc)` to `app/access.py`, with tests in `tests/test_access.py`.
   - It returns True for any user in the document's own tenant and False for any other tenant.
   - `can_view` must behave exactly as before.
2. **T002** adds `app/share.py` with create, revoke and resolve for share links, with tests in `tests/test_share.py`.
   - Only the owner can create or revoke a link.
   - A colleague in the document's tenant can read that one document.
   - Other tenants, revoked tokens and unknown tokens are refused.
   - Tokens are unguessable and nothing in the module grants write access.
   - It also carries `Verification [full]: sh scripts/test.sh`.

**Decisions I made, since you didn't specify them. Change them if you disagree:**
- **Access rule:** `can_view` stays untouched, and the link check is a separate function so the tenant boundary stays in `app/access.py`.
- **Storage:** links live in an in-memory store passed in by the caller, because the repo has no persistence layer. A real deployment would need that decided later.
- **Out of scope:** HTTP routes and UI, link expiry, per-recipient links, and any write access through a link.

**Warnings:**
- **Temp directory:** the repo is under `/private/tmp`, so a machine restart would lose the plan.
- **Test evidence:** `rein context` says `sh scripts/test.sh` isn't a test runner REIN reads. `rein gate` and `rein status` will exit 126 until `gate.testEvidence` is declared. This affects the full-suite check, so it needs fixing before shipping.
- **Base commit:** HEAD is the tip of `main`, so the base of the change is unknown. Work on a branch, or name the start commit with `rein gate --base <sha>`.

The work is small and sequential, so I'd implement it natively in one session rather than use `/rein:rein-ship`. Because the `Risk: permissions` tasks need an independent audit, run `/rein:rein-audit` afterwards.