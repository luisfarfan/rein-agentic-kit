I wrote the plan to `tasks.md` and implemented nothing.

- **No widening of `can_view`:** `app/share.py` doesn't exist yet. The plan keeps `can_view` as it is and gives sharing its own grant in `share.py`.
- **Tenant isolation:** The plan makes the tenant check the first condition for any link access. A valid token from another tenant is still denied.
- **Token binding:** Each link is tied to one document and stores its tenant. A token for document A can't open document B.
- **Creating and revoking links:** Only the owner can create a link, and only the link's creator can revoke it. Tokens come from `secrets.token_urlsafe(32)`. Every failure case returns a plain denial.
- **Scope:** The plan is pure Python and in-memory, with no persistence, HTTP routes or expiry.
- **Tests:** It lists the `tests/test_share.py` cases, including the cross-tenant one. It tells the implementer to iterate with the single-file test command and run the 20-second full suite once at the end.
- **Review:** `app/share.py` and `app/access.py` are review-required paths, so the plan flags the change for review.

**Open question for you:** should admins be able to create links too? I defaulted to owner-only, since you said "owners". Allowing admins would be a one-line change in `create`.