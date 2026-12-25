import asyncio
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import requests
from reactivex import Observable

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)


async def _import_targets():
    import blrec.setting  # noqa: F401  # avoid circular import order in blrec.core
    from blrec.core.operators.request_exception_handler import RequestExceptionHandler
    from blrec.hls.operators.playlist_fetcher import PlaylistFetcher

    return RequestExceptionHandler, PlaylistFetcher


RequestExceptionHandler, PlaylistFetcher = asyncio.run(_import_targets())


def _make_http_error(status: int, url: str) -> requests.HTTPError:
    resp = requests.Response()
    resp.status_code = status
    resp.url = url
    resp.reason = 'Bad Request' if status == 400 else 'Not Found'
    return requests.HTTPError(f'{status} Client Error for url: {url}', response=resp)


class TestHttp400RetryHandling(unittest.TestCase):
    def test_request_exception_handler_400_rotates_backoffs_and_throttles_warning(self) -> None:
        resolver = MagicMock()
        handler = RequestExceptionHandler(resolver)
        err_url = 'https://d1--ov-gotcha207b.bilivideo.com/live-bvc/851747/live_test_bluray/index.m3u8?token=abc'

        attempts = {'n': 0}

        def _subscribe(observer, scheduler=None):
            attempts['n'] += 1
            if attempts['n'] <= 6:
                observer.on_error(_make_http_error(400, err_url))
            else:
                observer.on_next('ok')
                observer.on_completed()

        source = Observable(_subscribe)
        results = []
        sleeps = []

        with (
            patch('blrec.core.operators.request_exception_handler.time.sleep', side_effect=sleeps.append),
            patch('blrec.core.operators.request_exception_handler.logger') as mock_logger,
        ):
            handler(source).subscribe(on_next=results.append)

        self.assertEqual(results, ['ok'])
        self.assertEqual(attempts['n'], 7)
        # Every 400 resets URL and rotates routes
        self.assertEqual(resolver.reset.call_count, 6)
        self.assertEqual(resolver.rotate_routes.call_count, 6)
        # 400 must NOT trigger HEVC 404 fallback
        resolver.mark_hevc_404.assert_not_called()
        # Warning only logged at 5th consecutive 400 (debug on 1,2,3,4,6)
        self.assertEqual(mock_logger.warning.call_count, 1)
        self.assertEqual(mock_logger.debug.call_count, 5)
        # Progressive backoff reaches 5.0s cap
        self.assertGreaterEqual(len(sleeps), 4)
        self.assertAlmostEqual(sleeps[-1], 5.0, delta=0.2)

    def test_playlist_fetcher_stops_after_first_round_on_400(self) -> None:
        live = MagicMock()
        live.room_id = 25034104
        live.headers = {}
        resolver = MagicMock()
        url_a = 'https://d1--ov-gotcha207.bilivideo.com/live-bvc/111/live_test/index.m3u8?expires=1'
        url_b = 'https://d1--ov-gotcha207b.bilivideo.com/live-bvc/111/live_test/index.m3u8?expires=1'
        resolver.candidate_urls = [url_a, url_b]

        fetcher = PlaylistFetcher(live, requests.Session(), stream_url_resolver=resolver)
        called_hosts = []

        def _fail_400(pool, host, active_url):
            called_hosts.append(host)
            raise _make_http_error(400, f'https://{host}/live-bvc/111/live_test/index.m3u8')

        with patch.object(fetcher, '_fetch_playlist_from_host', side_effect=_fail_400):
            with self.assertRaises(requests.HTTPError) as ctx:
                fetcher._fetch_playlist_with_fallback(url_a, hedge_pool=None, hedge_delay_sec=0.2)

        self.assertEqual(ctx.exception.response.status_code, 400)
        # Only tried each API candidate host once (round 0), did NOT hammer 3 rounds (6 calls)
        self.assertEqual(len(called_hosts), 2)
        self.assertEqual(set(called_hosts), {'d1--ov-gotcha207.bilivideo.com', 'd1--ov-gotcha207b.bilivideo.com'})


if __name__ == '__main__':
    unittest.main()
