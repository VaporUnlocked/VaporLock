"""Coverage and evidence reporting for Magic Auto-Tune profile reviews."""

from collections.abc import Mapping
from dataclasses import fields
from math import isfinite


# Each setting belongs to exactly one rule. Requiring exact coverage also catches
# a rename or addition before an older tuner writes a misleading report.
_GROUPS = {
    "profile": "profile_name",
    "model": "model_path use_model_confidence",
    "capture_choice": """
        capture_source monitor video_device video_file video_full_frame
        region_x region_y region_width region_height require_native_pixels
    """,
    "privacy": "capture_privacy_masks",
    "inference": """
        provider capture_fps inference_fps frame_skip ort_intra_op_threads ort_inter_op_threads
        inference_dml_device inference_cuda_device inference_trt_device inference_cpu_placement
        cuda_graph_replay trt_native_graph_replay gpu_capture cuda_preprocess
    """,
    "detection": """
        confidence nms_iou nms_enabled nms_class_agnostic model_output_format
        model_coordinate_units max_detections resize_mode acquire_confidence retain_confidence
    """,
    "target_choice": """
        class_filter model_class_aliases exclusion_zones strategy fov_shape
        snap_bypasses_confirmation anchor_mode anchor_x anchor_y watchlist class_policies
    """,
    "tracking": """
        match_iou track_retention_ms smoothing box_smoothing anchor_smoothing anchor_settle_radius
        acquisition_radius near_radius snap_radius retention_radius switching lock_persistence_ms
        minimum_track_age near_candidate_wait_ms lost_target_timeout_ms occlusion_grace_ms
        occlusion_reacquire_radius
    """,
    "tracking_legacy": "max_missed lost_target_timeout occlusion_grace_frames",
    "prediction_choice": "predict_lost occlusion_handling",
    "prediction": """
        prediction_lead_ms prediction_limit_ms prediction_max_speed prediction_max_acceleration
        prediction_max_distance prediction_noise_floor
    """,
    "activation": """
        movement_enabled activation_mode activation_key quick_release_key activation_source
        controller_slot controller_binding manual_target_lock_enabled manual_lock_source
        manual_lock_key manual_lock_controller_binding
    """,
    "trigger": "controller_trigger_press controller_trigger_release",
    "aim_strength": "assistance_x assistance_y",
    "scale": "input_units_per_pixel_x input_units_per_pixel_y",
    "motion": """
        gain max_step deadzone movement_smoothing output_rate output_max_observation_age_ms max_speed
    """,
    "axis_choice": "invert_x invert_y response_curve",
    "crosshair": "crosshair_calibration aim_reference_x aim_reference_y",
    "crosshair_choice": "crosshair_enabled aim_reference",
    "compensation_choice": """
        motion_compensation_enabled motion_compensation_activation_mode motion_compensation_activation_key
        motion_compensation_mode motion_compensation_library motion_compensation_preset
    """,
    "compensation": """
        motion_compensation_vertical motion_compensation_horizontal motion_compensation_strength
        motion_compensation_auto_min_tracks motion_compensation_auto_consensus
        motion_compensation_auto_smoothing motion_compensation_auto_max_rate
    """,
    "action": """
        event_action_enabled event_action_requires_activation event_action_mode
        event_action_button event_action_cooldown_ms
    """,
    "output_choice": """
        output_transport virtual_mouse_opt_in controller_output_opt_in virtual_controller_mode
        virtual_controller_identity virtual_controller_stick virtual_controller_manual_priority
        kbm_toggle_key kbm_bindings kbm_sensitivity_x kbm_sensitivity_y kbm_curve
        kbm_deadzone kbm_smoothing_ms kbm_carry_ms kbm_turn_ramp_ms kbm_trigger_ramp_ms kbm_invert_y kbm_block_input
    """,
    "stick": "controller_output_deadzone virtual_controller_strength",
    "hardware": """
        hardware_serial_port hardware_serial_baud kmbox_net_address kmbox_net_port kmbox_net_device_code
        kmbox_a_library_path kmbox_a_vendor_id kmbox_a_product_id
    """,
    "appearance": """
        preview_enabled preview_fps preview_quality preview_lossless overlay_enabled overlay_boxes
        overlay_motion overlay_fov overlay_segmentation_masks
    """,
    "mask": "segmentation_mask_limit segmentation_mask_threshold",
    "hotkey": """
        hotkey_start_stop hotkey_emergency_stop hotkey_next_profile
        hotkey_toggle_target_lock hotkey_save_screenshot hotkey_calibration hotkey_profile_1
        hotkey_profile_1_target hotkey_profile_2 hotkey_profile_2_target hotkey_profile_3
        hotkey_profile_3_target
    """,
    "api": "local_api_enabled local_api_lan_enabled local_api_port",
    "collection": """
        dataset_enabled true_capture_enabled dataset_capture_confidence_enabled dataset_capture_width dataset_capture_height
        dataset_directory dataset_min_confidence dataset_interval_ms dataset_max_images dataset_max_mib
        dataset_capture_requires_activation dataset_jpeg_quality
    """,
}


def _index_rules():
    rules = {}
    for group, names in _GROUPS.items():
        for name in names.split():
            if name in rules:
                raise ValueError(f"Duplicate auto-tune rule for {name}")
            rules[name] = group
    return rules


FIELD_RULES = _index_rules()

# User choices can be checked explicitly (e.g. output transport actually worked),
# but calibration must never replace them as a side effect of a better drill score.
_CHOICES = {
    "profile": "The profile copy receives its own name when saved.",
    "model": "The selected model defines which detections the user wants to evaluate.",
    "capture_choice": "The selected source, area, and input format define the intended view.",
    "privacy": "The user chooses which areas to hide from capture.",
    "target_choice": "The user chooses the target classes, area, and desired aim point.",
    "prediction_choice": "The profile specifies the desired behavior when visibility changes.",
    "activation": "The user chooses when assistance runs and which controls activate it.",
    "aim_strength": "The profile specifies the desired strength on each axis.",
    "axis_choice": "The user chooses the axis directions and response curve.",
    "crosshair_choice": "The user chooses the reference point for aiming.",
    "compensation_choice": "The user selects the compensation mode and how it is activated.",
    "action": "The user chooses actions and their timing.",
    "output_choice": "The selected output device and its permissions belong to the user.",
    "hardware": "Connection details come from the user's hardware configuration.",
    "appearance": "The user chooses the visible details, preview quality, and colors.",
    "hotkey": "Keyboard assignments follow the user's controls.",
    "api": "Network access and port selection belong to the user.",
    "collection": "The user sets collection conditions, image size, and storage limits.",
}

_NEEDS_EVIDENCE = {
    "scale": "Mouse scale requires a repeatable camera displacement on this axis.",
    "motion": "A completed motion comparison is required to evaluate this setting.",
    "tracking": "A scored drill must exercise this tracking setting.",
    "tracking_legacy": "The selector uses the profile's millisecond duration after loading.",
    "prediction": "A moving-target drill must cover the selected prediction setting.",
    "inference": "Evaluating this setting requires timing the selected model on the capture device.",
    "detection": "Detection tuning requires a matching model and labeled validation examples.",
    "crosshair": "A crosshair reference measurement is required for this optic.",
    "trigger": "Trigger thresholds require a measurement from a physical controller.",
    "stick": "Stick response requires a controller turn-rate and dead-zone measurement.",
    "compensation": "Compensation requires a separate drift recording.",
    "mask": "Mask accuracy requires segmentation output and labeled masks.",
}

_TUNED_REASONS = {
    "scale": "The value comes from measured camera displacement on this axis.",
    "motion": "The motion comparison selected this value for the measured camera response.",
    "tracking": "The targeting drill comparison selected this tracking value.",
    "prediction": "The moving-target comparison selected this prediction value.",
    "inference": "The hardware benchmark selected this value for the active pipeline.",
    "stick": "The controller response measurement selected this value.",
}


def _missing_evidence(group, get_setting):
    if group == "stick" and get_setting("output_transport") != "virtual-xbox":
        return "This profile uses another output device. Stick response applies to Xbox One output."
    if group == "compensation" and not get_setting("motion_compensation_enabled"):
        return "Compensation is disabled in this profile."
    if group == "mask" and not get_setting("overlay_segmentation_masks"):
        return "Segmentation masks are disabled in this profile."
    return _NEEDS_EVIDENCE[group]


def field_report(settings, changes, verified_fields=()):
    """Describe accepted changes against the original complete profile, without serializing values.

    The caller supplies only changes that passed its comparison and field names
    it explicitly checked. Merely loading a field is never evidence of a check.
    """
    if isinstance(settings, Mapping):
        names = tuple(settings)
        get_setting = settings.__getitem__
    else:
        names = tuple(item.name for item in fields(settings))
        get_setting = lambda name: getattr(settings, name)
    if set(names) != FIELD_RULES.keys():
        missing_rules = set(names).difference(FIELD_RULES)
        stale_rules = FIELD_RULES.keys() - set(names)
        raise ValueError(f"Profile field coverage mismatch (missing rules {sorted(missing_rules)}, "
                         f"stale rules {sorted(stale_rules)})")
    if isinstance(verified_fields, str):
        raise ValueError("Pass individual verified field names as a collection")
    verified = set(verified_fields)
    if (set(changes) | verified) - FIELD_RULES.keys():
        raise ValueError("Auto-tune evidence refers to an unknown profile setting")

    result = []
    for name in names:
        group = FIELD_RULES[name]
        if name in changes:
            original = get_setting(name)
            candidate = changes[name]
            # JSON permits whole numbers in floating-point profile fields.
            both_numeric = type(original) in (int, float) and type(candidate) in (int, float)
            if ((type(candidate) is not type(original) and not both_numeric)
                    or (type(candidate) is float and not isfinite(candidate))):
                raise ValueError(f"Invalid auto-tune result type or value for {name}")
            if candidate != original:
                if group not in _TUNED_REASONS:
                    raise ValueError(f"Auto-tune has no measurement rule to change {name}")
                result.append(dict(field=name, status="tuned", reason=_TUNED_REASONS[group]))
                continue
        if name in verified:
            status, reason = "verified", "The run explicitly checked the existing value."
        elif group in _CHOICES:
            status, reason = "kept by choice", _CHOICES[group]
        else:
            status, reason = "could not measure", _missing_evidence(group, get_setting)
        result.append(dict(field=name, status=status, reason=reason))
    return result
