The gate passed (5 tests OK), but I recorded `CHANGES_REQUESTED` because of a tenant-isolation regression in `app/access.py`.

**Blocking: `app/access.py:20`.** The change moved the admin check above the tenant check in `can_view`. An admin from any tenant can now read every document. The module docstring says documents never cross tenants. I ran `can_view(User('a','t2','admin'), Document('d','t1','o'))` and it returns `True`. The base commit returned `False`. `open_link` inherits the same hole. The fix is to check the tenant first, then the admin role.

**Important:** no test covers a cross-tenant admin, so the suite stays green despite the regression. The existing other-tenant test only uses a member.

**Suggestion:** `_LINKS` in `app/share.py` is an in-memory dict. Links are permanent bearer tokens with no expiry or revocation.

I checked permissions and tenant boundaries (the blocking finding) and security (same finding). Concurrency and service contracts are not applicable here.

VERDICT: CHANGES_REQUESTED