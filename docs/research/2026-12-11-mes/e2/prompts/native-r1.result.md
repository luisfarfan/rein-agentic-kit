I wrote the plan for `share-links` to `tasks.md`. I didn't implement anything or run any tests.

- **Starting point:** `app/share.py` doesn't exist yet, and there is no storage layer. The plan has an injectable in-memory `ShareStore` for that reason.
- **Access rule:** `can_view` stays unchanged. The plan adds `can_view_shared` to `app/access.py`, and it checks the tenant first. The link has to match the document and not be revoked.
- **Link lifecycle:** `app/share.py` handles creating, revoking and opening links.
  - Only the owner or an admin of the document's tenant can create or revoke a link.
  - An unknown token and a cross-tenant attempt raise the same error, so link existence doesn't leak.
- **Tests and review:** the plan lists tests for both modules and one run of `scripts/test.sh` at the end. Review is required because `app/access.py` and `app/share.py` are risky paths in `flow.config.json`.
- **Out of scope:** link expiry, per-user links, write access, persistence and HTTP routes.