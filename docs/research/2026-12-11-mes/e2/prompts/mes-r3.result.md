I wrote the plan to `tasks.md`. It passed `rein plan --gate` with no findings, and `rein plan . --change share-links` re-parses it. I didn't implement anything.

**Tasks, in dependency order**
- **T001** adds a `can_view_shared(user, doc)` rule to `app/access.py`. It returns True for any user of the document's tenant and False for any other tenant, admins included. `can_view` stays unchanged. It's tested in `tests/test_access.py` and carries `Risk: permissions`.
- **T002** (depends on T001) adds `create_link` and `resolve_link` to `app/share.py`. Only the owner can create a link. Resolving it requires a viewer from the document's tenant, even with a valid token, and the result is read-only. It's tested in `tests/test_share.py`, carries `Risk: permissions` and has a `Verification [full]` of `sh scripts/test.sh`.

Both tasks are in one unit (U1). `app/access.py` and `app/share.py` are already in `review.riskyPaths`, so an independent audit is expected.

**Decisions I made that you may want to change**
- **D1:** Only the owner can create a link. Admins can't. This was ambiguous in your request.
- **D2:** The tenant check happens on the viewer when the link is resolved. A leaked token can't open a document to another tenant.
- **Out of scope:** expiry, revocation, persistent storage (the plan uses an in-memory store), and any HTTP or UI surface.

**Things to check**
- `Repo: fixture` is a guess at the Orca name. Change it if the registered name differs.
- `rein context` reports that `rein gate` and `rein status` can't determine the change base on `main`, and that `scripts/test.sh` isn't a runner REIN reads. Before shipping, work on a branch or run `rein gate --base <sha>`, and declare `gate.testEvidence`.
- The repo sits under `/private/tmp`, so the plan is lost if the machine restarts.

**Next step:** it's two sequential tasks in one repo, so I'd implement it natively in a single session. `/rein:rein-ship share-links` isn't worth the overhead here.