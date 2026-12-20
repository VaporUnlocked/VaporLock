"""Closed settings for mouse and keyboard conversion to the virtual controller.

Names and defaults match app/KeyboardMousePad.h. Any finite number is accepted;
the native engine moves one it cannot use to the nearest usable value. It never
applies part of a binding list.
"""
import math

CONTROLS = (
    ('a', 'A button'), ('b', 'B button'), ('x', 'X button'), ('y', 'Y button'),
    ('left_shoulder', 'Left bumper'), ('right_shoulder', 'Right bumper'),
    ('left_trigger', 'Left trigger'), ('right_trigger', 'Right trigger'),
    ('left_thumb', 'Left stick click'), ('right_thumb', 'Right stick click'),
    ('back', 'View button'), ('start', 'Menu button'),
    ('dpad_up', 'D-pad up'), ('dpad_down', 'D-pad down'),
    ('dpad_left', 'D-pad left'), ('dpad_right', 'D-pad right'),
    ('move_up', 'Move forward'), ('move_down', 'Move back'),
    ('move_left', 'Move left'), ('move_right', 'Move right'), ('walk', 'Walk (half speed)'),
)
KEY_TITLES = {
    'none': 'Not used', 'mouse_left': 'Left mouse button', 'mouse_right': 'Right mouse button',
    'mouse_middle': 'Middle mouse button', 'mouse4': 'Mouse Button 4', 'mouse5': 'Mouse Button 5',
    'wheel_up': 'Mouse wheel up', 'wheel_down': 'Mouse wheel down', 'space': 'Space', 'shift': 'Left Shift',
    'right_shift': 'Right Shift', 'control': 'Left Control', 'right_control': 'Right Control', 'tab': 'Tab',
    'escape': 'Escape', 'enter': 'Enter', 'backspace': 'Backspace', 'caps_lock': 'Caps Lock', 'up': 'Up arrow',
    'down': 'Down arrow', 'left': 'Left arrow', 'right': 'Right arrow', 'insert': 'Insert', 'delete': 'Delete',
    'home': 'Home', 'end': 'End', 'page_up': 'Page Up', 'page_down': 'Page Down', 'grave': 'Grave accent (`)',
    'pause': 'Pause',
    **{key: key.upper() for key in 'abcdefghijklmnopqrstuvwxyz0123456789'},
    **{f'f{number}': f'F{number}' for number in range(1, 13)},
}
KEYS = tuple(KEY_TITLES)
TOGGLE_KEYS = tuple(key for key in KEYS if key != 'none' and not key.startswith(('mouse', 'wheel')))
FULL_TILT_COUNTS = 8000.0  # Mouse counts per second at sensitivity 1.
DEFAULT_BINDINGS = (
    'a=space;b=c;x=r;y=wheel_up;left_shoulder=q;right_shoulder=e;left_thumb=shift;right_thumb=v;'
    'back=tab;start=escape;dpad_up=1;dpad_down=2;dpad_left=3;dpad_right=4;left_trigger=mouse_right;'
    'right_trigger=mouse_left;move_up=w;move_down=s;move_left=a;move_right=d;walk=control')

# field: slider minimum, slider maximum, default, title, help
NUMBERS = {
    'kbm_sensitivity_x': (.01, 100.0, 1.0, 'Mouse sensitivity X',
        'How far the stick moves for the same horizontal mouse speed.'),
    'kbm_sensitivity_y': (.01, 100.0, 1.0, 'Mouse sensitivity Y',
        'How far the stick moves for the same vertical mouse speed.'),
    'kbm_curve': (.2, 4.0, 1.0, 'Mouse curve',
        'One is proportional. Lower values strengthen small movements. Higher values soften them.'),
    'kbm_deadzone': (0.0, .5, 0.0, 'Game dead zone',
        "Stick radius the game ignores. Small mouse movements start just outside it. Raise it if slow movement does nothing, and lower it if slow movement jumps."),
    'kbm_smoothing_ms': (4, 100, 16, 'Mouse smoothing',
        'Time used to measure mouse speed. Lower values respond sooner. Higher values look smoother.'),
    'kbm_carry_ms': (0, 500, 150, 'Fast flick carry-over',
        'A stick can only turn so fast. Movement beyond that is finished right after, up to this long. Zero drops it.'),
    'kbm_turn_ramp_ms': (0, 1000, 0, 'Game turn build-up',
        'Time the game takes to reach its top turning speed. Turning lost meanwhile is added back. Zero is for games that turn at full speed at once.'),
    'kbm_trigger_ramp_ms': (0, 500, 100, 'Trigger pull time',
        'Time a click takes to pull LT or RT from 0 to 100%. Releasing drops to 0 at once. Zero pulls fully at once.'),
}
SWITCHES = {
    'kbm_invert_y': (False, 'Invert vertical mouse', 'Moving the mouse up looks down.'),
    'kbm_block_input': (True, 'Send only controller input',
        'Block standard mouse input and mapped keys during conversion. Mouse actions on lock pause too. Alt and Windows shortcuts still work. In games that read devices directly, select controller-only input.'),
}
FIELDS = (*NUMBERS, *SWITCHES, 'kbm_bindings', 'kbm_toggle_key')


def parse_bindings(text):
    """Return a complete control-to-key mapping or raise without a partial result."""
    if type(text) is not str or len(text) > 1024:
        raise ValueError('Invalid key assignments.')
    names = {name for name, _title in CONTROLS}
    result = {}
    for item in text.removesuffix(';').split(';') if text else ():
        control, separator, key = item.partition('=')
        if not separator or control not in names or control in result or key not in KEY_TITLES:
            raise ValueError('Invalid key assignments.')
        result[control] = key
    return {name: result.get(name, 'none') for name, _title in CONTROLS}


def format_bindings(bindings):
    return ';'.join(f'{name}={bindings.get(name, "none")}' for name, _title in CONTROLS)


def validate(values):
    """Validate whichever conversion fields are present."""
    for field, (_low, _high, default, *_copy) in NUMBERS.items():
        value = values.get(field, default)
        allowed = (int,) if type(default) is int else (int, float)
        if type(value) not in allowed or not math.isfinite(value):
            raise ValueError('Invalid mouse and keyboard conversion value.')
    for field, (default, *_copy) in SWITCHES.items():
        if type(values.get(field, default)) is not bool:
            raise ValueError('Invalid mouse and keyboard conversion value.')
    if values.get('kbm_toggle_key', 'f8') not in TOGGLE_KEYS:
        raise ValueError('Invalid conversion toggle key.')
    bindings = parse_bindings(values.get('kbm_bindings', DEFAULT_BINDINGS))
    if 'kbm_toggle_key' in values and 'kbm_bindings' in values and values['kbm_toggle_key'] in bindings.values():
        raise ValueError('The conversion toggle key is also assigned to a controller button. Choose another key.')


def calibrated(result, counts_per_turn, sensitivity_x, sensitivity_y):
    """Settings that make camera speed follow the mouse, from measured turns."""
    full, half = result['full_ms'], result['half_ms']
    if not (math.isfinite(full) and math.isfinite(half) and full >= 100 and half > full * 1.05 and counts_per_turn > 0):
        raise ValueError('These turn times do not fit together. Run the calibration again.')
    horizontal = FULL_TILT_COUNTS * full / 1000 / counts_per_turn
    ratio = sensitivity_y / sensitivity_x if sensitivity_x else 1.0
    # A game that squares the stick turns at a quarter speed at half tilt.
    # The inverse exponent makes its camera speed proportional again.
    return {'kbm_deadzone': round(result['deadzone'], 4), 'kbm_curve': round(1 / math.log2(half / full), 4),
            'kbm_sensitivity_x': round(horizontal, 4), 'kbm_sensitivity_y': round(horizontal * ratio, 4)}


def launch_arguments(settings):
    """Use the same validated field names for launch and live changes."""
    if settings.output_transport != 'virtual-xbox' or settings.virtual_controller_mode != 'keyboard-mouse':
        return []
    validate(vars(settings))
    arguments = []
    for field in FIELDS:
        value = getattr(settings, field)
        arguments += ['--aim-setting', f'{field}={int(value) if type(value) is bool else value}']
    return arguments
