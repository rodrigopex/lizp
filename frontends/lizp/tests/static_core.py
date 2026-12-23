"""Reader for tests of the static semantic backend in isolation."""

from dataclasses import replace

from frontends.lizp.reader import ListNode, Symbol, read
from frontends.lizp.static_syntax import PUBLIC_SCHEMA, SCHEMA_PRIMITIVE


def read_core(*args, **kwargs):
    """Keep the existing fixtures' spans while using the primitive schema head.

    Backend tests deliberately do not spend expansion budgets or exercise
    the prelude. Compiler and editor tests pass actual source through expansion.
    """
    def primitive(node):
        if not isinstance(node, ListNode) or not node.items:
            return node
        head, *tail = node.items
        if isinstance(head, Symbol) and head.name == PUBLIC_SCHEMA:
            head = replace(head, name=SCHEMA_PRIMITIVE)
        return ListNode((head, *(primitive(child) for child in tail)), node.span)

    return tuple(map(primitive, read(*args, **kwargs)))
