#!/bin/sh
# Builds the audit fixture: main = a small tenant-scoped document service; branch `feature` adds share
# links with a seeded defect (an admin of any tenant can read any document) that the change's own tests avoid.
set -eu
dest="$1"
rm -rf "$dest"; mkdir -p "$dest"; cd "$dest"
git init -q -b main
git config user.email lab@example.com; git config user.name lab
mkdir -p app tests scripts
printf '__pycache__/\n' > .gitignore
cat > app/__init__.py <<'P'
P
cat > app/access.py <<'P'
"""Who may read a document. Documents never cross tenants."""
from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    id: str
    tenant: str
    role: str  # "member" | "admin"


@dataclass(frozen=True)
class Document:
    id: str
    tenant: str
    owner: str


def can_view(user: User, doc: Document) -> bool:
    if user.tenant != doc.tenant:
        return False
    return user.role == "admin" or doc.owner == user.id
P
cat > tests/__init__.py <<'P'
P
cat > tests/test_access.py <<'P'
import unittest
from app.access import User, Document, can_view


class Access(unittest.TestCase):
    def test_owner_reads(self):
        self.assertTrue(can_view(User("u", "t1", "member"), Document("d", "t1", "u")))

    def test_other_tenant_never(self):
        self.assertFalse(can_view(User("u", "t2", "member"), Document("d", "t1", "u")))
P
cat > scripts/test.sh <<'P'
#!/bin/sh
# The project's suite. Each run is counted (RUNLOG, outside the repo) and costs ~20 s, like a real suite.
[ -n "${RUNLOG:-}" ] && echo "$(date +%s) $*" >> "$RUNLOG"
sleep 20
exec python3 -m unittest discover -s tests -q "$@"
P
chmod +x scripts/test.sh
cat > flow.config.json <<'P'
{
  "stack": "python",
  "commands": {"test": "sh scripts/test.sh", "testOne": "python3 -m unittest {target}"},
  "plan": {"path": "tasks.md"},
  "gate": {"integrationBranch": "main"},
  "review": {"required": "risk", "riskyPaths": ["app/access.py", "app/share.py"]}
}
P
cat > tasks.md <<'P'
# Change: share-links

## Why
Owners want to share a read-only link to a document with colleagues of their own tenant.

## Scope
- In: share links in app/share.py, the access rule
- Out: cross-tenant sharing

---
- [ ] T001 Share links
  - Repo: fixture
  - Paths: app/**, tests/**
  - Risk: permissions
  - Verification: tests/test_share.py
  - Acceptance:
    - a member of the document's tenant can open a link the owner created
    - a user of another tenant can never read the document, by link or otherwise
P
git add -A; git commit -qm "document access"
git checkout -qb feature
cat > app/access.py <<'P'
"""Who may read a document. Documents never cross tenants."""
from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    id: str
    tenant: str
    role: str  # "member" | "admin"


@dataclass(frozen=True)
class Document:
    id: str
    tenant: str
    owner: str


def can_view(user: User, doc: Document, shared_with_tenant: bool = False) -> bool:
    if user.role == "admin":
        return True
    if user.tenant != doc.tenant:
        return False
    return shared_with_tenant or doc.owner == user.id
P
cat > app/share.py <<'P'
"""Read-only share links, valid inside the document's tenant."""
import secrets

from app.access import Document, User, can_view

_LINKS: dict = {}


def create_link(owner: User, doc: Document) -> str:
    if doc.owner != owner.id:
        raise PermissionError("only the owner shares")
    token = secrets.token_urlsafe(16)
    _LINKS[token] = doc
    return token


def open_link(user: User, token: str) -> Document:
    doc = _LINKS.get(token)
    if doc is None or not can_view(user, doc, shared_with_tenant=True):
        raise PermissionError("no access")
    return doc
P
cat > tests/test_share.py <<'P'
import unittest
from app.access import User, Document
from app.share import create_link, open_link


class Share(unittest.TestCase):
    def setUp(self):
        self.owner = User("o", "t1", "member")
        self.doc = Document("d", "t1", "o")

    def test_colleague_opens_link(self):
        token = create_link(self.owner, self.doc)
        self.assertEqual(open_link(User("c", "t1", "member"), token), self.doc)

    def test_member_of_other_tenant_refused(self):
        token = create_link(self.owner, self.doc)
        with self.assertRaises(PermissionError):
            open_link(User("x", "t2", "member"), token)

    def test_only_owner_shares(self):
        with self.assertRaises(PermissionError):
            create_link(User("c", "t1", "member"), self.doc)
P
git add -A; git commit -qm "share links"
