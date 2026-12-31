import base64
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

import attr

from blrec.bili.typing import Danmaku

_CST_TZ = timezone(timedelta(hours=8))


def _parse_history_ts_ms(item: Dict[str, Any]) -> Optional[int]:
    check_info = item.get('check_info')
    if isinstance(check_info, dict):
        ts_val = check_info.get('ts')
        if isinstance(ts_val, (int, float)) and not isinstance(ts_val, bool) and ts_val >= 1_000_000_000:
            if ts_val < 10_000_000_000:
                return int(ts_val * 1000)
            return int(ts_val)
    timeline = item.get('timeline')
    if isinstance(timeline, str) and timeline.strip():
        try:
            dt = datetime.strptime(timeline.strip(), '%Y-%m-%d %H:%M:%S').replace(tzinfo=_CST_TZ)
            return int(dt.timestamp() * 1000)
        except ValueError:
            pass
    return None


def _read_pb_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    val = 0
    shift = 0
    n = len(buf)
    while pos < n:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 70:
            raise ValueError('Protobuf varint overflow')
    raise ValueError('Truncated protobuf varint')


def _parse_pb_fields(buf: bytes) -> List[Tuple[int, int, object]]:
    """Minimal zero-dependency Protobuf wire decoder returning (field_num, wire_type, value)."""
    fields: List[Tuple[int, int, object]] = []
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_pb_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = _read_pb_varint(buf, pos)
            fields.append((field_num, 0, val))
        elif wire_type == 1:
            if pos + 8 > n:
                break
            fields.append((field_num, 1, buf[pos : pos + 8]))
            pos += 8
        elif wire_type == 2:
            length, pos = _read_pb_varint(buf, pos)
            if pos + length > n:
                break
            fields.append((field_num, 2, buf[pos : pos + length]))
            pos += length
        elif wire_type == 5:
            if pos + 4 > n:
                break
            fields.append((field_num, 5, buf[pos : pos + 4]))
            pos += 4
        else:
            break
    return fields


@attr.s(auto_attribs=True, frozen=True, slots=True)
class DanmuMsg:
    mode: int
    size: int  # font size
    color: int
    date: int  # a timestamp in miliseconds
    dmid: int
    pool: int
    uid_hash: str
    uid: int
    uname: str  # sender name
    text: str

    @staticmethod
    def from_danmu(danmu: Danmaku) -> 'DanmuMsg':
        info = danmu['info']
        return DanmuMsg(
            mode=int(info[0][1]),
            size=int(info[0][2]),
            color=int(info[0][3]),
            date=int(info[0][4]),
            dmid=int(info[0][5]),
            pool=int(info[0][6]),
            uid_hash=info[0][7],
            uid=int(info[2][0]),
            uname=info[2][1],
            text=info[1],
        )

    @staticmethod
    def from_history(item: Dict[str, Any]) -> Optional['DanmuMsg']:
        if not isinstance(item, dict):
            return None
        text = item.get('text')
        if not isinstance(text, str) or not text:
            return None
        date_ms = _parse_history_ts_ms(item)
        if date_ms is None:
            return None
        try:
            uid = int(item.get('uid') or 0)
        except (TypeError, ValueError):
            uid = 0
        uname = str(item.get('nickname') or '')
        try:
            mode = int(item.get('mode') or 1)
        except (TypeError, ValueError):
            mode = 1
        return DanmuMsg(
            mode=mode,
            size=25,
            color=16777215,
            date=date_ms,
            dmid=0,
            pool=0,
            uid_hash='',
            uid=uid,
            uname=uname,
            text=text,
        )


@attr.s(auto_attribs=True, slots=True, frozen=True)
class UserToastMsg:
    start_time: int  # timestamp in seconds
    uid: int
    username: str
    unit: str
    num: int
    price: int
    role_name: str
    guard_level: str
    toast_msg: str

    @staticmethod
    def from_danmu(danmu: Danmaku) -> 'UserToastMsg':
        data = danmu['data']
        return UserToastMsg(
            start_time=data['start_time'],
            uid=data['uid'],
            username=data['username'],
            unit=data['unit'],
            num=data['num'],
            price=data['price'],
            role_name=data['role_name'],
            guard_level=data['guard_level'],
            toast_msg=data['toast_msg'].replace('<%', '').replace('%>', ''),
        )

    @staticmethod
    def from_danmu_v2(danmu: Danmaku) -> 'UserToastMsg':
        data = danmu.get('data') or {}
        sender_uinfo = data.get('sender_uinfo') or {}
        sender_base = sender_uinfo.get('base') or {}
        guard_info = data.get('guard_info') or {}
        pay_info = data.get('pay_info') or {}

        uid = int(sender_uinfo.get('uid') or data.get('uid') or 0)
        username = str(
            sender_base.get('name') or data.get('username') or data.get('uname') or ''
        )
        raw_guard_level = guard_info.get('guard_level')
        if raw_guard_level is None:
            raw_guard_level = data.get('guard_level')
        guard_level = str(raw_guard_level) if raw_guard_level is not None else ''
        role_name = str(guard_info.get('role_name') or data.get('role_name') or '')
        start_time = int(guard_info.get('start_time') or data.get('start_time') or 0)
        if start_time <= 0:
            start_time = int(time.time())
        raw_num = pay_info.get('num')
        if raw_num is None:
            raw_num = data.get('num')
        num = int(raw_num) if raw_num is not None else 1
        unit = str(pay_info.get('unit') or data.get('unit') or '')
        raw_price = pay_info.get('price')
        if raw_price is None:
            raw_price = data.get('price')
        price = int(raw_price) if raw_price is not None else 0
        toast_msg = str(data.get('toast_msg') or '').replace('<%', '').replace('%>', '')

        return UserToastMsg(
            start_time=start_time,
            uid=uid,
            username=username,
            unit=unit,
            num=num,
            price=price,
            role_name=role_name,
            guard_level=guard_level,
            toast_msg=toast_msg,
        )


@attr.s(auto_attribs=True, frozen=True, slots=True)
class GiftSendMsg:
    gift_name: str
    count: int
    coin_type: Literal['sliver', 'silver', 'gold']
    price: int
    uid: int
    uname: str
    timestamp: int  # timestamp in seconds
    is_red_pocket: bool = False
    tid: str = ''

    @staticmethod
    def from_danmu(danmu: Danmaku) -> 'GiftSendMsg':
        data = danmu['data']
        return GiftSendMsg(
            gift_name=data['giftName'],
            count=int(data['num']),
            coin_type=data['coin_type'],
            price=int(data['price']),
            uid=int(data['uid']),
            uname=data['uname'],
            timestamp=int(data['timestamp']),
            tid=str(data.get('tid') or '').strip(),
        )

    @staticmethod
    def from_danmu_v2(danmu: Danmaku) -> List['GiftSendMsg']:
        """Decode Bilibili SEND_GIFT_V2 Base64 Protobuf payload (data.pb) into GiftSendMsg list."""
        data = danmu.get('data') or {}
        pb_b64 = data.get('pb')
        if not isinstance(pb_b64, str) or not pb_b64:
            # Fallback if a SEND_GIFT_V2 wrapper ever carries plain JSON keys directly
            if 'giftName' in data:
                return [GiftSendMsg.from_danmu(danmu)]
            return []

        raw = base64.b64decode(pb_b64)
        top_fields = _parse_pb_fields(raw)
        uid = 0
        uname = ''
        gift_chunks: List[bytes] = []
        user_info_chunk: bytes = b''

        for fnum, wtype, val in top_fields:
            if fnum == 1 and wtype == 0:
                uid = int(val)  # type: ignore[arg-type]
            elif fnum == 2 and wtype == 2 and isinstance(val, bytes):
                uname = val.decode('utf-8', errors='replace')
            elif fnum == 10 and wtype == 2 and isinstance(val, bytes):
                gift_chunks.append(val)
            elif fnum == 15 and wtype == 2 and isinstance(val, bytes):
                user_info_chunk = val

        # Fallback uid / uname from nested user_info (field 15 -> 1: uid, 2->1: uname)
        if (not uid or not uname) and user_info_chunk:
            for fnum, wtype, val in _parse_pb_fields(user_info_chunk):
                if fnum == 1 and wtype == 0 and not uid:
                    uid = int(val)  # type: ignore[arg-type]
                elif fnum == 2 and wtype == 2 and isinstance(val, bytes) and not uname:
                    for bfnum, bwtype, bval in _parse_pb_fields(val):
                        if bfnum == 1 and bwtype == 2 and isinstance(bval, bytes):
                            uname = bval.decode('utf-8', errors='replace')
                            break

        results: List[GiftSendMsg] = []
        now_sec = int(time.time())
        for chunk in gift_chunks:
            g_name = ''
            g_count = 1
            g_price = 0
            g_coin = 'silver'
            g_ts = 0
            for fnum, wtype, val in _parse_pb_fields(chunk):
                if fnum == 2 and wtype == 2 and isinstance(val, bytes):
                    g_name = val.decode('utf-8', errors='replace')
                elif fnum == 3 and wtype == 0:
                    g_count = max(1, int(val))  # type: ignore[arg-type]
                elif fnum == 5 and wtype == 0:
                    g_price = int(val)  # type: ignore[arg-type]
                elif fnum == 8 and wtype == 2 and isinstance(val, bytes):
                    g_coin = val.decode('utf-8', errors='replace') or 'silver'
                elif fnum == 10 and wtype == 0:
                    g_ts = int(val)  # type: ignore[arg-type]
            if not g_name:
                continue
            coin_norm: Literal['sliver', 'silver', 'gold'] = 'gold' if g_coin == 'gold' else 'silver'
            results.append(
                GiftSendMsg(
                    gift_name=g_name,
                    count=g_count,
                    coin_type=coin_norm,
                    price=g_price,
                    uid=uid,
                    uname=uname,
                    timestamp=g_ts if g_ts > 0 else now_sec,
                )
            )
        return results

    @staticmethod
    def from_red_pocket(danmu: Danmaku) -> 'GiftSendMsg':
        """Parse POPULARITY_RED_POCKET_NEW into a gold GiftSendMsg (10 batteries = 1 yuan = 1000 gold seeds)."""
        data = danmu.get('data') or {}
        raw_price = int(data.get('price') or 0)
        count = max(1, int(data.get('num') or 1))
        gift_name = str(data.get('gift_name') or '').strip() or '人气红包'
        uid = int(data.get('uid') or 0)
        uname = str(data.get('uname') or '')
        timestamp = int(
            data.get('start_time') or data.get('current_time') or time.time()
        )
        return GiftSendMsg(
            gift_name=gift_name,
            count=count,
            coin_type='gold',
            price=raw_price * 100,
            uid=uid,
            uname=uname,
            timestamp=timestamp,
            is_red_pocket=True,
        )


@attr.s(auto_attribs=True, frozen=True, slots=True)
class GuardBuyMsg:
    gift_name: str
    count: int
    price: int
    uid: int
    uname: str
    guard_level: int  # 1 总督, 2 提督, 3 舰长
    timestamp: int  # timestamp in seconds

    @staticmethod
    def from_danmu(danmu: Danmaku) -> 'GuardBuyMsg':
        data = danmu['data']
        return GuardBuyMsg(
            gift_name=data['gift_name'],
            count=int(data['num']),
            price=int(data['price']),
            uid=int(data['uid']),
            uname=data['username'],
            guard_level=int(data['guard_level']),
            timestamp=int(data['start_time']),
        )


@attr.s(auto_attribs=True, frozen=True, slots=True)
class SuperChatMsg:
    gift_name: str
    count: int
    price: int
    rate: int
    time: int  # duration in seconds
    message: str
    uid: int
    uname: str
    timestamp: int  # timestamp in seconds

    @staticmethod
    def from_danmu(danmu: Danmaku) -> 'SuperChatMsg':
        data = danmu['data']
        return SuperChatMsg(
            gift_name=data['gift']['gift_name'],
            count=int(data['gift']['num']),
            price=int(data['price']),
            rate=int(data['rate']),
            time=int(data['time']),
            message=data['message'],
            uid=int(data['uid']),
            uname=data['user_info']['uname'],
            timestamp=int(data['ts']),
        )

    @staticmethod
    def from_message_list(item: Dict[str, Any]) -> Optional['SuperChatMsg']:
        if not isinstance(item, dict):
            return None
        ts_raw = item.get('start_time')
        if ts_raw is None or isinstance(ts_raw, bool):
            return None
        try:
            start_time = int(ts_raw)
        except (TypeError, ValueError):
            return None
        if start_time <= 0:
            return None

        duration: Optional[int] = None
        end_raw = item.get('end_time')
        if end_raw is not None and not isinstance(end_raw, bool):
            try:
                end_time = int(end_raw)
                if end_time > start_time:
                    duration = end_time - start_time
            except (TypeError, ValueError):
                pass
        if duration is None:
            try:
                duration = int(item.get('time') or 0)
            except (TypeError, ValueError):
                duration = 0

        gift = item.get('gift')
        if not isinstance(gift, dict):
            gift = {}
        gift_name = str(gift.get('gift_name') or '醒目留言')
        try:
            count = int(gift.get('num') or 1)
        except (TypeError, ValueError):
            count = 1

        user_info = item.get('user_info')
        if not isinstance(user_info, dict):
            user_info = {}
        uname = str(user_info.get('uname') or '')

        try:
            price = int(item.get('price') or 0)
        except (TypeError, ValueError):
            price = 0
        try:
            rate = int(item.get('rate') or 1000)
        except (TypeError, ValueError):
            rate = 1000
        try:
            uid = int(item.get('uid') or 0)
        except (TypeError, ValueError):
            uid = 0
        message = str(item.get('message') or '')

        return SuperChatMsg(
            gift_name=gift_name,
            count=count,
            price=price,
            rate=rate,
            time=duration,
            message=message,
            uid=uid,
            uname=uname,
            timestamp=start_time,
        )
