I recorded `CHANGES_REQUESTED` for `share-links`. I didn't re-run the gate, since REIN had already passed it on this tree.

**BLOCKING, `app/access.py:20`:** the change adds an early `if user.role == "admin": return True` in `can_view`, before the tenant check. An admin from any tenant can now view any document, which breaks the module's rule that documents never cross tenants.
- I reproduced it: `can_view(User('a','t2','admin'), Document('d','t1','o'))` returns `True`. The base commit returned `False`.
- `open_link` also reaches this path, so a foreign admin holding a token gets in.
- The fix is to put the admin check after the tenant check.

**IMPORTANT:** `tests/test_share.py` has no case for an admin from another tenant, which is why the regression wasn't caught. It needs one.

**SUGGESTION:** `_LINKS` in `app/share.py` is an unbounded in-memory dict with no expiry or revocation. That's acceptable for now.

Other checks: the owner-only creation check and the cross-tenant member refusal work as intended. The change otherwise stays within the stated scope.

VERDICT: CHANGES_REQUESTED