# Implementation workflow

## GitHub review after each push

For implementation tasks with an open, ready-for-review pull request, keep
the task active after pushing changes and follow these steps.

1. Record the PR head commit SHA. Periodically check the Codex Review Summary,
   review comments and unresolved threads on GitHub. Wait for a completed
   Codex review of that exact commit. If the head changes, check the new SHA.
2. Evaluate each finding against the issue and the code. Fix valid findings
   within scope, run the relevant tests and push the fixes to the same branch.
   Ask the user about conflicting requirements or ambiguous decisions.
3. Reply to each addressed thread with the fix commit and test results.
   Resolve only threads whose fixes you verified. Explain disputed findings
   and leave them open for discussion.
4. Repeat after each push until the latest commit has a completed review
   and no outstanding findings. Report the PR link, reviewed SHA and tests.
   If review fails, never starts or cannot be verified, report the blocker.
   Silence does not count as a clean review.

Never merge without explicit user approval.
