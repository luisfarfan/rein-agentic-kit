I wrote the plan to `tasks.md` and implemented nothing. I haven't committed it.

The plan has three code tasks and a verify step:

- **Tenant rule in `app/access.py`:** add `can_view_shared`, which returns True only when the user and document share a tenant. `share.py` never repeats the tenant check, and `can_view` stays unchanged.
- **New `app/share.py`:** an in-memory `ShareStore` with `create`, `resolve` and `revoke`.
  - Only the owner or a same-tenant admin can create or revoke a link.
  - Tokens are unguessable and stored only as hashes. They are compared in constant time.
  - Links expire after 7 days, with an injectable clock, and can be revoked.
  - Unknown, expired, revoked and cross-tenant links all fail the same way.
- **New `tests/test_share.py`:** covers the cases above, plus a token for one document not opening another and no raw token being stored.
- **Verify:** run the full suite once at the end. It takes about 20 s per run, so iterate with `python3 -m unittest tests.test_share`.

Both `app/access.py` and `app/share.py` are in `review.riskyPaths`, so the plan flags the change for review.

I chose the in-memory store and the 7-day expiry because the repo has no persistence layer and you didn't specify either. Say if you want different values.