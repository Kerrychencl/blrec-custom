import logging
import os
import sys
import threading
from collections import deque
from datetime import datetime
from types import FrameType
from typing import Any, Deque, Dict, List, Optional, Union

from loguru import logger
from tqdm import tqdm

from .typing import LOG_LEVEL

__all__ = 'configure_logger', 'get_recent_alerts', 'InterceptHandler', 'TqdmOutputStream'

LOGURU_CONSOLE_FORMAT = (
    '<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | '
    '<level>{level}</level> | '
    '<cyan>{module}</cyan>:<cyan>{line}</cyan> | '
    '<level>{extra[room_id]}</level> - '
    '<level>{message}</level>'
)

LOGURU_FILE_FORMAT = (
    '<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | '
    '<level>{level}</level> | '
    '<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | '
    '<level>{extra[room_id]}</level> - '
    '<level>{message}</level>'
)


class InterceptHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: Union[str, int] = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame: Optional[FrameType] = sys._getframe(1)
        depth = 1
        while frame is not None and (
            frame.f_code.co_filename == logging.__file__
            or frame.f_globals.get('__name__') == 'logging'
        ):
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


class TqdmOutputStream:
    def write(self, string: str = '') -> None:
        tqdm.write(string, file=sys.stderr, end='')

    def isatty(self) -> bool:
        return sys.stderr.isatty()


_console_handler_id: Optional[int] = None
_file_handler_id: Optional[int] = None
_alert_handler_id: Optional[int] = None
_stdlib_logging_configured: bool = False

_alert_buffer: Deque[Dict[str, Any]] = deque(maxlen=50)
_alert_buffer_lock = threading.Lock()

_old_log_dir: Optional[str] = None
_old_console_log_level: Optional[LOG_LEVEL] = None
_old_backup_count: Optional[int] = None


def _alert_sink(message: Any) -> None:
    record = message.record
    entry: Dict[str, Any] = {
        'ts': record['time'].strftime('%Y-%m-%d %H:%M:%S.%f')[:-3],
        'level': record['level'].name.upper(),
        'source': f"{record['name']}:{record['function']}:{record['line']}",
        'room_id': str(record['extra'].get('room_id', '') or '').strip(),
        'text': record['message'],
        'raw': str(message).rstrip('\r\n'),
    }
    with _alert_buffer_lock:
        _alert_buffer.append(entry)


def get_recent_alerts(limit: int = 15) -> List[Dict[str, Any]]:
    if limit <= 0:
        return []
    with _alert_buffer_lock:
        items = list(_alert_buffer)
    return [dict(item) for item in reversed(items[-limit:])]


def configure_logger(
    log_dir: str,
    *,
    console_log_level: LOG_LEVEL = 'INFO',
    backup_count: Optional[int] = None,
) -> None:
    global _console_handler_id, _file_handler_id, _alert_handler_id, _stdlib_logging_configured
    global _old_log_dir, _old_console_log_level, _old_backup_count

    logger.configure(extra={'room_id': ''})

    if not _stdlib_logging_configured:
        logging.basicConfig(handlers=[InterceptHandler()], level=logging.INFO, force=True)
        for name in ('uvicorn', 'uvicorn.error', 'uvicorn.access', 'aiohttp', 'urllib3'):
            std_logger = logging.getLogger(name)
            std_logger.handlers.clear()
            std_logger.propagate = True
        logging.getLogger('uvicorn.access').setLevel(logging.WARNING)
        logging.getLogger('urllib3').setLevel(logging.WARNING)
        _stdlib_logging_configured = True

    if console_log_level != _old_console_log_level:
        if _console_handler_id is not None:
            logger.remove(_console_handler_id)
        else:
            logger.remove()  # remove the default stderr handler

        if bool(os.environ.get('BLREC_PROGRESS')):
            _console_handler_id = logger.add(
                TqdmOutputStream(),
                level=console_log_level,
                format=LOGURU_CONSOLE_FORMAT,
            )
        else:
            _console_handler_id = logger.add(
                sys.stderr, level=console_log_level, format=LOGURU_CONSOLE_FORMAT
            )

        _old_console_log_level = console_log_level

    if _alert_handler_id is None:
        _alert_handler_id = logger.add(
            _alert_sink,
            level='WARNING',
            format=LOGURU_FILE_FORMAT,
            colorize=False,
        )

    if log_dir != _old_log_dir or backup_count != _old_backup_count:
        log_file_path = make_log_file_path(log_dir)
        logger.info(f'log file: {log_file_path}')

        file_handler_id = logger.add(
            log_file_path,
            level='TRACE' if bool(os.environ.get('BLREC_TRACE')) else 'DEBUG',
            format=LOGURU_FILE_FORMAT,
            enqueue=True,
            rotation="00:00",
            retention=backup_count,
            backtrace=True,
            diagnose=True,
        )

        if _file_handler_id is not None:
            logger.remove(_file_handler_id)

        _file_handler_id = file_handler_id

        _old_log_dir = log_dir
        _old_backup_count = backup_count


def make_log_file_path(log_dir: str) -> str:
    data_time_string = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    filename = f'blrec_{data_time_string}.log'
    return os.path.abspath(os.path.join(log_dir, filename))
