"""Pure display policy for normalized dashboard snapshots.

assigned maps hands to output labels; live_axes lists freshly measured labels.
present maps hands to True, False or None (unknown, also the default).
eligible contains physically usable hands with usable input and neutral;
needs_calibration optionally identifies hands missing a Fixed device neutral.
blocking_error is the unresolved save/output error text for the active context.
"""

from collections.abc import Mapping


def _owners(snapshot):
    owners = snapshot.get('owners')
    if owners is not None:
        return tuple(h for h in ('left', 'right') if h in owners)
    owner = snapshot.get('owner')
    return (owner,) if owner in ('left', 'right') else ()


def hand_status(snapshot, hand) -> tuple[str, str]:
    """Return the controller card label and semantic severity."""
    present = snapshot['present'].get(hand)
    if present is None:
        return 'Checking', 'info'
    if not present:
        return 'Not Detected', 'warning'
    if snapshot['gyro_on'] and hand in _owners(snapshot):
        return 'Active', 'ok'
    return 'Idle', 'info'


def _notice_status(snapshot, notice, now):
    notices = (notice,) if isinstance(notice, Mapping) else notice or ()
    latest = {}
    for event in notices:
        if event['revision'] != snapshot['revision'] or event['at'] > now:
            continue
        group = 'lost' if event['kind'] == 'lost' else 'action'
        if group not in latest or event['at'] >= latest[group]['at']:
            latest[group] = event

    for group in ('action', 'lost'):
        event = latest.get(group)
        if not event or now >= event['at'] + event.get('ttl', 3.0):
            continue
        if group == 'lost' and not snapshot['gyro_on']:
            continue
        severity = 'warning' if event['kind'] in ('lost', 'rejected') else 'ok'
        return event['text'], severity
    return None


def select_status(snapshot, notice, now) -> tuple[str, str]:
    """Return one header (text, severity) using caller-supplied monotonic seconds.

    notice is None, an event, or a sequence of events. Each event carries kind
    (e.g. applied, rejected, lost), text, revision, at, and optional ttl in
    seconds (default 3). For equal timestamps the later item replaces its peer.
    Severity is one of info, ok, warning, error.
    """
    if snapshot.get('blocking_error'):
        return snapshot['blocking_error'], 'error'
    response = _notice_status(snapshot, notice, now)
    if response is not None:
        return response

    routes = snapshot['assigned']
    assigned = [hand for hand in ('left', 'right') if routes.get(hand)]
    if not assigned:
        return 'No axes assigned', 'info'
    if not snapshot['gyro_on']:
        return 'Gyro is off', 'info'

    present = snapshot['present']
    detected = [hand for hand in assigned if present.get(hand) is True]
    uncalibrated = snapshot.get('needs_calibration', ())
    ready = [hand for hand in detected if hand in snapshot['eligible'] and hand not in uncalibrated]
    if ready:
        active_ready = [hand for hand in _owners(snapshot) if hand in ready]
        if active_ready:
            owned_axes = {axis for hand in active_ready for axis in routes[hand]}
            live = [axis for axis in snapshot['live_axes'] if axis in owned_axes]
            if live:
                return ', '.join(live) + ': Live tilt', 'ok'
        return 'Ready', 'ok'

    if detected:
        hand = detected[0]
        if hand in uncalibrated:
            return f'Calibrate {hand} controller', 'warning'
        return f'Restore {hand} controller tracking', 'warning'
    if any(present.get(hand) is None for hand in assigned):
        return 'Checking', 'info'
    which = assigned[0] if len(assigned) == 1 else 'either'
    return f'Turn on {which} controller', 'warning'
