I wrote the plan to `tasks.md` for change `share-links`. The gate check (`rein plan --gate`) found no blocking or important findings, and `rein plan . --change share-links` parses it. I implemented nothing.

**Tasks, in dependency order (one unit, U1):**
1. **T001** adds the link access rule in `app/access.py`, with tests in `tests/test_access.py`. It carries `Risk: permissions`.
   - A same-tenant user may view through a link, whatever their role.
   - A user from another tenant is refused even with a valid link.
   - `can_view` behaves as before.
2. **T002** adds `app/share.py` and `tests/test_share.py`. It depends on T001 and also carries `Risk: permissions`.
   - Only someone who can already view the document may create a link.
   - A same-tenant colleague can resolve a link.
   - A user from another tenant is refused.
   - A bad token is refused without raising.
   - Each link gets a unique token.

**Decisions I made, which you can change:**
- **Tenant check:** it lives only in `app/access.py`. `app/share.py` calls it and doesn't repeat it.
- **Read-only:** a link never makes `can_view` true.
- **Who can create a link:** anyone who can already view the document, not only the owner. Your request said "owners", so say if you want it narrowed.
- **Token storage:** in memory only.
- **Out of scope:** expiry, revocation, persisted links and any HTTP or UI surface.

**Things to know:**
- `Repo: fixture` is the directory name. It isn't in `orca repo list`, so register it or rename it before `/rein-ship`.
- `scripts/test.sh` isn't a runner REIN reads. Until `gate.testEvidence` is declared, `rein gate` and `rein status` exit 126.
- There is no base commit for the change. Work on a branch, or name one with `rein gate --base <sha>`.
- The repo sits under `/private/tmp`, so the plan is lost if the machine restarts.

Both tasks are sequential in one repo and the plan is small. I'd implement them natively in this session. `/rein:rein-ship share-links` is also available, but I don't think it's worth the coordination here.