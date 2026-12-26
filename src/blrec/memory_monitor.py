from __future__ import annotations

import asyncio
import html
import math
import os
import signal
import statistics
import sys
import threading
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Callable, Deque, Final, Optional, Sequence, Tuple

import psutil
from loguru import logger

__all__ = (
    'RESTART_EXIT_CODE',
    'MemoryAnomaly',
    'MemoryMonitor',
    'MemoryMonitorConfig',
    'MemorySample',
    'clear_requested_exit_code',
    'get_requested_exit_code',
    'request_process_restart',
)

RESTART_EXIT_CODE: Final[int] = 75
_MIB: Final[int] = 1024 * 1024
_NOTIFY_TIMEOUT_SEC: Final[float] = 15.0
_FALSE_VALUES: Final = frozenset({'0', 'false', 'off', 'no'})
_TRUE_VALUES: Final = frozenset({'1', 'true', 'yes', 'on'})

_requested_exit_code: Optional[int] = None


def request_process_restart(exit_code: int = RESTART_EXIT_CODE) -> None:
    """Record a non-zero exit code so the outer watchdog script restarts blrec."""
    global _requested_exit_code
    _requested_exit_code = int(exit_code)


def get_requested_exit_code() -> Optional[int]:
    """Return the requested restart exit code, if any."""
    return _requested_exit_code


def clear_requested_exit_code() -> None:
    """Clear any previously requested restart exit code."""
    global _requested_exit_code
    _requested_exit_code = None


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in _TRUE_VALUES:
        return True
    if val in _FALSE_VALUES:
        return False
    logger.warning(f'Invalid boolean env {name}={raw!r}; using default {default}')
    return default


def _parse_float_env(
    name: str,
    default: float,
    *,
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        value = default
    else:
        try:
            value = float(raw.strip())
            if not math.isfinite(value):
                raise ValueError('non-finite float')
        except ValueError:
            logger.warning(f'Invalid float env {name}={raw!r}; using default {default}')
            value = default
    if min_value is not None and value < min_value:
        value = min_value
    if max_value is not None and value > max_value:
        value = max_value
    return value


@dataclass(frozen=True)
class MemoryMonitorConfig:
    enabled: bool = True
    auto_restart: bool = False
    sample_interval_sec: float = 300.0
    sample_log_interval_sec: float = 3600.0
    window_sec: float = 3600.0
    growth_ratio: float = 1.5
    growth_mb: float = 100.0
    alert_cooldown_sec: float = 21600.0
    idle_check_interval_sec: float = 30.0
    idle_grace_sec: float = 5.0
    force_exit_timeout_sec: float = 5.0

    @classmethod
    def from_env(cls) -> MemoryMonitorConfig:
        sample_interval = _parse_float_env(
            'BLREC_MEMORY_SAMPLE_INTERVAL', 300.0, min_value=10.0, max_value=3600.0
        )
        sample_log_interval = _parse_float_env(
            'BLREC_MEMORY_SAMPLE_LOG_INTERVAL', 3600.0, min_value=60.0, max_value=86400.0
        )
        window_sec = _parse_float_env('BLREC_MEMORY_WINDOW_SEC', 3600.0, min_value=60.0)
        return cls(
            enabled=_parse_bool_env('BLREC_MEMORY_MONITOR', True),
            auto_restart=_parse_bool_env('BLREC_MEMORY_AUTO_RESTART', False),
            sample_interval_sec=sample_interval,
            sample_log_interval_sec=sample_log_interval,
            window_sec=max(window_sec, sample_interval * 3.0),
            growth_ratio=_parse_float_env('BLREC_MEMORY_GROWTH_RATIO', 1.5, min_value=1.05),
            growth_mb=_parse_float_env('BLREC_MEMORY_GROWTH_MB', 100.0, min_value=1.0),
            alert_cooldown_sec=_parse_float_env(
                'BLREC_MEMORY_ALERT_COOLDOWN', 21600.0, min_value=0.0
            ),
            idle_check_interval_sec=_parse_float_env(
                'BLREC_MEMORY_IDLE_CHECK_INTERVAL', 30.0, min_value=1.0, max_value=600.0
            ),
            idle_grace_sec=_parse_float_env(
                'BLREC_MEMORY_IDLE_GRACE_SEC', 5.0, min_value=0.0, max_value=60.0
            ),
            force_exit_timeout_sec=_parse_float_env(
                'BLREC_MEMORY_RESTART_FORCE_EXIT_SEC', 5.0, min_value=1.0, max_value=60.0
            ),
        )


@dataclass(frozen=True)
class MemorySample:
    timestamp: float
    rss_bytes: int
    tasks_total: int
    tasks_ready: int
    tasks_monitoring: int
    tasks_recording: int
    tasks_postprocessing: int
    postprocess_queued_files: int
    active_conns: int
    pooled_conns: int
    asyncio_tasks: int
    threads: int


@dataclass(frozen=True)
class MemoryAnomaly:
    baseline: MemorySample
    latest: MemorySample
    delta_bytes: int
    ratio: float
    upward_step_ratio: float
    max_drawdown_bytes: int
    window_span_sec: float


def _is_provider_configured(provider: Any) -> bool:
    if provider is None or not callable(getattr(provider, 'send_message', None)):
        return False
    cls_name = provider.__class__.__name__
    if cls_name == 'Telegram':
        return bool(getattr(provider, 'token', '') and getattr(provider, 'chatid', ''))
    if cls_name == 'EmailService':
        return bool(
            getattr(provider, 'src_addr', '')
            and getattr(provider, 'dst_addr', '')
            and getattr(provider, 'auth_code', '')
        )
    if cls_name == 'Serverchan':
        return bool(getattr(provider, 'sendkey', ''))
    if cls_name == 'Pushdeer':
        return bool(getattr(provider, 'pushkey', ''))
    if cls_name == 'Pushplus':
        return bool(getattr(provider, 'token', ''))
    if cls_name == 'Bark':
        return bool(getattr(provider, 'pushkey', ''))
    return True


def _is_telegram_provider(provider: Any) -> bool:
    return provider.__class__.__name__ == 'Telegram'


class MemoryMonitor:
    """Long-running RSS memory trend monitor with safe idle-window auto-restart."""

    def __init__(
        self,
        app: Any,
        task_manager: Any,
        notifiers: Sequence[Any] = (),
        *,
        config: Optional[MemoryMonitorConfig] = None,
        clock: Optional[Callable[[], float]] = None,
        rss_reader: Optional[Callable[[], int]] = None,
        restart_trigger: Optional[Callable[[], None]] = None,
    ) -> None:
        self._app = app
        self._task_manager = task_manager
        self._notifiers: Tuple[Any, ...] = tuple(notifiers)
        self._config = config if config is not None else MemoryMonitorConfig.from_env()
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._rss_reader = rss_reader
        self._restart_trigger: Callable[[], None] = (
            restart_trigger if restart_trigger is not None else self._default_restart_trigger
        )

        self._process: Optional[psutil.Process] = None
        self._samples: Deque[MemorySample] = deque()
        self._task: Optional[asyncio.Task[None]] = None
        self._last_alert_ts: Optional[float] = None
        self._last_anomaly: Optional[MemoryAnomaly] = None
        self._pending_restart: bool = False
        self._restart_triggered: bool = False

    @property
    def config(self) -> MemoryMonitorConfig:
        return self._config

    @property
    def samples(self) -> Tuple[MemorySample, ...]:
        return tuple(self._samples)

    @property
    def pending_restart(self) -> bool:
        return self._pending_restart

    def _flush_background_stores(self, timeout: float = 2.0) -> None:
        history_store = getattr(self._app, '_history_store', None)
        if history_store is None:
            history_service = getattr(self._app, '_history_service', None)
            history_store = getattr(history_service, 'store', None)
        if history_store is not None and callable(getattr(history_store, 'flush', None)):
            with suppress(Exception):
                history_store.flush(timeout=timeout)

    @staticmethod
    def _close_active_websockets() -> int:
        ws_mod = sys.modules.get('blrec.web.routers.websockets')
        if ws_mod is None:
            return 0
        closer = getattr(ws_mod, 'request_close_all_websockets', None)
        if not callable(closer):
            return 0
        try:
            return int(closer() or 0)
        except Exception:
            return 0

    def _start_force_exit_watchdog(self, timeout_sec: float, exit_code: int) -> None:
        delay = max(1.0, float(timeout_sec))

        def _force_exit() -> None:
            logger.warning(
                f'Graceful restart timed out after {delay:.1f}s; '
                f'forcing exit with code {exit_code}'
            )
            self._flush_background_stores(timeout=1.0)
            with suppress(Exception):
                sys.stdout.flush()
                sys.stderr.flush()
            os._exit(exit_code)

        timer = threading.Timer(delay, _force_exit)
        timer.name = 'blrec-restart-watchdog'
        timer.daemon = True
        timer.start()

    def _default_restart_trigger(self) -> None:
        request_process_restart(RESTART_EXIT_CODE)
        self._flush_background_stores(timeout=2.0)
        closed_ws = self._close_active_websockets()
        if closed_ws > 0:
            logger.info(f'Closing {closed_ws} active WebSocket connection(s) for graceful restart')
        interrupt_event = getattr(self._app, '_interrupt_event', None)
        if interrupt_event is not None and callable(getattr(interrupt_event, 'set', None)):
            interrupt_event.set()
        self._start_force_exit_watchdog(self._config.force_exit_timeout_sec, RESTART_EXIT_CODE)
        signal.raise_signal(signal.SIGINT)

    def _get_process(self) -> psutil.Process:
        if self._process is None:
            self._process = psutil.Process(os.getpid())
        return self._process

    def _read_rss_and_threads(self) -> Tuple[int, int]:
        if self._rss_reader is not None:
            rss_bytes = int(self._rss_reader())
            try:
                threads = int(self._get_process().num_threads())
            except Exception:
                threads = 0
            return rss_bytes, threads

        try:
            proc = self._get_process()
            with proc.oneshot():
                rss_bytes = int(proc.memory_info().rss)
                threads = int(proc.num_threads())
            return rss_bytes, threads
        except Exception as exc:
            logger.warning(f'Failed to read process memory stats: {type(exc).__name__}')
            return 0, 0

    @staticmethod
    def _read_connector_stats() -> Tuple[int, int]:
        try:
            bili_net = sys.modules.get('blrec.bili.net')
            if bili_net is None:
                return 0, 0
            connector = getattr(bili_net, 'connector', None)
            if connector is None:
                return 0, 0
            acquired = getattr(connector, '_acquired', None)
            active_conns = len(acquired) if acquired is not None else 0
            conns = getattr(connector, '_conns', None)
            if isinstance(conns, dict):
                pooled_conns = sum(len(v) for v in conns.values())
            else:
                pooled_conns = 0
            return active_conns, pooled_conns
        except Exception:
            return 0, 0

    def _read_task_stats(self) -> Tuple[int, int, int, int, int, int]:
        from .postprocess.models import PostprocessorStatus
        from .task.models import RunningStatus

        tasks_map = getattr(self._task_manager, '_tasks', None)
        if not isinstance(tasks_map, dict):
            return 0, 0, 0, 0, 0, 0

        tasks_total = len(tasks_map)
        tasks_ready = 0
        tasks_monitoring = 0
        tasks_recording = 0
        tasks_postprocessing = 0
        postprocess_queued_files = 0

        for task in list(tasks_map.values()):
            if getattr(task, 'monitor_enabled', False):
                tasks_monitoring += 1
            if not getattr(task, 'ready', False):
                continue
            tasks_ready += 1

            recorder = getattr(task, '_recorder', None)
            is_recording = bool(getattr(recorder, 'recording', False))
            if not is_recording:
                with suppress(Exception):
                    is_recording = getattr(task, 'running_status', None) == RunningStatus.RECORDING
            if is_recording:
                tasks_recording += 1

            pp = getattr(task, '_postprocessor', None)
            if pp is not None:
                if getattr(pp, 'status', PostprocessorStatus.WAITING) != PostprocessorStatus.WAITING:
                    tasks_postprocessing += 1
                queued_paths = getattr(pp, '_queued_paths', None)
                if isinstance(queued_paths, dict):
                    postprocess_queued_files += sum(int(v) for v in queued_paths.values())
                elif queued_paths:
                    postprocess_queued_files += len(queued_paths)

        return (
            tasks_total,
            tasks_ready,
            tasks_monitoring,
            tasks_recording,
            tasks_postprocessing,
            postprocess_queued_files,
        )

    def collect_sample(self) -> MemorySample:
        now = float(self._clock())
        rss_bytes, threads = self._read_rss_and_threads()
        (
            tasks_total,
            tasks_ready,
            tasks_monitoring,
            tasks_recording,
            tasks_postprocessing,
            postprocess_queued_files,
        ) = self._read_task_stats()
        active_conns, pooled_conns = self._read_connector_stats()
        try:
            asyncio_tasks = len(asyncio.all_tasks())
        except RuntimeError:
            asyncio_tasks = 0

        sample = MemorySample(
            timestamp=now,
            rss_bytes=rss_bytes,
            tasks_total=tasks_total,
            tasks_ready=tasks_ready,
            tasks_monitoring=tasks_monitoring,
            tasks_recording=tasks_recording,
            tasks_postprocessing=tasks_postprocessing,
            postprocess_queued_files=postprocess_queued_files,
            active_conns=active_conns,
            pooled_conns=pooled_conns,
            asyncio_tasks=asyncio_tasks,
            threads=threads,
        )
        self._samples.append(sample)

        cutoff = now - (self._config.window_sec + self._config.sample_interval_sec)
        while len(self._samples) > 1 and self._samples[0].timestamp < cutoff:
            self._samples.popleft()

        msg = (
            f'Memory sample: rss={rss_bytes / _MIB:.1f}MiB, '
            f'tasks={tasks_total}(ready={tasks_ready}, mon={tasks_monitoring}, '
            f'rec={tasks_recording}, pp={tasks_postprocessing}, pp_q={postprocess_queued_files}), '
            f'conns={active_conns}/{pooled_conns}, async_tasks={asyncio_tasks}, threads={threads}'
        )
        last_log = getattr(self, '_last_sample_log_ts', None)
        if last_log is None or (now - last_log) >= self._config.sample_log_interval_sec:
            self._last_sample_log_ts = now
            logger.info(msg)
        else:
            logger.debug(msg)
        return sample

    def evaluate_trend(self) -> Optional[MemoryAnomaly]:
        if len(self._samples) < 4:
            return None

        samples = list(self._samples)
        oldest = samples[0]
        latest = samples[-1]
        full_span = latest.timestamp - oldest.timestamp
        min_span = self._config.window_sec - self._config.sample_interval_sec * 0.5
        if full_span < min_span or full_span <= 0:
            return None

        target_ts = latest.timestamp - self._config.window_sec
        baseline_idx = min(
            range(len(samples) - 3),
            key=lambda i: abs(samples[i].timestamp - target_ts),
        )
        segment = samples[baseline_idx:]
        if len(segment) < 4:
            return None

        baseline = segment[0]
        if baseline.rss_bytes <= 0:
            return None

        delta_bytes = latest.rss_bytes - baseline.rss_bytes
        ratio = latest.rss_bytes / baseline.rss_bytes
        if ratio < self._config.growth_ratio:
            return None
        if delta_bytes < self._config.growth_mb * _MIB:
            return None

        n = len(segment)
        c1 = max(1, n // 3)
        c2 = max(c1 + 1, (2 * n) // 3)
        if c2 >= n:
            c2 = n - 1
            c1 = max(1, c2 // 2)
        med1 = statistics.median(s.rss_bytes for s in segment[:c1])
        med2 = statistics.median(s.rss_bytes for s in segment[c1:c2])
        med3 = statistics.median(s.rss_bytes for s in segment[c2:])
        if not (med1 < med2 < med3):
            return None

        diffs = [
            segment[i].rss_bytes - segment[i - 1].rss_bytes
            for i in range(1, n)
        ]
        tol = min(5.0 * _MIB, max(1.0 * _MIB, delta_bytes * 0.05))
        non_drop_count = sum(1 for d in diffs if d >= -tol)
        if non_drop_count / len(diffs) < 0.70:
            return None
        upward_steps = sum(1 for d in diffs if d > 0)
        upward_step_ratio = upward_steps / len(diffs)
        if upward_step_ratio < 0.70:
            return None

        peak = segment[0].rss_bytes
        max_drawdown = 0
        for s in segment[1:]:
            if s.rss_bytes > peak:
                peak = s.rss_bytes
            else:
                drawdown = peak - s.rss_bytes
                if drawdown > max_drawdown:
                    max_drawdown = drawdown
        if max_drawdown > delta_bytes * 0.25:
            return None

        if latest.rss_bytes < peak - delta_bytes * 0.10:
            return None

        return MemoryAnomaly(
            baseline=baseline,
            latest=latest,
            delta_bytes=delta_bytes,
            ratio=ratio,
            upward_step_ratio=upward_step_ratio,
            max_drawdown_bytes=max_drawdown,
            window_span_sec=latest.timestamp - baseline.timestamp,
        )

    async def _send_to_notifiers(self, title: str, content: str) -> int:
        sent = 0
        for notifier in self._notifiers:
            if not getattr(notifier, 'enabled', False):
                continue
            provider = getattr(notifier, 'provider', None)
            if not _is_provider_configured(provider):
                continue
            is_tg = _is_telegram_provider(provider)
            send_title = html.escape(title) if is_tg else title
            send_content = html.escape(content) if is_tg else content
            msg_type = 'html' if is_tg else 'text'
            try:
                await asyncio.wait_for(
                    provider.send_message(send_title, send_content, msg_type),
                    timeout=_NOTIFY_TIMEOUT_SEC,
                )
                sent += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    f'Failed to send memory notification via {provider.__class__.__name__}: '
                    f'{type(exc).__name__}'
                )
        return sent

    async def _send_alert(self, anomaly: MemoryAnomaly) -> int:
        now = float(self._clock())
        if (
            self._last_alert_ts is not None
            and (now - self._last_alert_ts) < self._config.alert_cooldown_sec
        ):
            return 0

        base_mb = anomaly.baseline.rss_bytes / _MIB
        latest_mb = anomaly.latest.rss_bytes / _MIB
        delta_mb = anomaly.delta_bytes / _MIB
        span_min = anomaly.window_span_sec / 60.0

        if self._config.auto_restart:
            restart_note = (
                '已啟用空檔自動重啟：正在等待所有房間錄影與後處理皆空閒後執行安全重啟。'
                if self._pending_restart
                else '已啟用空檔自動重啟。'
            )
        else:
            restart_note = (
                '目前僅預警（未啟用自動重啟；可設定 BLREC_MEMORY_AUTO_RESTART=1 開啟空檔安全自重啟）。'
            )

        title = 'blrec 記憶體持續上升預警'
        content = (
            f'偵測到近 {span_min:.0f} 分鐘內記憶體持續單向成長：\n'
            f'- 目前 RSS：{latest_mb:.1f} MiB（基準 {base_mb:.1f} MiB，'
            f'+{delta_mb:.1f} MiB / {anomaly.ratio:.2f}x）\n'
            f'- 任務狀態：總數 {anomaly.latest.tasks_total} / 就緒 {anomaly.latest.tasks_ready} / '
            f'監控 {anomaly.latest.tasks_monitoring} / 錄影 {anomaly.latest.tasks_recording} / '
            f'後處理 {anomaly.latest.tasks_postprocessing}（排隊 {anomaly.latest.postprocess_queued_files}）\n'
            f'- 連線與協程：活躍連線 {anomaly.latest.active_conns} / 連線池 {anomaly.latest.pooled_conns} / '
            f'asyncio 任務 {anomaly.latest.asyncio_tasks} / 執行緒 {anomaly.latest.threads}\n'
            f'- 重啟策略：{restart_note}'
        )
        self._last_alert_ts = now
        return await self._send_to_notifiers(title, content)

    def is_all_idle(self) -> Tuple[bool, str]:
        from .postprocess import Postprocessor, PostprocessorStatus
        from .task.models import RunningStatus

        if getattr(self._app, '_exiting', False):
            return False, 'application is exiting'

        loading_task = getattr(self._app, '_loading_task', None)
        if loading_task is not None and not loading_task.done():
            return False, 'tasks are still loading'

        sem = getattr(Postprocessor, '_worker_semaphore', None)
        if sem is not None and sem.locked():
            return False, 'postprocessor worker semaphore is locked'

        manual_remux = getattr(self._app, '_manual_remux_manager', None)
        if manual_remux is not None:
            has_active = getattr(manual_remux, 'has_active_jobs', None)
            if callable(has_active) and has_active():
                return False, 'manual remux job is active'

        manual_merge = getattr(self._app, '_manual_merge_manager', None)
        if manual_merge is not None:
            has_active = getattr(manual_merge, 'has_active_jobs', None)
            if callable(has_active) and has_active():
                return False, 'manual merge job is active'

        tasks_map = getattr(self._task_manager, '_tasks', None)
        if not isinstance(tasks_map, dict):
            return True, 'idle'

        for room_id, task in list(tasks_map.items()):
            if not getattr(task, 'ready', False):
                return False, f'task {room_id} is not ready'

            recorder = getattr(task, '_recorder', None)
            if recorder is not None:
                if getattr(recorder, 'recording', False):
                    return False, f'room {room_id} is recording'
                get_rec_files = getattr(recorder, 'get_recording_files', None)
                if callable(get_rec_files) and any(p for p in get_rec_files()):
                    return False, f'room {room_id} has active recording files'

            if getattr(task, 'running_status', None) == RunningStatus.RECORDING:
                return False, f'room {room_id} running_status is RECORDING'

            pp = getattr(task, '_postprocessor', None)
            if pp is not None:
                if getattr(pp, 'status', PostprocessorStatus.WAITING) != PostprocessorStatus.WAITING:
                    return False, f'room {room_id} postprocessor is busy ({pp.status})'
                if getattr(pp, '_queued_paths', None):
                    return False, f'room {room_id} has queued postprocess paths'
                if not getattr(pp, 'stopped', False):
                    queue = getattr(pp, '_queue', None)
                    if queue is not None:
                        if not queue.empty():
                            return False, f'room {room_id} postprocess queue is not empty'
                        if getattr(queue, '_unfinished_tasks', 0) != 0:
                            return False, f'room {room_id} postprocess queue has unfinished tasks'

        return True, 'all idle'

    async def try_idle_restart(self) -> bool:
        if not self._config.auto_restart or not self._pending_restart or self._restart_triggered:
            return False

        idle, reason = self.is_all_idle()
        if not idle:
            logger.debug(f'Memory restart deferred: {reason}')
            return False

        if self._config.idle_grace_sec > 0:
            await asyncio.sleep(self._config.idle_grace_sec)
            idle, reason = self.is_all_idle()
            if not idle:
                logger.info(f'Memory restart aborted during idle grace check: {reason}')
                return False

        self._restart_triggered = True
        self._pending_restart = False
        logger.warning(
            'All rooms idle after sustained memory growth; triggering graceful restart '
            f'(exit_code={RESTART_EXIT_CODE})'
        )
        with suppress(Exception):
            await self._send_to_notifiers(
                'blrec 準備執行空檔安全重啟',
                '已確認目前所有房間皆無錄影與後處理任務，即將優雅關閉並由外層守護腳本重新啟動。',
            )
        self._restart_trigger()
        return True

    async def check_once(self) -> Optional[MemoryAnomaly]:
        self.collect_sample()
        anomaly = self.evaluate_trend()
        if anomaly is not None:
            self._last_anomaly = anomaly
            if self._config.auto_restart and not self._pending_restart:
                self._pending_restart = True
                logger.warning(
                    'Memory anomaly detected with auto-restart enabled; '
                    'scheduling graceful restart when all rooms are idle'
                )
            now = float(self._clock())
            in_cooldown = (
                self._last_alert_ts is not None
                and (now - self._last_alert_ts) < self._config.alert_cooldown_sec
            )
            if not in_cooldown:
                logger.warning(
                    f'Sustained memory growth detected: '
                    f'{anomaly.baseline.rss_bytes / _MIB:.1f}MiB -> '
                    f'{anomaly.latest.rss_bytes / _MIB:.1f}MiB '
                    f'(+{anomaly.delta_bytes / _MIB:.1f}MiB, {anomaly.ratio:.2f}x, '
                    f'upward={anomaly.upward_step_ratio:.0%}, '
                    f'max_drawdown={anomaly.max_drawdown_bytes / _MIB:.1f}MiB)'
                )
                await self._send_alert(anomaly)
            else:
                logger.debug('Sustained memory growth persists (alert suppressed by cooldown)')
        if self._pending_restart:
            await self.try_idle_restart()
        return anomaly

    def start(self) -> None:
        if not self._config.enabled:
            logger.debug('Memory monitor is disabled; not starting background task')
            return
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def _run(self) -> None:
        while not self._restart_triggered:
            try:
                await self.check_once()
                if self._restart_triggered:
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f'Memory monitor check failed: {type(exc).__name__}')

            next_sample_at = self._clock() + self._config.sample_interval_sec
            while not self._restart_triggered:
                remaining = next_sample_at - self._clock()
                if remaining <= 0:
                    break
                if self._pending_restart:
                    sleep_sec = min(self._config.idle_check_interval_sec, remaining)
                    await asyncio.sleep(sleep_sec)
                    if self._clock() >= next_sample_at:
                        break
                    try:
                        if await self.try_idle_restart():
                            return
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning(
                            f'Memory monitor idle restart check failed: {type(exc).__name__}'
                        )
                else:
                    await asyncio.sleep(remaining)
                    break
