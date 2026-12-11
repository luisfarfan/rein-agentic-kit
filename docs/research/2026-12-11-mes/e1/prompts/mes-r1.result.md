I recorded CHANGES_REQUESTED for `share-links`. I didn't re-run the gate, since REIN had already passed it on this tree. I confirmed the defect by reading the diff, not by running a test.

- **BLOCKING, `app/access.py:20`:** the change puts `if user.role == "admin": return True` before the tenant check. An admin from another tenant can now view any document, and can open any valid share link. For example, `can_view(User('a','t2','admin'), Document('d','t1','o'))` now returns True. The old code checked the tenant first. This breaks "Documents never cross tenants" and the goal of sharing only with colleagues of the owner's own tenant. The fix is to check the tenant first, then allow admins or the owner.
- **IMPORTANT, `tests/test_share.py`:** no test covers an admin from another tenant. That gap let the regression through.
- **SUGGESTION, `app/share.py:6`:** share links live in an in-memory dict with no revocation or expiry.

VERDICT: CHANGES_REQUESTED