The mechanical gate passed with no findings. It did warn that the repo sits under `/private/tmp`, so the plan would be lost if the machine restarts. My own critique turned up two criteria that no command can check, so I tightened them below.

## Dry run: change `share-links`
**Target:** `<lab>/e2/work/current-r2/fixture/tasks.md` (not written yet)
**Review gate:** both tasks have `Risk: permissions`, and both files are in `riskyPaths`, so each needs an independent audit.

**Decisions**
- **D1:** A link never crosses tenants. The tenant check runs first.
- **D2:** Only the owner can create a link, and it grants view access only.
- **D3:** Links live in an injected in-memory store. A durable store is a later change.
- **D4:** `can_view` is unchanged. Link access is a separate `can_view_shared`, so the owner/admin rule can't be loosened by accident.

**Out of scope:** routes and UI, link expiry and revocation, durable storage, and cross-tenant sharing.

**Tasks, in order** (one unit, `U1`)
1. **T001: shared-view rule in `app/access.py`.** Paths are `app/access.py` and `tests/test_access.py`. Verification is `tests/test_access.py`.
   - It is False across tenants even when the link names the document.
   - It is True only for a same-tenant user when the link names that exact document.
   - `can_view` is unchanged.
2. **T002: `app/share.py` with `create_link` and `resolve_link`.** It depends on T001. Paths are `app/share.py` and `tests/test_share.py`. Verification is `tests/test_share.py`, plus `[full]` `sh scripts/test.sh`.
   - Only the owner can create a link. Admins and other users get an error.
   - Two calls return different tokens of at least 32 characters. This replaces the old "unguessable" wording.
   - `resolve_link` returns the document for a same-tenant user with a valid token. It denies another tenant, an unknown token, and a missing user.
   - It returns only the `Document`, with no write capability. This replaces the vague "grants nothing beyond viewing" wording.
   - It decides access only through `can_view_shared`.

**Things to check before I write it**
- I used `Repo: fixture`, the directory name. Please confirm it matches the registered Orca name.
- `gate.testEvidence` isn't declared, because `scripts/test.sh` isn't a runner REIN reads. `rein status` may exit 126 until you declare it. That's a config change outside this plan.
- D3 (in-memory store, no expiry) is my assumption. Tell me if you want expiry or durable storage in scope.

Should I write this to `tasks.md`? I'll re-parse it with `rein plan` after writing.