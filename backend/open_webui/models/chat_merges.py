"""Same-chat merge validation. The first edge remains the legacy parentId."""

from graphlib import CycleError, TopologicalSorter

from fastapi import HTTPException


class MergeConflict(HTTPException):
    def __init__(self):
        super().__init__(
            409, 'Merge sources unavailable or changed. Reload the chat and choose two completed branches.'
        )


def parents(message):
    primary = message.get('parentId')
    if 'mergeParents' not in message:
        return [primary] if primary is not None else []
    links = message['mergeParents']
    if not isinstance(links, list) or len(links) != 2 or not all(isinstance(link, dict) for link in links):
        raise MergeConflict()
    ids = [link.get('id') for link in links]
    if ids[0] != primary or ids[0] == ids[1] or message.get('role') != 'user':
        raise MergeConflict()
    return ids


def source_ancestry(messages, heads, owner, *, saved_turn=None):
    """Validate the saved graph, including secondary edges hidden from legacy readers."""
    graph = {}
    used = set()
    for mid, message in messages.items():
        edges = parents(message)
        if any(not isinstance(p, str) or p not in messages for p in edges):
            raise MergeConflict()
        if 'parent_id' in message and message['parent_id'] != message.get('parentId'):
            raise MergeConflict()
        for link in message.get('mergeParents', []):
            if not link.get('revision') or link['revision'] != messages[link['id']].get('mergeRevision'):
                raise MergeConflict()
        graph[mid] = edges
        used.update(edges)

    # A saved merge has consumed its own tips. Only allow that exact ordered pair.
    if saved_turn is not None:
        if graph.get(saved_turn) != list(heads) or messages[saved_turn].get('user_id') != owner:
            raise MergeConflict()
    elif any(h in used for h in heads):
        raise MergeConflict()
    if len(set(heads)) != 2 or any(h not in graph for h in heads):
        raise MergeConflict()
    try:
        TopologicalSorter(graph).prepare()
    except CycleError:
        raise MergeConflict() from None

    paths = []
    for head in heads:
        if messages[head].get('role') != 'assistant':
            raise MergeConflict()
        visited = set()
        pending = [head]
        while pending:
            mid = pending.pop()
            if mid in visited:
                continue
            message = messages[mid]
            if (
                message.get('user_id') != owner
                or message.get('error')
                or message.get('done') is False
                or (message.get('role') == 'assistant' and message.get('done') is not True)
            ):
                raise MergeConflict()
            visited.add(mid)
            pending.extend(graph[mid])
        paths.append(visited)
    if paths[0].isdisjoint(paths[1]):
        raise MergeConflict()
    return paths[0] | paths[1]
