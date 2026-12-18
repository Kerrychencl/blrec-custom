import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)


def _preload_blrec_net() -> None:
    if 'blrec.bili.net' in sys.modules:
        return

    async def _load() -> None:
        import blrec.bili.net as _net

        await _net.connector.close()

    asyncio.run(_load())


_preload_blrec_net()
import blrec.setting  # noqa: F401, E402

from blrec.memory_monitor import MemoryMonitor, MemoryMonitorConfig
from blrec.postprocess import PostprocessorStatus
from blrec.task.models import RunningStatus

_MIB = 1024 * 1024


class FakeClock:
    def __init__(self, start: float = 10000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _make_mock_task(
    *,
    ready: bool = True,
    recording: bool = False,
    running_status: RunningStatus = RunningStatus.WAITING,
    pp_status: PostprocessorStatus = PostprocessorStatus.WAITING,
    queued_paths=None,
):
    return SimpleNamespace(
        monitor_enabled=True,
        ready=ready,
        running_status=running_status,
        _recorder=SimpleNamespace(
            recording=recording,
            get_recording_files=lambda: [],
        ),
        _postprocessor=SimpleNamespace(
            status=pp_status,
            _queued_paths=list(queued_paths or []),
            stopped=True,
            _queue=None,
        ),
    )


def _make_fake_notifier():
    provider = SimpleNamespace(
        token='fake-token',
        chatid='123456',
        send_message=AsyncMock(return_value=None),
    )
    return SimpleNamespace(enabled=True, provider=provider)


class TestMemoryMonitorTrendAndIdle(unittest.TestCase):
    def test_evaluate_trend_detects_sustained_monotonic_growth(self) -> None:
        clock = FakeClock()
        rss_values = [int((200 + i * 15) * _MIB) for i in range(13)]  # 200 -> 380 MiB over 60 min
        rss_iter = iter(rss_values)

        app = SimpleNamespace(_exiting=False, _loading_task=None)
        task_manager = SimpleNamespace(_tasks={1001: _make_mock_task()})
        config = MemoryMonitorConfig(
            sample_interval_sec=300.0,
            window_sec=3600.0,
            growth_ratio=1.5,
            growth_mb=100.0,
        )
        monitor = MemoryMonitor(
            app,
            task_manager,
            config=config,
            clock=clock,
            rss_reader=lambda: next(rss_iter),
            restart_trigger=MagicMock(),
        )

        for idx in range(len(rss_values)):
            if idx > 0:
                clock.advance(300.0)
            monitor.collect_sample()

        anomaly = monitor.evaluate_trend()
        self.assertIsNotNone(anomaly)
        self.assertEqual(anomaly.baseline.rss_bytes, 200 * _MIB)
        self.assertEqual(anomaly.latest.rss_bytes, 380 * _MIB)
        self.assertEqual(anomaly.delta_bytes, 180 * _MIB)
        self.assertGreaterEqual(anomaly.ratio, 1.5)
        self.assertGreaterEqual(anomaly.upward_step_ratio, 0.7)

    def test_evaluate_trend_ignores_short_window_and_transient_spike(self) -> None:
        clock = FakeClock()
        # Transient spike: rises then drops back down
        rss_values = [
            200 * _MIB,
            230 * _MIB,
            260 * _MIB,
            310 * _MIB,
            360 * _MIB,
            390 * _MIB,
            350 * _MIB,
            280 * _MIB,
            240 * _MIB,
            220 * _MIB,
            210 * _MIB,
            210 * _MIB,
            210 * _MIB,
        ]
        rss_iter = iter(rss_values)

        app = SimpleNamespace(_exiting=False, _loading_task=None)
        task_manager = SimpleNamespace(_tasks={})
        monitor = MemoryMonitor(
            app,
            task_manager,
            config=MemoryMonitorConfig(sample_interval_sec=300.0, window_sec=3600.0),
            clock=clock,
            rss_reader=lambda: next(rss_iter),
            restart_trigger=MagicMock(),
        )

        # First 3 samples: too few / window too short
        for idx in range(3):
            if idx > 0:
                clock.advance(300.0)
            monitor.collect_sample()
        self.assertIsNone(monitor.evaluate_trend())

        # Remaining samples include drop back to 210 MiB -> no anomaly
        for _ in range(len(rss_values) - 3):
            clock.advance(300.0)
            monitor.collect_sample()
        self.assertIsNone(monitor.evaluate_trend())

    def test_is_all_idle_blocks_on_recording_postprocessing_or_unready(self) -> None:
        app = SimpleNamespace(_exiting=False, _loading_task=None)

        # All idle
        tm_idle = SimpleNamespace(_tasks={101: _make_mock_task()})
        mon_idle = MemoryMonitor(app, tm_idle, restart_trigger=MagicMock())
        idle, _ = mon_idle.is_all_idle()
        self.assertTrue(idle)

        # Recording active
        tm_rec = SimpleNamespace(_tasks={101: _make_mock_task(recording=True)})
        mon_rec = MemoryMonitor(app, tm_rec, restart_trigger=MagicMock())
        idle, reason = mon_rec.is_all_idle()
        self.assertFalse(idle)
        self.assertIn('recording', reason)

        # Postprocessor busy
        tm_pp = SimpleNamespace(
            _tasks={101: _make_mock_task(pp_status=PostprocessorStatus.REMUXING)}
        )
        mon_pp = MemoryMonitor(app, tm_pp, restart_trigger=MagicMock())
        idle, reason = mon_pp.is_all_idle()
        self.assertFalse(idle)
        self.assertIn('postprocessor', reason)

        # Task not ready
        tm_unready = SimpleNamespace(_tasks={101: _make_mock_task(ready=False)})
        mon_unready = MemoryMonitor(app, tm_unready, restart_trigger=MagicMock())
        idle, reason = mon_unready.is_all_idle()
        self.assertFalse(idle)
        self.assertIn('not ready', reason)

    def test_sample_info_log_throttled_hourly(self) -> None:
        from unittest.mock import patch

        clock = FakeClock()
        app = SimpleNamespace(_exiting=False, _loading_task=None)
        task_manager = SimpleNamespace(_tasks={101: _make_mock_task()})
        config = MemoryMonitorConfig(
            sample_interval_sec=300.0,
            sample_log_interval_sec=3600.0,
        )
        monitor = MemoryMonitor(
            app,
            task_manager,
            config=config,
            clock=clock,
            rss_reader=lambda: 200 * _MIB,
            restart_trigger=MagicMock(),
        )

        with patch('blrec.memory_monitor.logger') as mock_logger:
            monitor.collect_sample()
            self.assertEqual(mock_logger.info.call_count, 1)
            self.assertEqual(mock_logger.debug.call_count, 0)

            clock.advance(1800.0)
            monitor.collect_sample()
            self.assertEqual(mock_logger.info.call_count, 1)
            self.assertEqual(mock_logger.debug.call_count, 1)

            clock.advance(1800.0)
            monitor.collect_sample()
            self.assertEqual(mock_logger.info.call_count, 2)
            self.assertEqual(mock_logger.debug.call_count, 1)


class TestMemoryMonitorAsyncFlow(unittest.IsolatedAsyncioTestCase):
    async def test_check_once_alert_cooldown_and_auto_restart_when_idle(self) -> None:
        clock = FakeClock()
        rss_values = [int((200 + i * 15) * _MIB) for i in range(15)]
        rss_iter = iter(rss_values)

        task = _make_mock_task(recording=True, running_status=RunningStatus.RECORDING)
        app = SimpleNamespace(_exiting=False, _loading_task=None)
        task_manager = SimpleNamespace(_tasks={101: task})
        notifier = _make_fake_notifier()
        restart_mock = MagicMock()

        config = MemoryMonitorConfig(
            auto_restart=True,
            sample_interval_sec=300.0,
            window_sec=3600.0,
            growth_ratio=1.5,
            growth_mb=100.0,
            alert_cooldown_sec=21600.0,
            idle_grace_sec=0.0,
        )
        monitor = MemoryMonitor(
            app,
            task_manager,
            notifiers=[notifier],
            config=config,
            clock=clock,
            rss_reader=lambda: next(rss_iter),
            restart_trigger=restart_mock,
        )

        # Feed 13 samples (60 min) while recording: anomaly fires alert once, restart deferred
        for idx in range(13):
            if idx > 0:
                clock.advance(300.0)
            await monitor.check_once()

        self.assertEqual(notifier.provider.send_message.await_count, 1)
        self.assertTrue(monitor._pending_restart)
        restart_mock.assert_not_called()

        # Next sample still within alert cooldown: alert not resent, restart still deferred
        clock.advance(300.0)
        await monitor.check_once()
        self.assertEqual(notifier.provider.send_message.await_count, 1)
        restart_mock.assert_not_called()

        # Once recording stops and room is idle, try_idle_restart triggers restart_mock once
        task._recorder.recording = False
        task.running_status = RunningStatus.WAITING
        triggered = await monitor.try_idle_restart()
        self.assertTrue(triggered)
        restart_mock.assert_called_once()

        # Subsequent call does not re-trigger restart
        self.assertFalse(await monitor.try_idle_restart())
        restart_mock.assert_called_once()


if __name__ == '__main__':
    unittest.main()
