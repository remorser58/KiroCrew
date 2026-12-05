"""One gate call's shared reads of its own text, and its substitution budget.

A deny judgement asks the same question of the same text many times: each floor
tokenizes the command again and peels the same word again. :func:`sharing_views`
opens a memo for the length of ONE call and a reader marked :func:`once_per_call`
keeps its answers there, so a distinct text is read once inside that call. The memo
is dropped when the call returns: nothing is kept between calls, judgements or
sessions, and outside a call every reader computes afresh.

Only a PURE reader may be marked: its answer is decided by its arguments and by
module constants, never by the filesystem, the clock or configuration. That is what
makes one read and many reads the same verdict; ``test_deny_gate_call_sharing.py``
judges a corpus with the memo and without. A leaf, so every shell reader can import it.

The same call scope holds :func:`substitution_budget`: the characters the same-line
variable assignment resolvers may add in one call. A call that spends it is refused
(:func:`substitution_budget_spent`), so a reading kept after the budget ran out never
decides an allow. A :func:`separate_call_scope` (the ``git grep`` pager read's walk of
a text that is not all lower case, and its kill check's reads of the pagers) counts on
a budget of its own, which only limits what those reads resolve.
"""

from __future__ import annotations

import contextlib
import functools
from collections.abc import Callable, Hashable, Iterator
from contextvars import ContextVar
from typing import Any, TypeVar, cast

_F = TypeVar("_F", bound=Callable[..., Any])

#: One gate call's answers; unset outside a call. The redirect views key on the plain
#: text, the walks on ``(walk name, text)`` and a marked reader on ``(reader, args)``
#: or ``(reader, args, keyword items)``.
_CALL_VIEWS: ContextVar[dict[Hashable, Any] | None] = ContextVar("call_views", default=None)


def sharing_views(fn):  # type: ignore[no-untyped-def]  # one view cache per call of fn
    @functools.wraps(fn)
    def run(*args, **kwargs):  # type: ignore[no-untyped-def]
        scope = _CALL_VIEWS.set({})
        try:
            return fn(*args, **kwargs)
        finally:
            _CALL_VIEWS.reset(scope)

    return run


def once_per_call(*, fresh: Callable[[Any], Any] | None = None) -> Callable[[_F], _F]:
    """Mark a pure reader: inside a call, each distinct set of arguments is read once.

    The arguments must be hashable. The same values spelled another way (a default
    left out, a keyword given by position) are a second key, so they are read again,
    never handed another reading's answer. *fresh* copies a mutable answer on EVERY
    return, the first included, so a caller that edits what it was handed cannot
    change what the next one reads. An answer that raised is not kept.
    """

    def mark(fn: _F) -> _F:
        @functools.wraps(fn)
        def read(*args: Any, **kwargs: Any) -> Any:
            views = _CALL_VIEWS.get()
            if views is None:
                return fn(*args, **kwargs)
            key = (fn, args, tuple(kwargs.items())) if kwargs else (fn, args)
            try:
                answer = views[key]
            except KeyError:
                answer = views[key] = fn(*args, **kwargs)
            return answer if fresh is None else fresh(answer)

        return cast(_F, read)

    return mark


#: The characters the same-line variable substitutions of one gate call may add, over
#: both assignment resolvers and every nested text: the size of the largest command the
#: gate reads at all (``paths.MAX_SCANNABLE_COMMAND_CHARS``). A separate call scope
#: resolves on a budget of its own of the same size.
SUBSTITUTION_BUDGET_CHARS = 20 * 1024
_SUBSTITUTION_REFUSAL = (
    f"variable substitutions adding more than {SUBSTITUTION_BUDGET_CHARS} characters"
)
_SUBSTITUTION_NOTE = (
    "a command whose variable substitutions add more than 20 KiB of text is refused;"
    " write the value out or split the command"
)
#: The budget's key in a call's views: an object no text or reader key equals.
_BUDGET = object()
#: The key of the call's separate scope (:func:`separate_call_scope`) in its views.
_SCOPE = object()


def _covered(added: int) -> bool:
    return True


def substitution_budget(key: Hashable) -> Callable[[int], bool]:
    """The charge for one resolution of *key* in the current gate call.

    A resolver calls it with the characters one substitution is about to add, before
    it builds them, and substitutes only on True. Past the budget every charge in the
    call answers False, so the use stays as written and the gate refuses the command.
    A *key* already resolved in this call adds nothing again: a text the floors
    resolve many times is counted once. Outside a call nothing is counted.
    """
    views = _CALL_VIEWS.get()
    if views is None:
        return _covered
    state = views.setdefault(_BUDGET, {"spent": 0, "seen": set()})
    first = key not in state["seen"]
    state["seen"].add(key)

    def charge(added: int) -> bool:
        if first and state["spent"] <= SUBSTITUTION_BUDGET_CHARS:
            state["spent"] += max(added, 0)
        return bool(state["spent"] <= SUBSTITUTION_BUDGET_CHARS)

    return charge


class _ScopeViews(dict[Hashable, Any]):
    """A call scope's memo over the call's: ``get``, ``setdefault``, ``in`` and ``[]``
    read through to *base* for a key not written here, writes stay here, and the budget
    is its own."""

    def __init__(self, base: dict[Hashable, Any]) -> None:
        super().__init__({_BUDGET: {"spent": 0, "seen": set()}})
        self._base = base

    def __missing__(self, key: Hashable) -> Any:
        return self._base[key]

    def __contains__(self, key: object) -> bool:
        return super().__contains__(key) or key in self._base

    def get(self, key: Hashable, default: Any = None) -> Any:
        return self[key] if key in self else default

    def setdefault(self, key: Hashable, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return self[key]


@contextlib.contextmanager
def separate_call_scope() -> Iterator[None]:
    """Inside a gate call, the body runs in the call's one scope of its own: an overlay
    on the call's memo (:class:`_ScopeViews`) kept for the rest of the call, so what a
    body adds never reaches the call's own reads and a later body reuses it, and a
    budget of its own: past it, a use the body resolves stays as written, and the call's
    own budget is left as it was. Outside a call, or inside that scope, it does nothing."""
    views = _CALL_VIEWS.get()
    if views is None or isinstance(views, _ScopeViews):
        yield
        return
    inner = dict.get(views, _SCOPE)
    if inner is None:
        inner = views[_SCOPE] = _ScopeViews(views)
    scope = _CALL_VIEWS.set(inner)
    try:
        yield
    finally:
        _CALL_VIEWS.reset(scope)


def substitution_budget_spent() -> bool:
    """Whether a resolver of the current gate call left a use unresolved for the budget."""
    views = _CALL_VIEWS.get()
    state = views.get(_BUDGET) if views is not None else None
    return state is not None and bool(state["spent"] > SUBSTITUTION_BUDGET_CHARS)
