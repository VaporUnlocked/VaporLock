"""Verify the signed FakerInput MSI before explicitly requested Windows setup."""
from contextlib import ExitStack
import ctypes
from ctypes import wintypes as W
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread

from dataset_transaction import HeldFile
from profile_library import checked_path, read_bounded


DOWNLOAD_URL = 'https://github.com/Ryochan7/FakerInput/releases/tag/v0.1.1'
INSTALLER_SHA256 = '4c0aefb7340051a91d606776243298b5cd1143ef5508bbae6800c474f9ed0840'
INSTALLER_LIMIT = 2 * 1024 * 1024


def component_folder(root):
    return Path(root) / 'hardware' / 'virtual-mouse'


def installer_path(root):
    return component_folder(root) / 'FakerInput-0.1.1-x64.msi'


def installer_ready(root):
    try:
        path = installer_path(root)
        return sha256(read_bounded(checked_path(path.parent, path.name), INSTALLER_LIMIT)).hexdigest() == INSTALLER_SHA256
    except (OSError, ValueError):
        return False


def import_installer(source, root):
    payload = read_bounded(source, INSTALLER_LIMIT)
    if sha256(payload).hexdigest() != INSTALLER_SHA256:
        raise ValueError('Select the official FakerInput 0.1.1 x64 installer.')
    folder = component_folder(root).absolute()
    with ExitStack() as held:
        for parent in (*reversed(folder.parents), folder):
            if parent in (folder.parent, folder):
                parent.mkdir(exist_ok=True)
            held.enter_context(HeldFile(parent, directory=True))
        path = checked_path(folder, installer_path(root).name)
        if installer_ready(root):
            return
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=folder, prefix='.fakerinput-', delete=False) as stream:
                pending = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            pending.replace(path)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)


def launch_installation(installer, *, guard):
    return _launch(installer, '/i', guard=guard)


def launch_removal(installer, *, guard):
    return _launch(installer, '/x', guard=guard)


def _system_installer():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    system_directory = kernel.GetSystemDirectoryW
    system_directory.argtypes = [W.LPWSTR, W.UINT]
    system_directory.restype = W.UINT
    buffer = ctypes.create_unicode_buffer(32768)
    count = system_directory(buffer, len(buffer))
    if not 0 < count < len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buffer.value) / 'msiexec.exe'


def _launch(installer, argument, *, guard):
    installer = Path(installer).absolute()
    accepted = False
    try:
        with ExitStack() as held:
            for parent in reversed(installer.parents):
                held.enter_context(HeldFile(parent, directory=True))
            verified = held.enter_context(HeldFile(installer))
            if verified.snapshot_with_bytes(INSTALLER_LIMIT)[0]['sha256'] != INSTALLER_SHA256:
                raise ValueError('The FakerInput installer failed integrity verification.')
            if guard() is not True:
                return False
            executable = _system_installer()
            process = subprocess.Popen([str(executable), argument, str(installer), 'REBOOT=ReallySuppress'],
                                       cwd=executable.parent)
            accepted = True
            lease = held.pop_all()
            Thread(target=_finish_setup, args=(process, lease), name='VaporLockMouseSetup', daemon=True).start()
    except OSError:
        if not accepted:
            raise
        # Windows Installer started even if a verification handle reported an error on close.
    return accepted


def _finish_setup(process, lease):
    # Windows Installer can open the package after starting. Retain the verified
    # file identity until this setup process finishes.
    with lease:
        process.wait()
