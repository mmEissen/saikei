# General Project Guidelines

## Agent behaviour
- Run tests and linters before reporting a task as done
- Don't add dependencies without asking
- Never commit secrets
- Keep changes small and within the scope of the task
- Ask before destructive git operations (force push, reset, deleting branches, rewriting history)

## Testing
- Focus on extensive, fast running, independent unit tests

## Tech debt
- Don't address tech debt for its own sake, but work it into delivering user value

## Issue tracking
- Issues must deliver user value
- Issues must define a root goal
- Estimate issues with t-shirt sizes. Roughly how long would it take one engineer to build:
  - XS under an hour
  - S a few hours
  - M about a day
  - L several days
  - XL more than a week
- Issues with estimates L or larger must be split before starting

## Version control
- Use git for version control
- As long as I (momo) am the sole contributor:
  - Use branches to build new features
  - merge directly into main locally using `--no-ff` (no pull request)
- Write commit messages following [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/)

## CI/CD
- Use github actions for CI/CD
- Add CI/CD as soon as possible
- Build to always auto deploy/release the latest version on main

## Errors and logging
- Fail loudly: don't swallow exceptions
- Use structured logging instead of print

## Licensing
- Default to the MIT license for new projects
