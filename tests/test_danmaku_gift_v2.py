import asyncio
import base64
import os
import sys
import unittest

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

from blrec.core.models import GiftSendMsg  # noqa: E402


def _pb_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_int_field(field_num: int, val: int) -> bytes:
    return _pb_varint((field_num << 3) | 0) + _pb_varint(val)


def _pb_bytes_field(field_num: int, payload: bytes) -> bytes:
    return _pb_varint((field_num << 3) | 2) + _pb_varint(len(payload)) + payload


def _pb_str_field(field_num: int, text: str) -> bytes:
    return _pb_bytes_field(field_num, text.encode('utf-8'))


class TestGiftSendMsgV2(unittest.TestCase):
    def test_from_danmu_v2_decodes_protobuf_gifts(self) -> None:
        gift_a = (
            _pb_str_field(2, '小花花')
            + _pb_int_field(3, 5)
            + _pb_int_field(5, 100)
            + _pb_str_field(8, 'gold')
            + _pb_int_field(10, 1765980000)
        )
        gift_b = (
            _pb_str_field(2, '小心心')
            + _pb_int_field(3, 2)
            + _pb_int_field(5, 0)
            + _pb_str_field(8, 'silver')
            + _pb_int_field(10, 1765980005)
        )
        raw = (
            _pb_int_field(1, 123456)
            + _pb_str_field(2, '測試觀眾')
            + _pb_bytes_field(10, gift_a)
            + _pb_bytes_field(10, gift_b)
        )
        danmu = {
            'cmd': 'SEND_GIFT_V2',
            'data': {'pb': base64.b64encode(raw).decode('ascii')},
        }

        items = GiftSendMsg.from_danmu_v2(danmu)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].uid, 123456)
        self.assertEqual(items[0].uname, '測試觀眾')
        self.assertEqual(items[0].gift_name, '小花花')
        self.assertEqual(items[0].count, 5)
        self.assertEqual(items[0].coin_type, 'gold')
        self.assertEqual(items[0].price, 100)
        self.assertEqual(items[0].timestamp, 1765980000)
        self.assertEqual(items[1].gift_name, '小心心')
        self.assertEqual(items[1].coin_type, 'silver')

    def test_from_danmu_v2_uses_nested_user_info_fallback(self) -> None:
        base_user = _pb_str_field(1, '巢狀暱稱')
        user_info = _pb_int_field(1, 888999) + _pb_bytes_field(2, base_user)
        gift = _pb_str_field(2, '牛哇牛哇') + _pb_int_field(3, 1) + _pb_str_field(8, 'gold')
        raw = _pb_bytes_field(10, gift) + _pb_bytes_field(15, user_info)

        items = GiftSendMsg.from_danmu_v2(
            {'cmd': 'SEND_GIFT_V2', 'data': {'pb': base64.b64encode(raw).decode('ascii')}}
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].uid, 888999)
        self.assertEqual(items[0].uname, '巢狀暱稱')
        self.assertEqual(items[0].gift_name, '牛哇牛哇')

    def test_from_danmu_v2_handles_plain_json_and_empty(self) -> None:
        plain = {
            'cmd': 'SEND_GIFT_V2',
            'data': {
                'giftName': '粉絲團燈牌',
                'num': 1,
                'coin_type': 'gold',
                'price': 100,
                'uid': 42,
                'uname': '老用戶',
                'timestamp': 1765980100,
            },
        }
        items = GiftSendMsg.from_danmu_v2(plain)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].gift_name, '粉絲團燈牌')
        self.assertEqual(GiftSendMsg.from_danmu_v2({'cmd': 'SEND_GIFT_V2', 'data': {}}), [])


if __name__ == '__main__':
    unittest.main()
