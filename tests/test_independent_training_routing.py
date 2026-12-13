"""Verify independent training takes its own runtime and local GUI route."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_control_desk import control_desk
import training_runner
import training_worker


class IndependentTrainingRouting(unittest.TestCase):
    def test_private_runner_default_is_local_and_rejects_obsolete_jobs(self):
        from types import SimpleNamespace

        run = unittest.mock.Mock()
        configuration = {"name": "local-job"}
        with patch.dict("sys.modules", {"independent_training": SimpleNamespace(run=run), "ultralytics": None}):
            training_runner.run(configuration)
            run.assert_called_once_with(configuration, training_runner.emit)
            for obsolete in ({"backend": "ultralytics"}, {"platform_project": "private/project"}):
                with self.assertRaisesRegex(ValueError, "accepts local VaporLock jobs only"):
                    training_runner.run(obsolete)
            self.assertEqual(run.call_count, 1)

    def test_runtime_installs_local_dependencies_and_preserves_prior_state_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_state = root / "runtime" / "training" / "runtime.json"
            legacy_state.parent.mkdir(parents=True)
            legacy_state.write_text("legacy installation state", encoding="utf-8")

            def prepare(staging):
                destination = staging / "python"
                destination.mkdir()
                return destination

            with (patch.object(training_worker, "prepare_embedded_python", side_effect=prepare),
                  patch.object(training_worker, "run_installer_command") as installer,
                  patch.object(training_worker, "verify_embedded_runtime", side_effect=[(True, "ready"), (False, "damaged")]),
                  patch.object(training_worker, "nvidia_available", return_value=False),
                  patch.object(training_worker, "emit")):
                training_worker.install_runtime(root)
                active = training_worker.load_runtime_state(root)
                with self.assertRaisesRegex(RuntimeError, "damaged"):
                    training_worker.install_runtime(root)
            packages = [value for call in installer.call_args_list for value in call.args[0]]
            self.assertTrue(any(value.startswith("torch==") for value in packages))
            self.assertTrue(any(value.startswith("onnxruntime==") for value in packages))
            self.assertFalse(any(value.startswith(("ultralytics", "torchvision")) for value in packages))
            self.assertEqual(legacy_state.read_text(encoding="utf-8"), "legacy installation state")
            self.assertEqual(training_worker.load_runtime_state(root), active)
            runtime = training_worker.training_root(root)
            self.assertEqual({item.name for item in runtime.iterdir()}, {"runtime.json", active["python_home"]})

    def test_local_extra_options_validate_and_migrate_prior_profiles(self):
        from training_security import load_extra_arguments, migrate_extra_arguments

        migrated = migrate_extra_arguments('{"fliplr":0.25,"mosaic":1,"cls":0.5}')
        self.assertEqual(load_extra_arguments(migrated), {"fliplr": 0.25})
        self.assertEqual(migrate_extra_arguments('{"mosaic":1}'), "")
        for invalid in ('{"fliplr":true}', '{"scale":NaN}', '{"translate":1.1}', '{"fliplr":0,"fliplr":1}', '{"mosaic":1}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                load_extra_arguments(invalid)

    def test_normal_workspace_starts_from_scratch_with_local_augmentation(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            data = Path(tmp) / "data.yaml"
            data.write_text("placeholder", encoding="utf-8")
            center.settings.training_dataset = str(data)
            center.settings.training_extra_arguments = '{"fliplr":0.4}'
            with patch.object(center, 'start_training_worker') as worker:
                center.start_local_training()
            arguments, = worker.call_args.args
            self.assertEqual(arguments[arguments.index("--model") + 1], "scratch")
            self.assertEqual(arguments[arguments.index("--extra") + 1], '{"fliplr":0.4}')
            self.assertNotIn("--platform-project", arguments)
            self.assertNotIn("--backend", arguments)
            self.assertEqual(center.training_model_library.itemText(0), "Train from scratch")
            self.assertEqual(center.training_data_tabs.index_of("Ultralytics"), -1)
            self.assertGreaterEqual(center.training_data_tabs.index_of("Training"), 0)
            self.assertGreaterEqual(center.training_data_tabs.index_of("Annotation Suite"), 0)

    def test_profiles_migrate_legacy_training_choices_without_retaining_credentials(self):
        import json
        from vapor_lock_gui import ControlCenter

        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            checkpoint = Path(tmp) / "local.vldet"
            dataset = Path(tmp) / "data.yaml"
            profile = {
                "training_backend": "ultralytics",
                "training_platform_project": "legacy/project",
                "training_base_model": str(Path(tmp) / "old.pt"),
                "training_dataset": str(dataset),
                "training_extra_arguments": '{"mosaic":0.5,"fliplr":0.4}',
                "ultralytics_key_protected": "obsolete",
                "dataset_annotation_passes": 7,
            }
            new = center.prepare_profile_bytes(json.dumps(profile).encode())
            self.assertEqual(new.training_base_model, "")
            self.assertEqual(new.training_dataset, str(dataset))
            self.assertEqual(json.loads(new.training_extra_arguments), {"fliplr": 0.4})
            self.assertEqual(new.dataset_annotation_passes, 7)
            saved = ControlCenter.portable_profile(new)
            self.assertNotIn("training_backend", saved)
            self.assertNotIn("training_platform_project", saved)
            self.assertNotIn("ultralytics_key_protected", saved)
            profile["training_base_model"] = str(checkpoint)
            new = center.prepare_profile_bytes(json.dumps(profile).encode())
            self.assertEqual(new.training_base_model, str(checkpoint))
            self.assertEqual(center.prepare_default_profile().model_path, "")
            self.assertEqual(center.prepare_default_profile().dataset_annotation_model, "")
