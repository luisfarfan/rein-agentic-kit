I wrote the plan to `tasks.md` as change `share-links`. It parses cleanly and has no cycles. I didn't implement anything.

The plan has two tasks, both marked `Risk: permissions`. Both are in unit U1, and T002 depends on T001.
- **T001** adds `same_tenant(user, doc)` to `app/access.py`. `can_view` stays exactly as it is, and the verification is `tests/test_access.py`.
- **T002** adds `app/share.py`, which creates and resolves links, with tests in `tests/test_share.py`. Its full-tier verification is `sh scripts/test.sh`.

I made four decisions that you should check, since an implementer could otherwise reverse them without anyone noticing:
- **D1:** Sharing never widens `can_view`. `share.py` has to call `same_tenant` rather than compare tenants itself.
- **D2:** Only the document's owner can create a link. An admin who isn't the owner can't.
- **D3:** A link works for any user in the document's own tenant. A user from another tenant is refused even with a valid token.
- **D4:** Tokens come from `secrets.token_urlsafe`, and links live in an in-memory store.

Out of scope: revocation, expiry, persistent storage, any HTTP or UI surface, and editing through a link.

Open items:
- **Gate:** `rein plan --gate` passed with no blocking findings. Its only warning was that the repo sits under `/tmp`, so the plan is lost if the machine restarts. I reviewed the criteria myself, and the critique agent was not run. I reworded one criterion that no command could check, "no write operation exposed", into a check that resolving twice returns the same document.
- **`Repo: fixture`:** I used the directory name. If your registered Orca name is different, change it before shipping.
- **Gate setup:** `rein context` reports that `sh scripts/test.sh` isn't a runner REIN reads. Until `gate.testEvidence` is declared, the full-tier gate and `rein status` will exit 126. It also can't determine the change's base, because `main` has no upstream. Work on a branch, or run `rein gate --base <sha>`. I didn't touch `flow.config.json`.

The work is small and sequential, so I'd do it natively in one session. `/rein:rein-ship share-links` is available if you want the audit and recorded gates.