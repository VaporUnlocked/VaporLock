"""Verify optional Interception setup without installing a driver."""
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_control_desk import control_desk
import virtual_mouse_component as component


def digest(data):
    return sha256(data).hexdigest()


class VirtualMouseSetupTests(unittest.TestCase):
    def test_bad_package_leaves_the_installation_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / 'Interception.zip'
            with ZipFile(archive, 'w') as package:
                package.writestr('Interception/library/x64/interception.dll', b'untrusted')
            with self.assertRaisesRegex(ValueError, 'official Interception'):
                component.import_archive(archive, root)
            self.assertFalse(component.component_folder(root).exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows installation paths')
    def test_import_repairs_a_partial_install_and_checks_both_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / 'Interception.zip'
            library, installer = b'test library', b'test installer'
            with ZipFile(archive, 'w') as package:
                package.writestr('Interception/library/x64/interception.dll', library)
                package.writestr('Interception/command line installer/install-interception.exe', installer)
                package.writestr('../unexpected.exe', b'ignored')
            with patch.multiple(component, ARCHIVE_SHA256=digest(archive.read_bytes()),
                                INSTALLER_SHA256=digest(installer), LIBRARY_SHA256=digest(library)):
                dll = component.library_path(root)
                dll.parent.mkdir(parents=True)
                dll.write_bytes(b'incomplete')
                self.assertFalse(component.library_ready(root))
                self.assertFalse(component.installer_ready(root))
                component.import_archive(archive, root)
                self.assertTrue(component.library_ready(root))
                self.assertTrue(component.installer_ready(root))
                self.assertFalse((root / 'unexpected.exe').exists())
                with patch.object(component, '_replace_component') as replace:
                    component.import_archive(archive, root)
                    replace.assert_not_called()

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
                  patch.object(component, 'launch_installation', return_value=33) as launch):
                center.virtual_mouse_install_button.click()
                self.assertEqual(launch.call_args.args, (component.installer_path(Path(folder)),))
                self.assertTrue(launch.call_args.kwargs['guard']())
