import os
import sys
import unittest

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.hls.cdn_pool import (
    MultiCDNHostPool,
    SharedCDNPool,
    directory_of,
    hostname_of,
    is_cn_host,
    is_overseas_host,
    is_p2p_host,
    swap_host,
)


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class TestCdnPoolHelpers(unittest.TestCase):
    def test_url_and_host_classification_helpers(self) -> None:
        url = 'https://D1--ov-gotcha05.bilivideo.com/live-bvc/12345/live_1.m3u8?foo=1'
        self.assertEqual(hostname_of(url), 'd1--ov-gotcha05.bilivideo.com')
        self.assertEqual(hostname_of(''), '')
        self.assertEqual(directory_of(url), '/live-bvc/12345/')
        self.assertEqual(
            swap_host(url, 'd1--cn-gotcha04.bilivideo.com'),
            'https://d1--cn-gotcha04.bilivideo.com/live-bvc/12345/live_1.m3u8?foo=1',
        )

        self.assertTrue(is_overseas_host('d1--ov-gotcha05.bilivideo.com'))
        self.assertFalse(is_overseas_host('d1--cn-gotcha05.bilivideo.com'))

        self.assertTrue(is_cn_host('d1--cn-gotcha04.bilivideo.com'))
        self.assertTrue(is_cn_host('edge-cn-01.bilivideo.com'))
        self.assertFalse(is_cn_host('d1--ov-gotcha05.bilivideo.com'))

        self.assertTrue(is_p2p_host('abc.mcdn.bilivideo.com'))
        self.assertTrue(is_p2p_host('node.szbdyd.com'))
        self.assertTrue(is_p2p_host('d1--cn-gotcha302.bilivideo.com'))
        self.assertFalse(is_p2p_host('d1--ov-gotcha05.bilivideo.com'))


class TestMultiCDNHostPool(unittest.TestCase):
    def test_register_candidates_filters_p2p_and_sets_overseas_preference(self) -> None:
        clock = FakeClock()
        pool = MultiCDNHostPool(now_fn=clock)
        origin = 'https://d1--ov-gotcha05.bilivideo.com/live-bvc/1/index.m3u8'
        candidates = [
            'https://p2p.mcdn.bilivideo.com/live-bvc/1/index.m3u8',
            'https://d1--ov-gotcha07.bilivideo.com/live-bvc/1/index.m3u8',
            'https://d1--cn-gotcha04.bilivideo.com/live-bvc/1/index.m3u8',
        ]
        pool.register_candidates(origin, candidates, include_known_fmp4=False)

        self.assertTrue(pool._prefer_overseas)
        self.assertIn('d1--ov-gotcha05.bilivideo.com', pool._health)
        self.assertTrue(pool._health['d1--ov-gotcha05.bilivideo.com'].proven)
        self.assertNotIn('p2p.mcdn.bilivideo.com', pool._health)
        self.assertIn('d1--ov-gotcha07.bilivideo.com', pool._health)
        self.assertIn('d1--cn-gotcha04.bilivideo.com', pool._health)

    def test_failure_http_404_ignored_and_400_deduplicated(self) -> None:
        clock = FakeClock()
        pool = MultiCDNHostPool(now_fn=clock)
        host = 'd1--ov-gotcha05.bilivideo.com'
        pool.add(host, proven=True)

        pool.failure(host, status_code=404)
        self.assertEqual(pool._health[host].failures, 0)
        self.assertEqual(pool._health[host].blocked_until, 0.0)

        pool.failure(host, status_code=400)
        self.assertEqual(pool._health[host].failures, 1)
        first_blocked = pool._health[host].blocked_until
        self.assertGreater(first_blocked, clock.t)

        # Within 2.0s deduplication window: ignored
        clock.advance(1.0)
        pool.failure(host, status_code=400)
        self.assertEqual(pool._health[host].failures, 1)

        # After 2.0s window: increments again
        clock.advance(1.5)
        pool.failure(host, status_code=400)
        self.assertEqual(pool._health[host].failures, 2)

    def test_failure_http_403_permanent_ban_never_unbanned(self) -> None:
        clock = FakeClock()
        pool = MultiCDNHostPool(now_fn=clock)
        bad_host = 'd1--ov-gotcha05.bilivideo.com'
        good_host = 'd1--ov-gotcha07.bilivideo.com'
        pool.add(bad_host, proven=True)
        pool.add(good_host, proven=True)

        pool.failure(bad_host, status_code=403)
        entry = pool._health[bad_host]
        self.assertTrue(entry.banned)
        self.assertTrue(entry.permanent_ban)
        self.assertEqual(pool.pick(count=2), [good_host])

        # Advance well past temporary unban cooldown (180s)
        clock.advance(600.0)
        self.assertEqual(pool.pick(count=2), [good_host])
        self.assertTrue(pool._health[bad_host].banned)

    def test_empty_replies_temp_ban_and_unban_after_cooldown(self) -> None:
        clock = FakeClock()
        pool = MultiCDNHostPool(now_fn=clock)
        flaky_host = 'd1--ov-gotcha05.bilivideo.com'
        good_host = 'd1--ov-gotcha07.bilivideo.com'
        pool.add(flaky_host, proven=True)
        pool.add(good_host, proven=True)

        for _ in range(3):
            pool.failure(flaky_host, received_bytes=0, status_code=502)

        entry = pool._health[flaky_host]
        self.assertTrue(entry.banned)
        self.assertFalse(entry.permanent_ban)
        self.assertEqual(pool.pick(count=2), [good_host])

        # Before 180s cooldown, still banned
        clock.advance(100.0)
        self.assertEqual(pool.pick(count=2), [good_host])

        # At/after 180s cooldown, unbanned and eligible again
        clock.advance(85.0)
        picked = pool.pick(count=2)
        self.assertIn(flaky_host, picked)
        self.assertFalse(pool._health[flaky_host].banned)

    def test_penalize_slow_triggers_cooldown_and_sticky_breaks(self) -> None:
        clock = FakeClock()
        pool = MultiCDNHostPool(now_fn=clock)
        slow_host = 'd1--ov-gotcha05.bilivideo.com'
        fast_host = 'd1--ov-gotcha07.bilivideo.com'
        pool.add(slow_host, proven=True)
        pool.add(fast_host, proven=True)
        pool.success(slow_host, fb_ms=100.0, bps=2_000_000.0)
        pool.success(fast_host, fb_ms=120.0, bps=2_000_000.0)

        # Three slow penalties within 600s trigger 300s slow cooldown
        for _ in range(3):
            clock.advance(10.0)
            pool.penalize_slow(slow_host, elapsed_ms=4500.0)

        self.assertGreater(pool._health[slow_host].slow_cooldown_until, clock.t)
        picked = pool.pick_with_sticky(slow_host, count=2)
        self.assertEqual(picked[0], fast_host)

    def test_overseas_preference_avoids_cn_host_in_pick_and_sticky(self) -> None:
        clock = FakeClock()
        pool = MultiCDNHostPool(now_fn=clock)
        ov_origin = 'https://d1--ov-gotcha05.bilivideo.com/live-bvc/1/index.m3u8'
        cn_cand = 'https://d1--cn-gotcha04.bilivideo.com/live-bvc/1/index.m3u8'
        pool.register_candidates(ov_origin, [cn_cand], include_known_fmp4=False)
        pool.success('d1--ov-gotcha05.bilivideo.com', fb_ms=180.0, bps=1_000_000.0)
        pool.success('d1--cn-gotcha04.bilivideo.com', fb_ms=50.0, bps=5_000_000.0)

        # Even with lower latency, CN host is deprioritized when prefer_overseas is True
        self.assertEqual(pool.pick(count=2)[0], 'd1--ov-gotcha05.bilivideo.com')
        self.assertEqual(
            pool.pick_with_sticky('d1--cn-gotcha04.bilivideo.com', count=2)[0],
            'd1--ov-gotcha05.bilivideo.com',
        )

    def test_shared_cdn_pool_resets_on_directory_change(self) -> None:
        shared = SharedCDNPool()
        pool1 = shared.get_pool(
            'https://d1--ov-gotcha05.bilivideo.com/live-bvc/streamA/index.m3u8',
            include_known_fmp4=False,
        )
        pool2 = shared.get_pool(
            'https://d1--ov-gotcha07.bilivideo.com/live-bvc/streamA/seg1.m4s',
            include_known_fmp4=False,
        )
        pool3 = shared.get_pool(
            'https://d1--ov-gotcha05.bilivideo.com/live-bvc/streamB/index.m3u8',
            include_known_fmp4=False,
        )
        self.assertIs(pool1, pool2)
        self.assertIsNot(pool1, pool3)


if __name__ == '__main__':
    unittest.main()
