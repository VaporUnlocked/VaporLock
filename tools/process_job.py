"""A kill-on-close, memory-limited Windows job for build and probe processes."""
import ctypes
from ctypes import wintypes as W
import os


class _Basic(ctypes.Structure):
    _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                ('flags', W.DWORD), ('minimum', ctypes.c_size_t), ('maximum', ctypes.c_size_t),
                ('active', W.DWORD), ('affinity', ctypes.c_size_t), ('priority', W.DWORD), ('scheduling', W.DWORD)]


class _IO(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]


class _Limits(ctypes.Structure):
    _fields_ = [('basic', _Basic), ('io', _IO), ('process_memory', ctypes.c_size_t),
                ('job_memory', ctypes.c_size_t), ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]


class ProcessJob:
    def __init__(self, memory_bytes, *, active_processes=2):
        if os.name != 'nt':
            raise RuntimeError('Owned builds require the Windows job supervisor on this build.')
        if type(memory_bytes) is not int or not 128 * 1024 ** 2 <= memory_bytes <= 16 * 1024 ** 3:
            raise RuntimeError('Invalid build process memory budget.')
        if type(active_processes) is not int or not 1 <= active_processes <= 2:
            raise RuntimeError('Invalid build process process limit.')
        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        for name, arguments, result in (
            ('CreateJobObjectW', [ctypes.c_void_p, W.LPCWSTR], W.HANDLE),
            ('SetInformationJobObject', [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD], W.BOOL),
            ('AssignProcessToJobObject', [W.HANDLE, W.HANDLE], W.BOOL),
            ('TerminateJobObject', [W.HANDLE, W.UINT], W.BOOL),
            ('CloseHandle', [W.HANDLE], W.BOOL)):
            function = getattr(self.api, name); function.argtypes = arguments; function.restype = result
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _Limits(); limits.basic.flags = 0x2000 | 0x8 | 0x200
        # Windows venv python.exe is a redirector plus its interpreter child.
        # Both stay in this same memory-limited, non-breakaway job.
        limits.basic.active = active_processes; limits.job_memory = memory_bytes
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close(); raise RuntimeError('Cannot apply build process resource limits.')

    def assign(self, process):
        if not self.api.AssignProcessToJobObject(self.handle, W.HANDLE(int(process._handle))):
            raise RuntimeError('Cannot assign the created build process to its resource job.')

    def terminate(self):
        if self.handle and not self.api.TerminateJobObject(self.handle, 1):
            raise RuntimeError('Build process termination could not be verified.')

    def close(self):
        if self.handle:
            if not self.api.CloseHandle(self.handle):
                raise RuntimeError('Build process job handle could not be released.')
            self.handle = None
