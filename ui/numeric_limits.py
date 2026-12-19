"""Limits the capture engine and workers apply to typed numeric settings.

A field outside these limits would be changed or refused by the engine while
the interface kept showing the typed number. tests/test_numeric_limits.py
compares the engine rows with applyLiveSetting.
"""

ENGINE_LIMITS = {
    'acquire_confidence': (0, 1),
    'acquisition_radius': (1, 1_000_000),
    'anchor_smoothing': (0, 0.98),
    'anchor_x': (-1, 1),
    'anchor_y': (-1, 1),
    'assistance_x': (0, 4),
    'assistance_y': (0, 4),
    'box_smoothing': (0, 0.95),
    'confidence': (0.01, 1),
    'controller_output_deadzone': (0, 0.5),
    'frame_skip': (0, 600),
    'input_units_per_pixel_x': (0.001, 1000),
    'input_units_per_pixel_y': (0.001, 1000),
    'kbm_curve': (0.2, 4),
    'kbm_deadzone': (0, 0.5),
    'kbm_sensitivity_x': (0.01, 100),
    'kbm_sensitivity_y': (0.01, 100),
    'kbm_smoothing_ms': (4, 100),
    'match_iou': (0.01, 1),
    'max_detections': (1, 5000),
    'max_step': (1, 1_000_000),
    'minimum_track_age': (1, 1_000_000),
    'monitor': (0, 32),
    'motion_compensation_auto_consensus': (0.001, 1_000_000),
    'motion_compensation_auto_max_rate': (0.001, 1_000_000),
    'motion_compensation_auto_min_tracks': (2, 1_000_000),
    'motion_compensation_auto_smoothing': (0, 0.999),
    'movement_smoothing': (0, 0.95),
    'nms_iou': (0.01, 1),
    'output_max_observation_age_ms': (1, 2000),
    'output_rate': (1, 1_000_000),
    'prediction_limit_ms': (1, 1_000_000),
    'preview_fps': (1, 120),
    'preview_quality': (30, 100),
    'region_height': (1, 1_000_000),
    'region_width': (1, 1_000_000),
    'region_x': (-1_000_000, 1_000_000),
    'region_y': (-1_000_000, 1_000_000),
    'retain_confidence': (0, 1),
    'retention_radius': (1, 1_000_000),
    'segmentation_mask_limit': (0, 128),
    'segmentation_mask_threshold': (0.01, 0.99),
    'smoothing': (0, 0.95),
    'switching': (0, 0.95),
    'virtual_controller_strength': (0, 64),
}

TYPED_LIMITS = {
    **ENGINE_LIMITS,
    'dataset_interval_ms': (100, 1_000_000),
    'dataset_jpeg_quality': (30, 100),
    'kmbox_a_product_id': (0, 65535),
    'kmbox_a_vendor_id': (0, 65535),
    'kmbox_net_port': (0, 65535),
}
