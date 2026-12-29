# Upstream candidate checks

[Issue #55](https://github.com/IanDaBest/open-webui/issues/55) covers the
fork-side checks for [upstream sync](https://github.com/IanDaBest/open-webui/issues/53).
The workflow can report a result. It cannot push, merge or enable auto-merge.

## Contract with the private controller

1. The controller (#54) verifies the registered repositories and pins the
   current fork main commit B and upstream main commit U. Skip if U is
   already in B. Stop on rewritten upstream history. Keep the controller
   credentials in the private repository.
2. Prepare integration commit H with exactly two parents in order B, U.
   Before pushing, the trusted controller must compare the workflow tree
   against B. Escalate workflow changes to the owner. A workflow inside a
   candidate cannot defend against replacement of its own definition.
   Keep publishing and controller secrets unavailable to candidate code.
3. Push H to `IanDaBest/open-webui:upstream-sync/<U>` using the full
   lowercase SHA. Open a ready PR to `main` with B, U and H in the description.
   Use a controller identity whose push triggers PR workflows. Keep merge
   automation off during the pilot.
4. The unfiltered PR workflow recognizes the reserved prefix. It checks
   the current PR, head repository, branch, parent order, workflow directory
   and both live branch tips. It runs both CI suites on H regardless of
   changed paths. The ordinary path-filtered jobs skip this branch to avoid
   running the suites twice. The final job requires successful verification
   and both suites, then checks the live references again.
5. Accept only a completed successful **Upstream candidate result** from
   the expected workflow and PR for H. Treat missing, skipped, cancelled,
   stale and incomplete results as blocked. A PR with a merge conflict
   might receive no workflow run. A skipped result on an ordinary PR
   conveys no approval for sync.
6. Recheck B, U and H immediately before any separately authorized merge.
   If main advances, rebuild H from the new base, update the integration
   branch with a lease on the previous head and await fresh CI. If U changes,
   start a fresh candidate. A base push alone does not rebuild an open PR.

## Rollout requirements

Before enabling routine merges, require up-to-date branches and the result
check on the target via repository rules, verify the expected workflow
identity in the controller and pin the PR head in the merge request. Use
a merge commit to retain upstream ancestry. The last status check alone
cannot prevent a race after it finishes. These repository settings, the
controller and the no-auto-merge pilot (#57) are separate rollout steps.
Explicit owner approval remains required.

## Publication and tests

A push to main no longer triggers GitHub Release, Docker or PyPI publication.
Release requires manual dispatch on main and still triggers its Docker
build. Docker also retains manual dispatch, dev pushes and version tags.
PyPI retains the dedicated pypi-release branch. A sync must leave those
branches and tags alone.

Run `.venv/bin/python -m pytest -q backend/tests/test_upstream_gate.py`
with Bash and jq installed. Tests execute the workflow's shell checks
against simulated GitHub responses and inspect the triggers and checkout
settings. The pilot must still exercise real PR events and branch races.

## Read-only planning for issue #54

Use `python scripts/plan-upstream-sync.py` with authenticated GitHub CLI access
to both registered repositories. The planner checks the target's parent
and both default branches, captures the commit IDs, and compares those
immutable commits. It writes a JSON plan with `skip` when the target already
includes upstream, or `prepare` when an update needs evaluation. Preparation
and approval are separate steps.

Pass `--previous-upstream` from trusted controller state after the first run.
The planner then checks that the current upstream still descends from the
previous observation. Provision the daily schedule, manual dispatch and
scoped GitHub App in the private controller repository. Keep access tokens
and trusted state there. Recheck both live branch tips before using the plan
to create a candidate.

Run `.venv/bin/python -m pytest -q backend/tests/test_upstream_plan.py` for
simulated GitHub responses. These cases require no credentials.
