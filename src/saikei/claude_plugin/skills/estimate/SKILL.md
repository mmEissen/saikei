---
name: estimate
description: Use in a bonsai project when a branch needs an estimate - it shows `Estimate: -`, or you are proposing new branches in a split or capture.
---

# Estimate

An estimate is how long one engineer would take to complete the branch, doing all of it: code, tests, migration, UI, docs, review. Not how long you would take.

| Size | Engineer time |
|------|---------------|
| XS   | ≪ 1 hour      |
| S    | ~ 1 hour      |
| M    | ~ 1 day       |
| L    | ~ 1 week      |
| XL   | ≫ 1 week      |

- Between two sizes, pick the closer one.
- XL is too big to start: split it first (`bonsai:split`).
- Sizes don't add up: a parent has its own estimate, or none.
- Set it with `bonsai edit estimate ID SIZE`; `-` clears it. Free: no OK needed.
