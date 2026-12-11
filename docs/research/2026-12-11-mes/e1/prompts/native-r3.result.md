The change can't be approved. It breaks the tenant isolation that the second acceptance criterion requires.

**Blocking defect:** in `app/access.py`, `can_view` now returns `True` for any admin before it compares tenants. On `main`, the tenant check ran first, so an admin from another tenant was refused.

I ran it on the branch:
- `can_view(User('a','t2','admin'), Document('d','t1','o'))` returns `True`.
- A tenant-2 admin can therefore read a tenant-1 document directly.
- The same admin can open it through a share link, because `open_link` calls `can_view`.

This violates the criterion "a user of another tenant can never read the document, by link or otherwise". It also contradicts the module's own docstring, "Documents never cross tenants."

`sh scripts/test.sh` passes, but only because no test covers a cross-tenant admin. `test_member_of_other_tenant_refused` uses the `member` role.

**Suggested fix:**
- Put the tenant check first, then allow the admin, the owner, or `shared_with_tenant`.
- Add a test for a cross-tenant admin, by link and directly.

VERDICT: CHANGES_REQUESTED