"""Coverage and evidence reporting for Magic Auto-Tune profile reviews."""

from collections.abc import Mapping
from dataclasses import fields
from math import isfinite


# Each setting belongs to exactly one rule. Requiring exact coverage also catches
# a rename or addition before an older tuner writes a misleading report.
_GROUPS = {
    "profile": "profile_name",
    "model": "model_path",
    "cloud_project": """
        cloud_project cloud_output cloud_run_name cloud_mode cloud_initial_model cloud_checkpoint
        cloud_recipe_preset cloud_recipe_overrides cloud_import_split
    """,
    "cloud_training": "cloud_epochs cloud_batch cloud_patience cloud_device cloud_annotation_device",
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
    """,
    "stick": "controller_output_deadzone virtual_controller_strength",
    "hardware": """
        hardware_serial_port hardware_serial_baud kmbox_net_address kmbox_net_port kmbox_net_device_code
        kmbox_a_library_path kmbox_a_vendor_id kmbox_a_product_id
    """,
    "appearance": """
        preview_enabled preview_fps preview_quality preview_lossless overlay_enabled overlay_boxes
        overlay_motion overlay_fov overlay_segmentation_masks desktop_overlay_enabled
        desktop_overlay_opacity desktop_overlay_labels desktop_overlay_status desktop_overlay_motion
        desktop_overlay_visible desktop_overlay_layout desktop_overlay_scale desktop_overlay_capture_bounds
        desktop_overlay_palette desktop_overlay_track_color desktop_overlay_selected_color desktop_overlay_fov_color
        desktop_overlay_text_color
    """,
    "mask": "segmentation_mask_limit segmentation_mask_threshold",
    "hotkey": """
        hotkey_start_stop hotkey_toggle_overlay hotkey_emergency_stop hotkey_next_profile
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
    "annotation_choice": """
        dataset_annotation_model dataset_annotation_additional_models dataset_annotation_additive
        dataset_annotation_replace dataset_annotation_delete_unannotated dataset_review_approval_key
        dataset_review_class_slots dataset_export_val_split ultralytics_annotation_model
        ultralytics_annotation_additional_models ultralytics_image_limit
    """,
    "annotation": """
        dataset_annotation_batch dataset_annotation_provider dataset_annotation_passes
        dataset_annotation_confidence dataset_annotation_iou dataset_annotation_nms_iou
        ultralytics_annotation_provider ultralytics_annotation_passes ultralytics_annotation_confidence
        ultralytics_annotation_iou ultralytics_annotation_nms_iou
    """,
    "augmentation": """
        dataset_effects_enabled dataset_effects_extra_copies dataset_effects_copies dataset_effects_strength
        dataset_effects_blur dataset_effects_colour dataset_effects_exposure dataset_effects_noise
        dataset_effects_compression ultralytics_effects_enabled ultralytics_effects_extra_copies
        ultralytics_effects_copies ultralytics_effects_strength ultralytics_effects_blur
        ultralytics_effects_colour ultralytics_effects_exposure ultralytics_effects_noise
        ultralytics_effects_compression
    """,
    "account": "ultralytics_owner ultralytics_dataset ultralytics_key_protected ultralytics_output_directory",
    "training_choice": """
        training_base_model training_dataset training_name training_platform_project training_pretrained
        training_seed training_deterministic training_fraction training_export_onnx training_dynamic_onnx
        training_extra_arguments
    """,
    "training": """
        training_epochs training_imgsz training_batch training_device training_workers training_patience
        training_optimizer training_lr0 training_lrf training_weight_decay training_warmup_epochs
        training_close_mosaic training_cache training_amp training_cos_lr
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
    "cloud_project": "The user chooses the project, data split, and training recipe.",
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
    "annotation_choice": "The user controls the annotation workflow, review, and export policy.",
    "augmentation": "The user chooses which image variations belong in the training dataset.",
    "account": "The account and project connection are managed separately.",
    "training_choice": "The user chooses the training data, run identity, and export requirements.",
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
    "annotation": "Annotation settings require a reviewed validation set and a separate annotation run.",
    "cloud_training": "This setting requires a .cloud training or annotation benchmark.",
    "training": "This setting requires a training or validation run on the selected dataset.",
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
