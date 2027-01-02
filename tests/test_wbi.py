from __future__ import annotations

import os
import sys
import unittest

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.wbi import build_query, encode_value, extract_key, make_key


class TestWbi(unittest.TestCase):
    def test_extract_key(self) -> None:
        url = 'https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png'
        self.assertEqual(extract_key(url), '7cd084941338484aae1ad9425b84077c')

    def test_make_key(self) -> None:
        img_key = '7cd084941338484aae1ad9425b84077c'
        sub_key = '4932caff0ff746eab6f01bf08b70ac45'
        self.assertEqual(make_key(img_key, sub_key), 'ea1db124af3c7062474693fa704f4ff8')

    def test_encode_value(self) -> None:
        self.assertEqual(encode_value(")-_-( F**' 哔~!"), '-_-%20F%20%E5%93%94~')

    def test_build_query(self) -> None:
        img_key = '7cd084941338484aae1ad9425b84077c'
        sub_key = '4932caff0ff746eab6f01bf08b70ac45'
        key = make_key(img_key, sub_key)
        ts = 1748867128
        params = [('foo', ")-_-( F**' 哔~!"), ('bar', 2333)]
        expected = (
            'bar=2333&foo=-_-%20F%20%E5%93%94~&wts=1748867128'
            '&w_rid=6ba96e28a3f09b40e704f1e4b4f8e3e3'
        )
        self.assertEqual(build_query(key, ts, params), expected)


if __name__ == '__main__':
    unittest.main()
