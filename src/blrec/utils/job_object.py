from __future__ import annotations

import ctypes
import sys
import threading
from typing import Any, Optional

from loguru import logger

__all__ = ('WindowsJobObject', 'assign_process_to_job')

_IS_WINDOWS = sys.platform == 'win32'

if _IS_WINDOWS:
    from ctypes import wintypes

    JobObjectExtendedLimitInformation = 9
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    PROCESS_TERMINATE = 0x0001
    PROCESS_SET_QUOTA = 0x0100

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('PerProcessUserTimeLimit', wintypes.LARGE_INTEGER),
            ('PerJobUserTimeLimit', wintypes.LARGE_INTEGER),
            ('LimitFlags', wintypes.DWORD),
            ('MinimumWorkingSetSize', ctypes.c_size_t),
            ('MaximumWorkingSetSize', ctypes.c_size_t),
            ('ActiveProcessLimit', wintypes.DWORD),
            ('Affinity', ctypes.c_size_t),
            ('PriorityClass', wintypes.DWORD),
            ('SchedulingClass', wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ('ReadOperationCount', ctypes.c_uint64),
            ('WriteOperationCount', ctypes.c_uint64),
            ('OtherOperationCount', ctypes.c_uint64),
            ('ReadTransferCount', ctypes.c_uint64),
            ('WriteTransferCount', ctypes.c_uint64),
            ('OtherTransferCount', ctypes.c_uint64),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('BasicLimitInformation', JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ('IoInfo', IO_COUNTERS),
            ('ProcessMemoryLimit', ctypes.c_size_t),
            ('JobMemoryLimit', ctypes.c_size_t),
            ('PeakProcessMemoryUsed', ctypes.c_size_t),
            ('PeakJobMemoryUsed', ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE

    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL

    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def _is_process_exited(process_or_pid: Any) -> bool:
    poll = getattr(process_or_pid, 'poll', None)
    if callable(poll):
        try:
            if poll() is not None:
                return True
        except Exception:
            pass
    returncode = getattr(process_or_pid, 'returncode', None)
    return returncode is not None


class WindowsJobObject:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handle: Optional[int] = None
        if not _IS_WINDOWS:
            return
        handle = _kernel32.CreateJobObjectW(None, None)
        if not handle:
            err = ctypes.get_last_error()
            raise OSError(err, f'CreateJobObjectW failed (winerror={err})')
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = _kernel32.SetInformationJobObject(
            handle,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            err = ctypes.get_last_error()
            _kernel32.CloseHandle(handle)
            raise OSError(err, f'SetInformationJobObject failed (winerror={err})')
        self._handle = int(handle)

    def assign(self, process_or_pid: Any) -> bool:
        if not _IS_WINDOWS:
            return False
        with self._lock:
            job_handle = self._handle
        if not job_handle:
            return False
        if _is_process_exited(process_or_pid):
            return False

        proc_handle: Optional[int] = None
        opened_handle = False
        try:
            raw_handle = getattr(process_or_pid, '_handle', None)
            if raw_handle is not None:
                proc_handle = int(raw_handle)
            else:
                if isinstance(process_or_pid, int) and not isinstance(process_or_pid, bool):
                    pid: Optional[int] = process_or_pid
                else:
                    raw_pid = getattr(process_or_pid, 'pid', None)
                    pid = (
                        raw_pid
                        if isinstance(raw_pid, int) and not isinstance(raw_pid, bool)
                        else None
                    )
                if pid is None or pid <= 0:
                    return False
                handle = _kernel32.OpenProcess(
                    PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid
                )
                if not handle:
                    err = ctypes.get_last_error()
                    if _is_process_exited(process_or_pid):
                        logger.debug(
                            f'Skipped assigning exited process (pid={pid}) to Windows Job Object (winerror={err})'
                        )
                    else:
                        logger.warning(
                            f'Failed to open process (pid={pid}) for Windows Job Object (winerror={err})'
                        )
                    return False
                proc_handle = int(handle)
                opened_handle = True

            ok = _kernel32.AssignProcessToJobObject(job_handle, proc_handle)
            if ok:
                return True
            err = ctypes.get_last_error()
            if _is_process_exited(process_or_pid):
                logger.debug(
                    f'Skipped assigning exited process to Windows Job Object (winerror={err})'
                )
            else:
                logger.warning(
                    f'Failed to assign process to Windows Job Object (winerror={err})'
                )
            return False
        except Exception as exc:
            if _is_process_exited(process_or_pid):
                logger.debug(f'Skipped assigning exited process to Windows Job Object: {repr(exc)}')
            else:
                logger.warning(f'Failed to assign process to Windows Job Object: {repr(exc)}')
            return False
        finally:
            if opened_handle and proc_handle:
                try:
                    _kernel32.CloseHandle(proc_handle)
                except Exception:
                    pass

    def close(self) -> None:
        if not _IS_WINDOWS:
            return
        with self._lock:
            handle = self._handle
            self._handle = None
        if handle:
            try:
                _kernel32.CloseHandle(handle)
            except Exception:
                pass

    def __enter__(self) -> WindowsJobObject:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


_DEFAULT_JOB_LOCK = threading.Lock()
_DEFAULT_JOB: Optional[WindowsJobObject] = None
_DEFAULT_JOB_INIT_ATTEMPTED = False


def _get_default_job() -> Optional[WindowsJobObject]:
    global _DEFAULT_JOB, _DEFAULT_JOB_INIT_ATTEMPTED
    if not _IS_WINDOWS:
        return None
    if _DEFAULT_JOB is not None:
        return _DEFAULT_JOB
    if _DEFAULT_JOB_INIT_ATTEMPTED:
        return None
    with _DEFAULT_JOB_LOCK:
        if _DEFAULT_JOB is not None:
            return _DEFAULT_JOB
        if _DEFAULT_JOB_INIT_ATTEMPTED:
            return None
        _DEFAULT_JOB_INIT_ATTEMPTED = True
        try:
            _DEFAULT_JOB = WindowsJobObject()
        except Exception as exc:
            logger.warning(
                f'Failed to initialize Windows Job Object; falling back to default subprocess lifecycle: {repr(exc)}'
            )
            _DEFAULT_JOB = None
        return _DEFAULT_JOB


def assign_process_to_job(process_or_pid: Any) -> bool:
    if not _IS_WINDOWS:
        return False
    job = _get_default_job()
    if job is None:
        return False
    return job.assign(process_or_pid)
