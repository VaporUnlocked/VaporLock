"""Trigger hysteresis contract shared by settings and the input tester."""
from numeric_limits import nearest


def validate_thresholds(press, release):
    # Raw readings are 0..255. Zero is deliberately excluded as a threshold:
    # press=0 arms at rest and release=0 can never release under '< release'.
    # Any whole number can be typed; readings use the nearest usable pair.
    if type(press) is not int or type(release) is not int:
        raise ValueError('Use whole numbers for the trigger thresholds.')
    press = nearest(press, 1, 255)
    return press, nearest(release, 1, press)


class TriggerLatch:
    def __init__(self):
        self.identity = None
        self.down = False

    def sample(self, value, press=30, release=30, identity=None):
        press, release = validate_thresholds(press, release)
        key = (identity, press, release)
        if value is None:
            self.identity, self.down = None, False
            return False
        if key != self.identity:
            self.identity, self.down = key, False
        self.down = value >= (release if self.down else press)
        return self.down
