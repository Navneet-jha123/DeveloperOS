"""Task lifecycle state machine.

The transition table is the single source of truth for which status changes are
legal. The repository layer never writes a status directly; it always consults
:func:`validate_transition`, which keeps the API, the reconciliation routine and
the execution worker consistent.

M01 additions
-------------
``DISPATCHED`` and ``WAITING_FOR_DEVICE`` were introduced for remote execution:

* ``DISPATCHED`` — the agent accepted the prompt and OpenCode is working, but no
  step event has arrived yet. Without it, "prompt lost in transit" and "prompt
  running" are indistinguishable.
* ``WAITING_FOR_DEVICE`` — the laptop could not be reached. ``WAITING_FOR_NETWORK``
  means the *executor* has no network; this means the *control channel* has no
  executor. Conflating them would make "laptop asleep" look like a broken task.

Terminal states (``COMPLETED``, ``FAILED``, ``CANCELLED``) have no outgoing
transitions. ``INTERRUPTED`` can only be resolved deliberately by a human, never
by an automatic retry.
"""

from __future__ import annotations

from app.core.enums import TaskStatus as S
from app.core.errors import InvalidTransitionError

TASK_TRANSITIONS: dict[S, frozenset[S]] = {
    S.CREATED: frozenset(
        {S.QUEUED, S.PLANNING, S.CANCELLED, S.WAITING_FOR_NETWORK, S.WAITING_FOR_DEVICE}
    ),
    S.QUEUED: frozenset(
        {
            S.PLANNING,
            S.DISPATCHED,
            S.RUNNING,
            S.CANCELLED,
            S.WAITING_FOR_NETWORK,
            S.WAITING_FOR_DEVICE,
            S.INTERRUPTED,
        }
    ),
    S.PLANNING: frozenset(
        {
            S.QUEUED,
            S.DISPATCHED,
            S.RUNNING,
            S.WAITING_FOR_APPROVAL,
            S.FAILED,
            S.CANCELLED,
            S.WAITING_FOR_NETWORK,
            S.WAITING_FOR_DEVICE,
            S.INTERRUPTED,
        }
    ),
    S.WAITING_FOR_APPROVAL: frozenset({S.PLANNING, S.QUEUED, S.CANCELLED, S.FAILED}),
    S.WAITING_FOR_DEVICE: frozenset({S.QUEUED, S.DISPATCHED, S.CANCELLED, S.FAILED}),
    S.DISPATCHED: frozenset(
        {S.RUNNING, S.FAILED, S.CANCELLED, S.INTERRUPTED, S.QUEUED, S.WAITING_FOR_DEVICE}
    ),
    S.RUNNING: frozenset(
        {S.VERIFYING, S.COMPLETED, S.FAILED, S.CANCELLED, S.INTERRUPTED, S.WAITING_FOR_APPROVAL}
    ),
    S.VERIFYING: frozenset({S.COMPLETED, S.FAILED, S.CANCELLED, S.INTERRUPTED}),
    S.WAITING_FOR_NETWORK: frozenset({S.QUEUED, S.PLANNING, S.RUNNING, S.CANCELLED, S.FAILED}),
    S.INTERRUPTED: frozenset({S.QUEUED, S.CANCELLED, S.FAILED}),
    S.COMPLETED: frozenset(),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
}

TERMINAL_STATES: frozenset[S] = frozenset({S.COMPLETED, S.FAILED, S.CANCELLED})

# Statuses that mean "a process may be holding this task right now". These are
# the ones reconciled on startup.
IN_FLIGHT_STATES: frozenset[S] = frozenset(
    {S.RUNNING, S.VERIFYING, S.PLANNING, S.DISPATCHED}
)

CANCELLABLE_STATES: frozenset[S] = frozenset(
    status for status in S if status not in TERMINAL_STATES and status is not S.INTERRUPTED
)


def allowed_transitions(status: S | str) -> list[S]:
    """Return the legal next statuses for ``status``, in declaration order."""
    current = S(status)
    allowed = TASK_TRANSITIONS.get(current, frozenset())
    return [candidate for candidate in S if candidate in allowed]


def can_transition(current: S | str, target: S | str) -> bool:
    return S(target) in TASK_TRANSITIONS.get(S(current), frozenset())


def validate_transition(current: S | str, target: S | str) -> None:
    """Raise :class:`InvalidTransitionError` if the change is not permitted."""
    current_status, target_status = S(current), S(target)
    if current_status == target_status:
        raise InvalidTransitionError(
            f"Task is already in status {current_status.value}",
            details={"from": current_status.value, "to": target_status.value},
        )
    if not can_transition(current_status, target_status):
        raise InvalidTransitionError(
            f"Cannot move task from {current_status.value} to {target_status.value}",
            details={
                "from": current_status.value,
                "to": target_status.value,
                "allowed": [s.value for s in allowed_transitions(current_status)],
            },
        )


def can_cancel(status: S | str) -> bool:
    return S(status) in CANCELLABLE_STATES
