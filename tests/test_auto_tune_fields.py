import json
import sys
import unittest
from collections import Counter
from dataclasses import asdict, fields
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from auto_tune_fields import FIELD_RULES, field_report
from vapor_lock_gui import Settings


class AutoTuneFieldReportTests(unittest.TestCase):
    def test_rules_cover_the_entire_shipping_schema(self):
        settings = Settings()
        names = [field.name for field in fields(settings)]
        self.assertEqual(set(names), FIELD_RULES.keys())
        settings._capture_window = "transient handle"
        rows = field_report(settings, {})
        self.assertEqual(names, [row["field"] for row in rows])
        self.assertEqual(Counter(names), Counter(row["field"] for row in rows))
        self.assertTrue(all(row["reason"] for row in rows))
        self.assertEqual({"kept by choice", "could not measure"}, {row["status"] for row in rows})
        self.assertEqual(rows, field_report(asdict(settings), {}))

    def test_successful_changes_checks_and_unobserved_fields_are_distinct(self):
        settings = Settings(gain=1, output_rate=120)
        rows = {r["field"]: r for r in field_report(settings, {"gain": .6, "output_rate": 120},
                                                    {"gain", "input_units_per_pixel_x"})}
        self.assertEqual("tuned", rows["gain"]["status"])
        self.assertEqual("verified", rows["input_units_per_pixel_x"]["status"])
        self.assertEqual("could not measure", rows["output_rate"]["status"])
        self.assertEqual("could not measure", rows["input_units_per_pixel_y"]["status"])
        self.assertEqual("kept by choice", rows["activation_key"]["status"])
        self.assertEqual(1, settings.gain)

    def test_workflow_does_not_infer_detection_training_or_movement_results(self):
        settings = Settings(overlay_segmentation_masks=False, motion_compensation_enabled=False)
        rows = {r["field"]: r for r in field_report(settings, {})}
        for name in ("training_epochs", "cloud_epochs", "dataset_annotation_confidence", "confidence"):
            self.assertEqual("could not measure", rows[name]["status"])
        self.assertIn("disabled", rows["segmentation_mask_threshold"]["reason"])
        self.assertIn("disabled", rows["motion_compensation_horizontal"]["reason"])
        self.assertIn("another output", rows["controller_output_deadzone"]["reason"])
        settings.output_transport = "virtual-xbox"
        settings.motion_compensation_enabled = True
        rows = {r["field"]: r for r in field_report(settings, {})}
        self.assertIn("drift recording", rows["motion_compensation_horizontal"]["reason"])
        self.assertIn("controller turn-rate", rows["controller_output_deadzone"]["reason"])

    def test_preserves_preferences_and_redacts_all_values(self):
        settings = Settings()
        for name in ("ultralytics_key_protected", "ultralytics_owner", "dataset_directory",
                     "kmbox_net_address", "kmbox_net_device_code", "model_path"):
            setattr(settings, name, "PRIVATE-CANARY")
        rows = field_report(settings, {})
        self.assertNotIn("PRIVATE-CANARY", json.dumps(rows))
        self.assertTrue(all(set(row) == {"field", "status", "reason"} for row in rows))
        for name in ("ultralytics_key_protected", "hotkey_emergency_stop", "activation_key",
                     "local_api_lan_enabled", "dataset_annotation_delete_unannotated"):
            replacement = True if type(getattr(settings, name)) is bool else "OTHER-PRIVATE-CANARY"
            with self.subTest(name=name), self.assertRaises(ValueError) as err:
                field_report(settings, {name: replacement})
            self.assertNotIn("PRIVATE-CANARY", str(err.exception))

    def test_new_removed_and_spurious_fields_fail_closed(self):
        settings = Settings()
        unknowns = {"unassigned_new_knob": 1}
        with self.assertRaisesRegex(ValueError, "missing rules"):
            field_report(asdict(settings) | unknowns, {})
        incomplete = asdict(settings)
        del incomplete["output_rate"]
        with self.assertRaisesRegex(ValueError, "stale rules"):
            field_report(incomplete, {})
        for changes, evidence in ((unknowns, ()), ({}, {"unassigned_new_knob"}),
                                  ({"gain": float("nan")}, ()), ({"gain": True}, ()),
                                  ({"gain": "0.20"}, ())):
            with self.subTest(changes=changes, evidence=evidence), self.assertRaises(ValueError):
                field_report(settings, changes, evidence)


if __name__ == "__main__":
    unittest.main()
