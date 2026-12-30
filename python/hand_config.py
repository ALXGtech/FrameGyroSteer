"""Offline conversion of one FrameGyroSteer configuration to hand routes."""
from copy import deepcopy

import multi

_HANDS = ('left', 'right')
_SIDES = ('Left', 'Right')


class RoutingConflict(ValueError):
    """A record needs an explicit choice from options (in Left, Right stick order)."""

    def __init__(self, hand, component, options):
        self.hand = hand
        self.component = component
        self.options = tuple(options)
        super().__init__(f'{hand}.{component}: choose from {self.options!r}')


def _resolve(hand, component, candidates, choices, default):
    options = tuple(dict.fromkeys(candidates))
    if len(options) < 2:
        return options[0] if options else default
    choice = choices.pop(component, None)
    if choice not in options:
        raise RoutingConflict(hand, component, options)
    return choice


def validate_v5(config):
    def fields(value, keys, label):
        if not isinstance(value, dict) or set(value) != set(keys):
            raise ValueError('Unexpected fields: ' + label)

    fields(config, ('schema_version', 'selected_hand', 'output_mode', 'hands', 'axes', 'routes'), 'config')
    if type(config['schema_version']) is not int or config['schema_version'] != 5:
        raise ValueError('Expected schema version 5')
    fields(config['routes'], _HANDS, 'routes')
    if not isinstance(config['axes'], dict):
        raise ValueError('Unexpected fields: axes')
    axis_keys = set(config['axes'])
    if not set(multi.MOTION_AXES).issubset(axis_keys) or not axis_keys.issubset(set(multi.ALL_AXES)):
        raise ValueError('Unexpected fields: axes')

    # Reuse v4 checks for metadata, modes and tuning. Route membership is a v5
    # property; the validation-only v4 view does not activate either Z output.
    sticks = {}
    for hand, route in config['routes'].items():
        fields(route, ('axes', 'activation', 'grip_mode', 'neutral_mode'), hand)
        fields(route['axes'], 'XYZ', hand + '.axes')
        seen_joy = set()
        for component, output in route['axes'].items():
            if output in (None, 'Left_' + component, 'Right_' + component):
                continue
            if output in multi.JOY_AXES:
                if output in seen_joy:
                    raise ValueError(f'Duplicate {hand} Virtual Joy destination: {output!r}')
                if output not in config['axes']:
                    raise ValueError(f'Missing tuning for Virtual Joy axis: {output!r}')
                seen_joy.add(output)
                continue
            raise ValueError(f'Invalid {hand}.{component} destination: {output!r}')
        sticks[hand.title()] = dict(source=hand, activation=route['activation'],
                                    grip_mode=route['grip_mode'], neutral_mode=route['neutral_mode'])
    motion_axes = {}
    for output, tuning in config['axes'].items():
        if not isinstance(tuning, dict) or 'enabled' in tuning:
            raise ValueError('Invalid v5 tuning: ' + output)
        entry = dict(tuning, enabled=False)
        if output in multi.MOTION_AXES:
            motion_axes[output] = entry
        else:
            multi.validate_axis_tuning(output, entry, 4)
    legacy = dict(config, schema_version=4, axes=motion_axes, sticks=sticks)
    del legacy['routes']
    multi.validate(legacy)
    return config


def convert_config(config, choices_by_hand) -> dict:
    """Return an independent v5 config. Pass {} when there are no conflicts.

    choices_by_hand[hand][component] selects one RoutingConflict.options entry
    for this record. X/Y/Z take an output string, e.g. 'Right_X'; 'activation'
    takes an (activation, grip_mode) tuple, e.g. ('bumper', 'toggle');
    'neutral_mode' takes 'grip' or 'calibrated'. Unused choices are errors.
    """
    version = config.get('schema_version') if isinstance(config, dict) else None
    if type(version) is not int or version not in (1, 2, 3, 4, 5):
        raise ValueError('Unsupported configuration version')
    if (not isinstance(choices_by_hand, dict) or
            any(h not in _HANDS or not isinstance(c, dict) for h, c in choices_by_hand.items())):
        raise ValueError('Expected a dictionary of choices per hand')
    if version == 5:
        validate_v5(config)
        if any(choices_by_hand.values()):
            raise ValueError('Unused choices for v5 config')
        return deepcopy(config)

    new = multi.migrate(config)  # Validated, independent v4 copy.
    sticks = new.pop('sticks')
    routes = {}
    for hand in _HANDS:
        choices = choices_by_hand.get(hand, {}).copy()
        sides = [s for s in _SIDES if sticks[s]['source'] == hand]
        axes = {}
        for component in 'XYZ':
            outputs = [s + '_' + component for s in sides]
            axes[component] = _resolve(hand, component, (o for o in outputs if new['axes'][o]['enabled']),
                                       choices, None)

        # V1 stored modes per physical hand, before stick routes existed.
        modes = [sticks[s] for s in sides] if version != 1 else []
        metadata = new['hands'][hand]
        activation, grip = _resolve(hand, 'activation', ((m['activation'], m['grip_mode']) for m in modes),
                                    choices, ('grip', metadata['grip_mode']))
        neutral = _resolve(hand, 'neutral_mode', (m['neutral_mode'] for m in modes),
                           choices, metadata['neutral_mode'])
        if choices:
            raise ValueError(f'Unused choices for {hand}: {tuple(choices)!r}')
        routes[hand] = dict(axes=axes, activation=activation, grip_mode=grip, neutral_mode=neutral)
    new['axes'] = {o: {k: v for k, v in axis.items() if k != 'enabled'} for o, axis in new['axes'].items()}
    new.update(schema_version=5, routes=routes)
    return new
