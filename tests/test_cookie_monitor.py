import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.cookie_monitor import CookieMonitor, parse_sessdata_expiry


class FakeClock:
    def __init__(self, start: float) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeSettingsManager:
    def __init__(self, cookie: str, user_agent: str = 'TestUA/1.0') -> None:
        self.cookie = cookie
        self.user_agent = user_agent

    def get_settings(self, include=None):
        return SimpleNamespace(
            header=SimpleNamespace(cookie=self.cookie, user_agent=self.user_agent),
            bili_api=SimpleNamespace(base_api_urls=['https://api.bilibili.com']),
            logging=SimpleNamespace(log_dir='.'),
        )


def _make_fake_telegram():
    provider = SimpleNamespace(
        token='fake-bot-token',
        chatid='123456',
        send_message=AsyncMock(return_value=None),
    )
    return SimpleNamespace(enabled=True, provider=provider)


class TestParseSessdataExpiry(unittest.TestCase):
    def test_parse_sessdata_expiry_valid_and_invalid_cases(self) -> None:
        # Raw SESSDATA with valid 10-digit timestamp
        self.assertEqual(
            parse_sessdata_expiry('buvid3=abc; SESSDATA=secret,1800000000,12345*ab; bili_jct=xyz'),
            1800000000,
        )
        # URL-encoded SESSDATA
        self.assertEqual(
            parse_sessdata_expiry('SESSDATA=secret%2C1850000000%2C99999%2Acd'),
            1850000000,
        )
        # Missing SESSDATA, malformed segments, out-of-range timestamp
        self.assertIsNone(parse_sessdata_expiry(''))
        self.assertIsNone(parse_sessdata_expiry('bili_jct=only'))
        self.assertIsNone(parse_sessdata_expiry('SESSDATA=only_two,1800000000'))
        self.assertIsNone(parse_sessdata_expiry('SESSDATA=a,notdigits,b'))
        self.assertIsNone(parse_sessdata_expiry('SESSDATA=a,1000000000,b'))


class TestCookieMonitor(unittest.IsolatedAsyncioTestCase):
    async def test_expiry_thresholds_alert_once_and_reset_on_new_cookie(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, 'cookie_state.json')
            expiry_ts = 1800000000
            # Start at 5 days remaining (< 7d threshold)
            clock = FakeClock(expiry_ts - 5 * 86400)
            settings_mgr = FakeSettingsManager(f'SESSDATA=tok,{expiry_ts},abc')
            tg = _make_fake_telegram()
            sleep_mock = AsyncMock(return_value=None)

            monitor = CookieMonitor(
                settings_mgr,
                tg,
                state_path=state_path,
                now_fn=clock,
                sleep_fn=sleep_mock,
            )

            # First check at 5d triggers 7d alert once
            await monitor._check_expiry(settings_mgr.cookie, clock())
            self.assertEqual(tg.provider.send_message.await_count, 1)

            # Repeated check at same threshold does not resend
            await monitor._check_expiry(settings_mgr.cookie, clock())
            self.assertEqual(tg.provider.send_message.await_count, 1)

            # Advance to 2d remaining (< 3d threshold) -> sends again
            clock.advance(3 * 86400)
            await monitor._check_expiry(settings_mgr.cookie, clock())
            self.assertEqual(tg.provider.send_message.await_count, 2)

            # Advance to 0.5d remaining (< 1d threshold) -> sends again
            clock.advance(1.5 * 86400)
            await monitor._check_expiry(settings_mgr.cookie, clock())
            self.assertEqual(tg.provider.send_message.await_count, 3)

            # Advance past expiry (<= 0d) -> sends expired alert
            clock.advance(1.0 * 86400)
            await monitor._check_expiry(settings_mgr.cookie, clock())
            self.assertEqual(tg.provider.send_message.await_count, 4)

            # Renew cookie with new expiry_ts 5 days from now -> thresholds reset and alert fires
            new_expiry_ts = int(clock() + 5 * 86400)
            settings_mgr.cookie = f'SESSDATA=newtok,{new_expiry_ts},def'
            await monitor._check_expiry(settings_mgr.cookie, clock())
            self.assertEqual(tg.provider.send_message.await_count, 5)

    async def test_login_validity_requires_consecutive_invalid_and_throttles(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, 'cookie_state.json')
            expiry_ts = 1800000000
            clock = FakeClock(expiry_ts - 30 * 86400)
            settings_mgr = FakeSettingsManager(f'SESSDATA=tok,{expiry_ts},abc')
            tg = _make_fake_telegram()
            sleep_mock = AsyncMock(return_value=None)

            monitor = CookieMonitor(
                settings_mgr,
                tg,
                recheck_delay=60.0,
                invalid_throttle=24 * 3600.0,
                state_path=state_path,
                now_fn=clock,
                sleep_fn=sleep_mock,
            )

            # Single invalid followed by valid on recheck -> no alert
            monitor._check_nav = AsyncMock(side_effect=['invalid', 'valid'])
            await monitor._check_login_validity()
            self.assertEqual(tg.provider.send_message.await_count, 0)
            sleep_mock.assert_awaited_once_with(60.0)

            # Two consecutive invalids -> sends invalid alert once
            monitor._check_nav = AsyncMock(side_effect=['invalid', 'invalid'])
            await monitor._check_login_validity()
            self.assertEqual(tg.provider.send_message.await_count, 1)

            # Within 24h throttle window -> suppressed
            clock.advance(3600.0)
            monitor._check_nav = AsyncMock(side_effect=['invalid', 'invalid'])
            await monitor._check_login_validity()
            self.assertEqual(tg.provider.send_message.await_count, 1)

            # After 24h throttle window -> sends again
            clock.advance(24 * 3600.0)
            monitor._check_nav = AsyncMock(side_effect=['invalid', 'invalid'])
            await monitor._check_login_validity()
            self.assertEqual(tg.provider.send_message.await_count, 2)

            # Recovery to valid -> sends recovery alert and clears throttle state
            monitor._check_nav = AsyncMock(return_value='valid')
            await monitor._check_login_validity()
            self.assertEqual(tg.provider.send_message.await_count, 3)

    async def test_get_status_returns_expected_keys_and_never_leaks_cookie(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, 'cookie_state.json')
            expiry_ts = 1800000000
            clock = FakeClock(expiry_ts - 10 * 86400)
            secret_cookie = f'SESSDATA=super_secret_value,{expiry_ts},99999; bili_jct=topsecret'
            settings_mgr = FakeSettingsManager(secret_cookie)
            tg = _make_fake_telegram()

            monitor = CookieMonitor(
                settings_mgr,
                tg,
                state_path=state_path,
                now_fn=clock,
                sleep_fn=AsyncMock(return_value=None),
            )
            monitor._check_nav = AsyncMock(return_value='valid')
            await monitor.run_once()

            status = monitor.get_status()
            self.assertEqual(
                set(status.keys()),
                {
                    'has_cookie',
                    'expiry_ts',
                    'expiry_at',
                    'remaining_days',
                    'login_status',
                    'last_checked_at',
                },
            )
            self.assertTrue(status['has_cookie'])
            self.assertEqual(status['expiry_ts'], expiry_ts)
            self.assertEqual(status['login_status'], 'valid')

            serialized = str(status)
            self.assertNotIn('SESSDATA', serialized)
            self.assertNotIn('super_secret_value', serialized)
            self.assertNotIn('topsecret', serialized)


if __name__ == '__main__':
    unittest.main()
