"""What number fields accept, and the range the engine can use.

People can type any number in a field, and the profile keeps it as typed. The
engine moves a number it cannot use, such as a confidence above 1, to the
nearest one it can. tests/test_numeric_limits.py compares the engine rows with
applyLiveSetting.
"""

TYPED_RANGE = (-1_000_000_000, 1_000_000_000)

ENGINE_LIMITS = {
    'acquire_confidence': (0, 1),
    'acquisition_radius': (1, 1_000_000),
    'anchor_smoothing': (0, 0.999),
    'anchor_x': (-1_000_000, 1_000_000),
    'anchor_y': (-1_000_000, 1_000_000),
    'assistance_x': (0, 1_000_000),
    'assistance_y': (0, 1_000_000),
    'box_smoothing': (0, 0.999),
    'confidence': (0.01, 1),
    'controller_output_deadzone': (0, 1),
    'frame_skip': (0, 1_000_000),
    'input_units_per_pixel_x': (1e-06, 1_000_000),
    'input_units_per_pixel_y': (1e-06, 1_000_000),
    'kbm_carry_ms': (0, 10_000),
    'kbm_curve': (0, 1_000_000),
    'kbm_deadzone': (0, 1),
    'kbm_sensitivity_x': (-1_000_000, 1_000_000),
    'kbm_sensitivity_y': (-1_000_000, 1_000_000),
    'kbm_smoothing_ms': (0, 10_000),
    'kbm_turn_ramp_ms': (0, 10_000),
    'kbm_trigger_ramp_ms': (0, 10_000),
    'match_iou': (0.01, 1),
    'max_detections': (1, 1_000_000),
    'max_step': (1, 1_000_000),
    'minimum_track_age': (1, 1_000_000),
    'monitor': (0, 32),
    'motion_compensation_auto_consensus': (0.001, 1_000_000),
    'motion_compensation_auto_max_rate': (0.001, 1_000_000),
    'motion_compensation_auto_min_tracks': (2, 1_000_000),
    'motion_compensation_auto_smoothing': (0, 0.999),
    'movement_smoothing': (0, 0.999),
    'nms_iou': (0.01, 1),
    'output_max_observation_age_ms': (1, 1_000_000),
    'output_rate': (1, 1_000_000),
    'prediction_limit_ms': (1, 1_000_000),
    'preview_fps': (1, 1_000_000),
    'preview_quality': (1, 100),
    'region_height': (1, 1_000_000),
    'region_width': (1, 1_000_000),
    'region_x': (-1_000_000, 1_000_000),
    'region_y': (-1_000_000, 1_000_000),
    'retain_confidence': (0, 1),
    'retention_radius': (1, 1_000_000),
    'segmentation_mask_limit': (0, 1_000_000),
    'segmentation_mask_threshold': (0.01, 0.99),
    'smoothing': (0, 0.999),
    'switching': (0, 0.999),
    'virtual_controller_strength': (0, 1_000_000),
    'dataset_interval_ms': (1, 1_000_000),
    'dataset_jpeg_quality': (1, 100),
}

# Sliders stay inside these ranges. Typing does not.
SLIDER_LIMITS = {
    **ENGINE_LIMITS,
    'dataset_export_val_split': (0.01, 0.5),
    'desktop_overlay_opacity': (15, 100),
    'desktop_overlay_scale': (0.25, 8),
    'kmbox_a_product_id': (0, 65535),
    'kmbox_a_vendor_id': (0, 65535),
    'kmbox_net_port': (0, 65535),
}


def nearest(value, low, high):
    return max(low, min(high, value))
