"""Import the pinned upstream Interception package and launch its fixed actions."""
from contextlib import ExitStack
import ctypes
from ctypes import wintypes as W
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile

from dataset_transaction import HeldFile
from profile_library import checked_path, read_bounded

ARCHIVE_URL = 'https://github.com/oblitum/Interception/releases/download/v1.0.1/Interception.zip'
ARCHIVE_SHA256 = 'ad038963d6413055765128b0b931f6e765147c9916dba79e65d872b261f9af10'
INSTALLER_SHA256 = 'e137863a79da797f08e7a137280ff2a123809044a888fd75ce9c973198915abe'
LIBRARY_SHA256 = 'ab88164c11b1b48488772d4c3bfaa4509d5b0ae9dbc5a691dc4f96f0260443c8'
INSTALLER_LIMIT = 512 * 1024
LIBRARY_LIMIT = 64 * 1024


def component_folder(root):
    return Path(root) / 'hardware' / 'interception'


def installer_path(root):
    return component_folder(root) / 'install-interception.exe'


def library_path(root):
    return component_folder(root) / 'x64' / 'interception.dll'


def _matches(path, expected, limit):
    try:
        path = checked_path(path.parent, path.name)
        return sha256(read_bounded(path, limit)).hexdigest() == expected
    except (OSError, ValueError):
        return False


def installer_ready(root):
    return _matches(installer_path(root), INSTALLER_SHA256, INSTALLER_LIMIT)


def library_ready(root):
    return _matches(library_path(root), LIBRARY_SHA256, LIBRARY_LIMIT)


def _replace_component(path, data):
    # Stage in the destination directory so each file may be replaced atomically.
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.interception-', delete=False) as stream:
            pending = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def import_archive(archive, root):
    """Copy only the official x64 DLL and installer, after both have been verified."""
    payload = read_bounded(archive, 2 * 1024 * 1024)
    if sha256(payload).hexdigest() != ARCHIVE_SHA256:
        raise ValueError('Select the official Interception v1.0.1 Interception.zip file.')
    files = (
        (library_path(root), 'Interception/library/x64/interception.dll', LIBRARY_SHA256, LIBRARY_LIMIT),
        (installer_path(root), 'Interception/command line installer/install-interception.exe',
         INSTALLER_SHA256, INSTALLER_LIMIT),
    )
    verified = []
    with ZipFile(BytesIO(payload)) as archive:
        for path, member, expected, limit in files:
            if archive.getinfo(member).file_size > limit:
                raise ValueError('Invalid Interception package member.')
            data = archive.read(member)
            if sha256(data).hexdigest() != expected:
                raise ValueError('Interception failed integrity verification.')
            verified.append((path, data, expected, limit))
    folder = component_folder(root).absolute()
    with ExitStack() as held:
        for parent in (*reversed(folder.parents), folder, folder / 'x64'):
            if parent in (folder.parent, folder, folder / 'x64'):
                parent.mkdir(exist_ok=True)
            held.enter_context(HeldFile(parent, directory=True))
        for path, data, expected, limit in verified:
            path = checked_path(path.parent, path.name)
            if not _matches(path, expected, limit):
                _replace_component(path, data)


def launch_installation(installer, *, guard):
    return _launch(installer, '/install', guard=guard)


def launch_removal(installer, *, guard):
    return _launch(installer, '/uninstall', guard=guard)


def _launch(installer, argument, *, guard):
    if argument not in ('/install', '/uninstall'):
        raise ValueError('Unsupported virtual mouse component action.')
    installer = Path(installer).absolute()
    result = 0
    try:
        with ExitStack() as held:
            for parent in reversed(installer.parents):
                held.enter_context(HeldFile(parent, directory=True))
            executable = held.enter_context(HeldFile(installer))
            if executable.snapshot_with_bytes(INSTALLER_LIMIT)[0]['sha256'] != INSTALLER_SHA256:
                raise ValueError('The virtual mouse component tool failed integrity verification.')
            if guard() is not True:
                return 0
            shell = ctypes.WinDLL('shell32', use_last_error=True)
            shell.ShellExecuteW.argtypes = [W.HWND, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, ctypes.c_int]
            shell.ShellExecuteW.restype = W.HINSTANCE
            # Fixed argument, with no shell interpolation or renderer-provided path.
            result = shell.ShellExecuteW(None, 'runas', str(installer), argument, str(installer.parent), 1) or 0
    except OSError:
        if result <= 32:
            raise
        # A failed CloseHandle is retained by HeldFile. Report the accepted
        # launch honestly even when releasing that protection reports an error.
    return result
