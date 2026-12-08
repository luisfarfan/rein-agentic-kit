# Change: legacy-shapes

## Why
A plan written before Unit, Risk and Verification [full] existed.

---
- [ ] T001 Two verification lines
  - Type: implementation
  - Repo: shop-api
  - Paths: src/cash/**, {a,b}/x.py
  - Verification: `python3 -m unittest tests.test_a`
  - Verification: `python3 -m unittest tests.test_b` and more prose
  - Acceptance:
    - the first criterion wraps
      onto a second line
    - Risk: a criterion that reads like a field
    - Unit: another one

- [ ] T002 Prose and a path
  - Depends on: T001
  - Gate: full
  - Gate config: flow.config.json
  - Verification: tests/test_b.py
  - Human review: yes
  - Acceptance:
    - ok

- [x] T003 Done
  - Verify: run the whole suite and look
  - Acceptance: inline criterion

- [ ] bare checkbox with no id
