"""Frame-rate limits shared by the profile, editor and native command bridge."""

SOURCE_CAPTURE_RATE = 0
MAX_FRAME_RATE = 2_147_483_647  # Matches the native engine's signed int.
FRAME_RATE_FIELDS = frozenset(("capture_fps", "inference_fps"))


def valid_frame_rate(value: object, *, allow_source_rate: bool = False) -> bool:
    minimum = SOURCE_CAPTURE_RATE if allow_source_rate else 1
    return type(value) is int and minimum <= value <= MAX_FRAME_RATE
