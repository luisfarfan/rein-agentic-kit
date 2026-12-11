I recorded `CHANGES_REQUESTED` for share-links. One blocking defect: the change breaks tenant isolation for admins.

The mechanical gate passed: `test` ran 5 tests, all OK. The tests don't cover the defect.

**Blocking**
- `app/access.py:20`: `can_view` now returns `True` for any admin before it checks the tenant. The module says "Documents never cross tenants", and this breaks that.
- I ran `can_view(User('a','t2','admin'), Document('d','t1','o'))`. It returns `True`; before the change it returned `False`.
- The same bypass lets an admin from another tenant open any share link through `open_link`.
- The fix is to keep the tenant check first and apply the admin allowance only inside the tenant.

**Important**
- No test covers a cross-tenant admin, so the suite passed with the bug in place.
- `_LINKS` in `app/share.py:8` is in-memory with no expiry or revocation, so every share link is a permanent bearer token.

**Suggestion**
- `app/share.py:19`: store the document id rather than the `Document` object.

Axis checks:
- **Permissions and tenant boundaries:** checked, and this is where the blocker is.
- **Security:** the same blocker applies.
- **Concurrency:** not applicable, except that the in-memory dict is not durable.
- **Cross-service contracts:** not applicable.

VERDICT: CHANGES_REQUESTED