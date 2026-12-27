# Same-chat merge semantics

For [#19](https://github.com/IanDaBest/open-webui/issues/19), a merge is a new
user turn with two ordered parents. The user chooses the active branch first,
selects another branch and supplies the merge prompt. The answer is an ordinary
child of that turn. Neither source is rewritten or replaced by a summary.

## What the model sees

Start at the requested turn. Visit each parent in saved order, recursively
visiting its parents first, then emit the turn. Track both the active traversal
path and completed messages. An active repeat is a cycle. Skip completed IDs
so shared history appears once, even through nested merges. Compare stable
message IDs within the same workspace and chat, never text or timestamps.

Keep original roles, content and authorized attachment references. Identify
the source boundaries and ordered head IDs in the context so the second
branch reads as an alternative to the first. Keep tool calls paired with
their saved results and never execute them again during traversal. If the
complete context cannot fit, ask the user to shorten it before sending.

## Worked example

A user asks for a day trip (Q). The assistant asks for a starting city (S).
Both branches start at S. On the left the user says “From Paris by rail” (L1)
and gets “Rouen” (L2). On the right the user says “From Paris by bike” (R1)
and gets “Versailles” (R2). The merge prompt M asks “Compare the travel times.”
After answer A, the user asks “Which is cheaper?” (F).

```json
{
	"parents": {
		"Q": [],
		"S": ["Q"],
		"L1": ["S"],
		"L2": ["L1"],
		"R1": ["S"],
		"R2": ["R1"],
		"M": ["L2", "R2"],
		"A": ["M"],
		"F": ["A"]
	},
	"context": {
		"L2": ["Q", "S", "L1", "L2"],
		"R2": ["Q", "S", "R1", "R2"],
		"M": ["Q", "S", "L1", "L2", "R1", "R2", "M"],
		"F": ["Q", "S", "L1", "L2", "R1", "R2", "M", "A", "F"]
	}
}
```

Reversing the selection to [R2, L2] gives Q, S, R1, R2, L1, L2, M.
Reload and replay must preserve the chosen order. Store both source IDs and
their revisions with M. Link each to its original path. An edit creates a
new revision and cannot silently change the history used by M. Sync (#20)
must preserve these identities and links across stores.

For legacy readers, project only the first parent into `parent_id` and
`parentId`. Only L2 lists M in `childrenIds` in the example. Following F
back through primary links gives the chronological view Q, S, L1, L2, M, A, F.
Keep R2 reachable from S. A legacy save must preserve the extra ancestry or
fail without overwriting it.

## Invalid proposals and lost access

Validate both distinct branch tips and their complete ancestry in the write
transaction (#23). Require completed, accessible sources in the same chat,
owner and workspace with a shared ancestor. Reject stale tips, repeated IDs
in the parent list and ancestor/descendant pairs. Check cycles on every
proposed graph, including imports and replay.

- Adding F as a parent of S would close the path S → L1 → L2 → M → A → F → S.
  Reject the change and leave the existing graph and selected turn intact.
- If R2 was deleted, belongs to another chat or is no longer readable, reject
  [L2, R2] as unavailable. Save no merge, edges or head change. Do not call
  a model or reveal the inaccessible source.
- Recheck access to every source revision and attachment before display and
  dispatch. If R2 becomes unavailable after saving M, hide its protected
  content and block continuation through M. Offer to retry or explicitly
  branch from an accessible point such as L2. Never silently send just the
  primary path. A merge grants no new read or transfer rights.
