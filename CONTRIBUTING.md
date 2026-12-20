# Contributing to PDFNix

## Branches and reviews

Start a short-lived branch from current `develop`. Use a descriptive prefix such
as `feature/`, `fix/`, `docs/`, `chore/`, `test/`, `refactor/` or `ci/`. Keep commits
focused. Submit changes to `develop` through a pull request. Only the repository's
own `develop` branch can propose a release to `main`.

Both branches require a pull request, passing CI, an up-to-date branch and
resolved conversations. Direct pushes, force pushes and deletion are blocked
after initialization, including for the owner.

@TusharNair04 owns all paths. If you open a PR, wait for that account to
approve your current commit. The PDFNix owner review check is red until
approval and runs again on review or push. Other reviewers' approvals do
not replace the owner's approval. New commits require fresh approval.

GitHub prevents authors from approving their own PRs. When @TusharNair04
opens a PR, the owner can review the diff and use the review exception
to merge it after all checks pass. Use the exception only for your own PRs.

Use merge commits so the next branch retains its ancestors. After a release,
open a synchronization PR from `main` to `develop` when needed to include the
release merge in the next cycle. Preserve both long-lived branches. Create a
release tag only on a reviewed, merged commit on `main`.

The gate runs the branch policy, formatting, lint, type checks, package build
and tests on Linux, macOS and Windows. Reproduce failures with synthetic inputs.
Never include personal documents, passwords, private paths or tokens in a PR.
