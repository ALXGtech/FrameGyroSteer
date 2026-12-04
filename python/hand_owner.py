"""Exclusive hand ownership for one input poll, independent of output routes."""


def resolve_owner(previous, edges, eligible, releases) -> str | None:
    """Resolve current-context (hand, timestamp) press edges, never held levels.

    eligible and releases are sets of hand names. On a context reset the caller
    discards previous ownership and queued edges together.
    """
    retained = previous if previous in eligible and previous not in releases else None
    presses = [(hand, at) for hand, at in edges if hand in eligible]
    if not presses:
        return retained

    latest = max(at for _, at in presses)
    winners = {hand for hand, at in presses if at == latest}
    if len(winners) != 1:
        return retained
    winner, = winners
    return None if winner in releases else winner
