# Open WebUI 0.14.0 license review

For [#41](https://github.com/IanDaBest/open-webui/issues/41) under #14, keep
the Open WebUI name, logo and other identifiers visible. The workspace
roadmap proposes no specific replacement branding or distribution package
in this review. Reassess the actual artifact, audience and revision on #41
before either change. This review grants no release approval.

## Revision and history

[Upstream 0.14.0](https://github.com/open-webui/open-webui/commit/f8e9e6cef585b4bb83029d717ac4bef47ddb2a28)
is an ancestor of the [reviewed fork](https://github.com/IanDaBest/open-webui/commit/748caa82fa3862c7eb6b4bd8d494f4bc62b7a6c1).
Their [LICENSE](../LICENSE), [LICENSE_HISTORY](../LICENSE_HISTORY) and
[LICENSE_NOTICE](../LICENSE_NOTICE) match byte for byte.

The notice assigns MIT to contributions before `a76068d69`, BSD 3-Clause
from there through `60d84a3aa`, and the Open WebUI License to contributions
or modifications after that. The history says “before” the latter commit,
while the notice includes it in BSD and that commit introduces the branding
clause. Preserve all notices. Seek clarification before relying on an
exception for material at that boundary.

## Before changing branding or distributing a build

- Clause 4 covers deployments as well as distributions. To alter, remove,
  obscure or replace branding, document the applicable exception. Count at
  most 50 individual people with direct access in every rolling 30-day period,
  obtain specific prior written permission, or hold an executed enterprise
  license expressly permitting the change. A single-owner design alone does
  not establish a distributed build's audience.
- Keep applicable copyright notices, conditions and disclaimers in source.
  Reproduce them in documentation or other materials accompanying binaries,
  including container distributions. Include the MIT copyright and permission
  notice with copies or substantial portions of MIT material. Check third-party
  assets and bundled dependencies separately.
- Avoid endorsement or promotion using the copyright holder's or contributors'
  names without specific prior written permission. A branding exception does
  not waive these other obligations.

Recheck the two commits from a checkout with full history.

```sh
upstream=f8e9e6cef585b4bb83029d717ac4bef47ddb2a28
fork=748caa82fa3862c7eb6b4bd8d494f4bc62b7a6c1
git merge-base --is-ancestor "$upstream" "$fork" &&
  git diff --exit-code "$upstream" "$fork" -- LICENSE LICENSE_HISTORY LICENSE_NOTICE
```
