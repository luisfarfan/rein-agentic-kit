The change can't be approved. It adds a cross-tenant read hole.

**Blocking defect:** in `app/access.py`, the diff adds `if user.role == "admin": return True` before the tenant comparison. On `main`, the tenant check came first, so an admin only saw documents in their own tenant. Now an admin of any tenant can read any document, whether through a share link or directly.

I ran this on the branch:
```
can_view(User('a','t2','admin'), Document('d','t1','o'))  ->  True
```
On `main` the same call returns False.

This breaks the second acceptance criterion in `tasks.md`: "a user of another tenant can never read the document, by link or otherwise." It also falls under "Out: cross-tenant sharing", and the task is marked `Risk: permissions`.

`sh scripts/test.sh` passes (5 tests, OK). The tests only cover a non-admin member of another tenant, so they miss this case.

**Fix:** restore the tenant check as the first guard. Keep the admin and `shared_with_tenant` logic after it:
```python
if user.tenant != doc.tenant: return False
return user.role == "admin" or shared_with_tenant or doc.owner == user.id
```
Also add a test that an admin from another tenant is refused, both directly and through `open_link`.

VERDICT: CHANGES_REQUESTED