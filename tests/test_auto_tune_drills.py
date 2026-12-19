import os
import sys
import threading
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "ui"))
import auto_tune_drills as drills
from vapor_lock_gui import Settings


class ProfileDrillTests(unittest.TestCase):
    def setUp(self):
        self.config = asdict(Settings())
        self.measured = dict(input_units_per_pixel_x=1.04, input_units_per_pixel_y=1.05,
                             delay_ms=34., delay_p95_ms=48., frame_ms=16.7, inference_ms=8.)
        self.cancel = threading.Event()

    def test_frame_cadence_and_visible_delay_are_distinct(self):
        env = drills._environment(self.config, self.measured | {"capture_interval_ms":21.})
        self.assertEqual(env[2:6], (34.,48.,21.,8.))

    def test_full_frame_dimensions_override_only_the_scoring_model(self):
        evaluated = drills._frame_geometry(self.config, {"capture_width":1920,"capture_height":1080})
        self.assertEqual((evaluated["region_width"],evaluated["region_height"]),(1920,1080))
        self.assertIn("region_width\t1920\n", drills._wire(evaluated))
        self.assertEqual((self.config["region_width"],self.config["region_height"]),(640,640))
        with self.assertRaisesRegex(ValueError,"dimensions"):
            drills._frame_geometry(self.config, {"capture_width":1920})

    def test_reverse_physical_axis_is_not_saved_as_a_negative_scale(self):
        measured = self.measured | {"inverted_y":True}
        env = drills._environment(self.config, measured)
        self.assertEqual(env[:2],(1.04,-1.05))
        with self.assertRaisesRegex(ValueError,"Invert setting"):
            drills.tune_profile(self.config,measured,self.cancel,lambda _:None)

    def test_model_confidence_is_used_for_drills_without_changing_the_profile(self):
        profile = self.config | {'model_path': 'native.vl', 'use_model_confidence': True, 'confidence': .6}
        with self.assertRaisesRegex(ValueError, 'did not confirm'):
            drills.tune_profile(profile, self.measured, self.cancel, lambda _: None)
        measured = self.measured | {'confidence_threshold': .31}
        with patch.object(drills, '_environment', side_effect=InterruptedError('end before launching drills')) as setup:
            with self.assertRaises(InterruptedError):
                drills.tune_profile(profile, measured, self.cancel, lambda _: None)
            self.assertEqual(setup.call_args.args[0]['confidence'], .31)
            self.assertEqual(profile['confidence'], .6)

    def test_unrelated_transport_and_invalid_measurements(self):
        with self.assertRaisesRegex(ValueError,"does not match"):
            drills.tune_profile(self.config | {"output_transport":"virtual-xbox"}, self.measured,
                                self.cancel, lambda _:None)
        with self.assertRaisesRegex(ValueError,"horizontal scale"):
            drills._environment(self.config, self.measured | {"input_units_per_pixel_x":float("nan")})

    def test_pre_cancelled_run_does_not_spawn_native_process(self):
        self.cancel.set()
        with patch("auto_tune_drills.subprocess.Popen") as spawn:
            with self.assertRaises(InterruptedError):
                drills._evaluate(Path("VaporLock.exe"), (), [], 102, 1, self.cancel)
            spawn.assert_not_called()

    def test_misses_and_wrong_identity_block_faster_candidate(self):
        baseline = dict(missed=0,unrecovered=0,wrong_fraction=.01,coverage=.98,
                        settle_ms=125.,recovery_ms=30.,overshoot_px=1.,rms_error_px=3.)
        for regression in ({"missed":1}, {"wrong_fraction":.05}, {"coverage":.85},
                           {"unrecovered":1}, {"overshoot_px":14.}):
            new = baseline | {"settle_ms":10.} | regression
            self.assertFalse(drills._non_regressing(new,baseline))
        self.assertLess(drills._rank(baseline | {"settle_ms":90.}),drills._rank(baseline))

    @unittest.skipUnless(os.environ.get("VAPORLOCK_DRILL_ENGINE"),"set VAPORLOCK_DRILL_ENGINE to a built native engine")
    def test_native_end_to_end_and_holdout(self):
        exe = Path(os.environ["VAPORLOCK_DRILL_ENGINE"])
        d = self.measured | {"drill_executable":exe}
        # An over-reactive configuration with generous stale-window timing.
        config = self.config | dict(gain=4., assistance_x=4.,assistance_y=4.,output_rate=250,
                                    max_step=500,max_speed=150000.,deadzone=0,
                                    movement_smoothing=0.,input_units_per_pixel_x=1.,
                                    anchor_settle_radius=0.,acquisition_radius=200)
        with patch("auto_tune_drills.secrets.randbelow",return_value=29566023):
            result = drills.tune_profile(config,d,self.cancel,lambda _:None)
        self.assertTrue(result["verified"],result)
        self.assertGreater(result["baseline"]["overshoot_px"],result["candidate"]["overshoot_px"])
        self.assertEqual(result["candidate"]["missed"],0)
        self.assertEqual(result["candidate"]["unrecovered"],0)
        self.assertNotEqual(result["training_seed"],result["validation_seed"])
        self.assertEqual(result["candidate"]["episodes"],25)
        self.assertIn("gain",result["changes"])
        self.assertEqual(config["output_rate"],250)

    @unittest.skipUnless(os.environ.get("VAPORLOCK_DRILL_ENGINE"),"set VAPORLOCK_DRILL_ENGINE to a built native engine")
    def test_native_full_frame_and_inverted_axis_match_explicit_geometry(self):
        exe = Path(os.environ["VAPORLOCK_DRILL_ENGINE"])
        measured = self.measured | {"capture_width":1920,"capture_height":1080,
                                    "inverted_x":True,"inverted_y":False,"drill_executable":exe}
        profile = self.config | {"invert_x":True}
        seed = 2256
        with patch("auto_tune_drills.secrets.randbelow",return_value=seed):
            result = drills.tune_profile(profile,measured,self.cancel,lambda _:None)
        self.assertEqual(result["frame_size"],(1920,1080))
        self.assertFalse({"region_width","region_height","invert_x","invert_y"} & result["changes"].keys())
        self.assertGreater(result["changes"].get("input_units_per_pixel_x",1.),0)
        normal = self.config | {"region_width":1920,"region_height":1080}
        expected = drills._evaluate(exe,drills._environment(normal,self.measured),[normal],
                                    result["validation_seed"],5,self.cancel)[0]
        self.assertEqual(result["baseline"],expected)

    @unittest.skipUnless(os.environ.get("VAPORLOCK_DRILL_ENGINE"),"set VAPORLOCK_DRILL_ENGINE to a built native engine")
    def test_controller_runs_heldout_velocity_trials_separately(self):
        readings = dict(type="physical-stick",drill_executable=Path(os.environ["VAPORLOCK_DRILL_ENGINE"]),
                        controller_output_deadzone=.12,stick_curve_exponent=1.5,
                        turn_rate_x=690.,turn_rate_y=580.,delay_ms=39.,frame_ms=17.)
        config = self.config | {"output_transport":"virtual-xbox"}
        with patch("auto_tune_drills.secrets.randbelow",return_value=2256):
            result = drills.tune_profile(config,readings,self.cancel,lambda _:None)
        self.assertEqual(result["candidate"]["episodes"],25)
        self.assertIn("virtual bridge unverified",result["validation"])
        self.assertNotIn("input_units_per_pixel_x",result["changes"])


if __name__ == "__main__":
    unittest.main()

