# Tracing a workspace change

Start with the [fork roadmap](https://github.com/IanDaBest/open-webui/issues/73).
The upstream repository has its own issue numbers. Use the fork explicitly
from either a local or cloud checkout, even when the remote names differ.

## Example from the compatibility baseline

1. [Requirement #14](https://github.com/IanDaBest/open-webui/issues/14)
   calls for existing chat data to survive workspace upgrades. Follow its
   first implementation step to
   [issue #38](https://github.com/IanDaBest/open-webui/issues/38).
2. The issue names its parent and defines the upgrade checks. Its closing
   [PR #74](https://github.com/IanDaBest/open-webui/pull/74) describes the
   synthetic database, commands, results and remaining coverage gaps.
3. At the [merge commit](https://github.com/IanDaBest/open-webui/commit/efb47912b013ab8982f7aa465b5854025da23c49),
   inspect the [upgrade tests](https://github.com/IanDaBest/open-webui/blob/efb47912b013ab8982f7aa465b5854025da23c49/backend/tests/test_chat_compatibility.py#L301)
   and [Python CI invocation](https://github.com/IanDaBest/open-webui/blob/efb47912b013ab8982f7aa465b5854025da23c49/.github/workflows/backend.yaml#L84).
   The PR reports nine passing cases, including opening an upgraded chat in
   Chromium, choosing another reply and round-tripping an export. This covers
   one historical SQLite revision. PostgreSQL and the separate licensing
   task [#41](https://github.com/IanDaBest/open-webui/issues/41) remain outside that result.

To trace backward with an authenticated GitHub CLI, read the closing reference
in the PR, then the parent reference and acceptance criteria in each issue.

```sh
gh pr view 74 --repo IanDaBest/open-webui --json body,mergeCommit
gh issue view 38 --repo IanDaBest/open-webui --json body,state
gh issue view 14 --repo IanDaBest/open-webui --json body,state
```

## Linking the next change

For [#15](https://github.com/IanDaBest/open-webui/issues/15), use the existing
requirement and scoped issue. Link them in both directions. Describe an
observable result in the issue. In the fork PR, reference the parent and use
a closing reference for the scoped issue only when its criteria are met.
Record the test commands, environment, outcome and gaps. Link any decision
and rationale from the affected requirement so a fresh checkout needs no
chat transcript.
