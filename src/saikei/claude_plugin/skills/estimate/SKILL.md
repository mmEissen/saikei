---
name: estimate
description: Use in a bonsai project when a branch needs an estimate. Examples - the branch shows `Estimate: -`, or you tell the user about new branches in a split or capture.
---

# Estimate

An estimate is the time that one engineer needs to complete all of the branch. This includes code, tests, migration, UI, documentation, and review. It is not the time that you need.

| Size | Time for one engineer |
|------|-----------------------|
| XS   | ≪ 1 hour              |
| S    | ~ 1 hour              |
| M    | ~ 1 day               |
| L    | ~ 1 week              |
| XL   | ≫ 1 week              |

- If the time is between two sizes, use the nearer size.
- An XL branch is too large to start. Split it first (refer to `bonsai:split`).
- Sizes do not add up. A parent has its own estimate, or no estimate.
- To set the estimate, run `bonsai edit estimate ID SIZE`. To remove the estimate, use `-` as the size.
- You do not have to ask the user before you set an estimate.
