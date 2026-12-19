"""Hold a Windows file or folder by identity while it is checked and used."""
from functools import lru_cache
import ctypes
from ctypes import wintypes as W
import hashlib
import os

MAX_FILE = 256 * 1024 * 1024
_retained_closes = []


class FileChanged(OSError):
    pass


class _Info(ctypes.Structure):
    _fields_ = [('attributes', W.DWORD), ('created', W.FILETIME), ('accessed', W.FILETIME),
                ('written', W.FILETIME), ('volume', W.DWORD), ('size_high', W.DWORD),
                ('size_low', W.DWORD), ('links', W.DWORD), ('index_high', W.DWORD), ('index_low', W.DWORD)]


@lru_cache(maxsize=1)
def _api():
    # Reuse only the fully configured native binding object. Each acquisition
    # still opens/checks its own file handle; no path or authority result is cached.
    # use_last_error keeps Win32 errors private to each calling thread.
    if os.name != 'nt':
        raise OSError('Protected file access requires Windows.')
    dll = ctypes.WinDLL('kernel32', use_last_error=True)
    dll.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
    dll.CreateFileW.restype = W.HANDLE
    dll.GetFileInformationByHandle.argtypes = [W.HANDLE, ctypes.POINTER(_Info)]
    dll.GetFileInformationByHandle.restype = W.BOOL
    dll.GetFinalPathNameByHandleW.argtypes = [W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD]
    dll.GetFinalPathNameByHandleW.restype = W.DWORD
    dll.CloseHandle.argtypes = [W.HANDLE]
    dll.CloseHandle.restype = W.BOOL
    dll.SetFilePointerEx.argtypes = [W.HANDLE, ctypes.c_longlong, W.LPVOID, W.DWORD]
    dll.SetFilePointerEx.restype = W.BOOL
    dll.ReadFile.argtypes = [W.HANDLE, W.LPVOID, W.DWORD, ctypes.POINTER(W.DWORD), W.LPVOID]
    dll.ReadFile.restype = W.BOOL
    return dll


class HeldFile:
    def __init__(self, path, *, directory=False):
        from local_paths import local_path
        self.path = local_path(path)
        self.api = _api()
        access = 0x80 if directory else 0x80010000
        share = 3 if directory else 1  # directories deny replacement; files deny writes/replacement
        self.handle = self.api.CreateFileW(str(self.path), access, share, None, 3, 0x02200000, None)
        if self.handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            info = self.info()
            if bool(info.attributes & 0x10) != directory or info.attributes & 0x400:
                raise ValueError('Protected paths must not contain reparse points.')
            if not directory and info.links != 1:
                raise ValueError('Protected files must not be hard linked.')
        except BaseException:
            self.close()
            raise

    def info(self):
        info = _Info()
        if not self.api.GetFileInformationByHandle(self.handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info

    def blocks(self):
        if not self.api.SetFilePointerEx(self.handle, 0, None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        info = self.info()
        capacity = min(1024 * 1024, max(1, (info.size_high << 32) | info.size_low))
        buffer = ctypes.create_string_buffer(capacity)
        count = W.DWORD()
        while True:
            if not self.api.ReadFile(self.handle, buffer, capacity, ctypes.byref(count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not count.value:
                return
            if count.value > capacity:
                raise OSError('Native file read exceeded its requested block size.')
            # Initial size chooses a buffer, never the EOF boundary. Continue
            # reading to real EOF, copying only bytes returned by ReadFile.
            yield ctypes.string_at(buffer, count.value)

    def _snapshot_metadata(self):
        info = self.info()
        size = (info.size_high << 32) | info.size_low
        if size > MAX_FILE:
            raise ValueError('Protected file exceeds the supported size.')
        return {'volume': info.volume, 'index': (info.index_high << 32) | info.index_low,
                'size': size, 'written': (info.written.dwHighDateTime << 32) | info.written.dwLowDateTime}

    def snapshot_with_bytes(self, maximum):
        snapshot = self._snapshot_metadata()
        expected = snapshot['size']
        if expected > maximum:
            raise ValueError('File exceeds the supported size.')
        digest = hashlib.sha256()
        blocks = []
        length = 0
        for block in self.blocks():
            length += len(block)
            if length > expected:
                raise FileChanged('File changed while being read.')
            digest.update(block)
            blocks.append(block)
        if length != expected or self._snapshot_metadata() != snapshot:
            raise FileChanged('File changed while being read.')
        snapshot['sha256'] = digest.hexdigest()
        return snapshot, b''.join(blocks)

    def close(self):
        if self.handle is not None:
            if not self.api.CloseHandle(self.handle):
                if self not in _retained_closes:
                    _retained_closes.append(self)
                raise ctypes.WinError(ctypes.get_last_error())
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
