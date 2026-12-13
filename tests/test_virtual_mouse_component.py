"""Verify optional FakerInput setup without installing a driver."""
from hashlib import sha256
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from test_control_desk import control_desk
import virtual_mouse_component as component


def digest(data):
    return sha256(data).hexdigest()


class VirtualMouseSetupTests(unittest.TestCase):
    def test_bad_package_leaves_the_installation_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            installer = root / 'input.msi'
            installer.write_bytes(b'untrusted')
            with self.assertRaisesRegex(ValueError, 'official FakerInput'):
                component.import_installer(installer, root)
            self.assertFalse(component.component_folder(root).exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows installation paths')
    def test_import_repairs_a_partial_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'input.msi'
            source.write_bytes(b'fixture installer')
            with patch.object(component, 'INSTALLER_SHA256', digest(source.read_bytes())):
                target = component.installer_path(root)
                target.parent.mkdir(parents=True)
                target.write_bytes(b'incomplete')
                self.assertFalse(component.installer_ready(root))
                component.import_installer(source, root)
                self.assertTrue(component.installer_ready(root))
                self.assertEqual(source.read_bytes(), target.read_bytes())
                with patch.object(component.tempfile, 'NamedTemporaryFile') as tempfile_factory:
                    component.import_installer(source, root)
                    tempfile_factory.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows installation paths')
    def test_launch_rechecks_installer_identity_and_current_consent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.msi'
            path.write_bytes(b'fixture installer')
            with patch.object(component.subprocess, 'Popen') as setup:
                with self.assertRaisesRegex(ValueError, 'failed integrity verification'):
                    component.launch_installation(path, guard=lambda: True)
                with patch.object(component, 'INSTALLER_SHA256', digest(path.read_bytes())):
                    self.assertFalse(component.launch_installation(path, guard=lambda: False))
                setup.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows installer file leases')
    def test_verified_installer_cannot_be_replaced_while_setup_is_running(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            installer = root / 'input.msi'
            installer.write_bytes(b'fixture installer')
            replacement = root / 'changed.msi'
            replacement.write_bytes(b'changed while installer is running')
            release = Event()
            setup_waiting = Event()
            lease_closed = Event()
            setup_program = root / 'msiexec.exe'

            def wait():
                setup_waiting.set()
                release.wait(5)

            def finish(process, lease):
                with lease:
                    process.wait()
                lease_closed.set()

            with (patch.object(component, 'INSTALLER_SHA256', digest(installer.read_bytes())),
                  patch.object(component, '_system_installer', return_value=setup_program),
                  patch.object(component.subprocess, 'Popen') as start,
                  patch.object(component, '_finish_setup', side_effect=finish)):
                start.return_value.wait.side_effect = wait
                try:
                    self.assertTrue(component.launch_installation(installer, guard=lambda: True))
                    self.assertTrue(setup_waiting.wait(5))
                    start.assert_called_once_with([str(setup_program), '/i', str(installer),
                                                  'REBOOT=ReallySuppress'], cwd=root)
                    with self.assertRaises(PermissionError):
                        replacement.replace(installer)
                finally:
                    release.set()
                self.assertTrue(lease_closed.wait(5))
                replacement.replace(installer)

    def test_missing_package_opens_setup_and_cancellation_skips_elevation(self):
        from PySide6.QtWidgets import QMessageBox
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (_, center):
            with (patch.object(center, 'import_virtual_mouse_component', return_value=False) as setup,
                  patch.object(QMessageBox, 'question') as consent,
                  patch.object(component, 'launch_installation') as launch):
                self.assertEqual(center.virtual_mouse_install_button.text(), 'Set up virtual mouse')
                center.virtual_mouse_install_button.click()
                setup.assert_called_once()
                consent.assert_not_called()
                launch.assert_not_called()

    def test_successful_import_still_requires_explicit_consent(self):
        from PySide6.QtWidgets import QMessageBox
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (_, center):
            with (patch.object(center, 'import_virtual_mouse_component', return_value=True),
                  patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel),
                  patch.object(component, 'launch_installation') as launch):
                center.virtual_mouse_install_button.click()
                launch.assert_not_called()
            with (patch.object(center, 'import_virtual_mouse_component', return_value=True),
                  patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes),
                  patch.object(component, 'launch_installation', return_value=True) as launch):
                center.virtual_mouse_install_button.click()
                self.assertEqual(launch.call_args.args, (component.installer_path(Path(folder)),))
                self.assertTrue(launch.call_args.kwargs['guard']())
