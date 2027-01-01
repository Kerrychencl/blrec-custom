from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import TYPE_CHECKING, Any, Dict, Final, List, Optional
from urllib.parse import quote

import aiohttp
from jsonpath import jsonpath
from loguru import logger
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_exponential

if TYPE_CHECKING:
    from blrec.setting.typing import HevcStrategy

from .api import BASE_HEADERS, AppApi, WebApi
from .exceptions import (
    LiveRoomEncrypted,
    LiveRoomHidden,
    LiveRoomLocked,
    NoAlternativeStreamAvailable,
    NoStreamAvailable,
    NoStreamCodecAvailable,
    NoStreamFormatAvailable,
    NoStreamQualityAvailable,
)
from .helpers import extract_codecs, extract_formats, extract_streams
from .models import LiveStatus, RoomInfo, UserInfo
from .net import get_connector, timeout
from .typing import ApiPlatform, QualityNumber, ResponseData, StreamCodec, StreamFormat

__all__ = ('Live',)

_INFO_PATTERN = re.compile(rb'<script>\s*window\.__NEPTUNE_IS_MY_WAIFU__\s*=\s*(\{.*?\})\s*</script>')
_LIVE_STATUS_PATTERN = re.compile(rb'"live_status"\s*:\s*(\d)')
_HEVC_SUFFIX_RE = re.compile(r'_(?:prohevc|minihevc|hevc|bluray)$', re.IGNORECASE)
_GOTCHA_PRIORITY = {'04': 0, '09': 1, '08': 2, '05': 3, '07': 4}
_VALID_HEVC_STRATEGIES = frozenset(('off', 'on_bluray', 'always'))


def _normalize_stream_key(path_or_url: str) -> str:
    raw = (path_or_url or '').strip()
    if not raw:
        return ''
    path = raw.split('?', 1)[0]
    if '://' in path:
        path = path.split('://', 1)[1]
        slash = path.find('/')
        path = path[slash:] if slash >= 0 else ''
    parts = [p for p in path.split('/') if p]
    if not parts:
        return ''
    last_lower = parts[-1].lower()
    if len(parts) >= 2 and (last_lower in ('index.m3u8', 'index.mpd') or last_lower.endswith('.m4s')):
        name = parts[-2]
    else:
        name = parts[-1].rsplit('.', 1)[0]
    return _HEVC_SUFFIX_RE.sub('', name)


def _sort_by_host(info: Any) -> int:
    host = info['host']
    if match := re.search(r'gotcha(\d+)', host):
        num = match.group(1)
        return _GOTCHA_PRIORITY.get(num, 1000 + int(num))
    if 'mcdn' in host:
        return 2000
    if re.search(r'cn-[a-z]+-[a-z]+', host):
        return 5000
    return 10000


class Live:
    _USER_INFO_CACHE_TTL: Final[float] = 600.0

    def __init__(self, room_id: int, user_agent: str = '', cookie: str = '') -> None:
        self._logger = logger.bind(room_id=room_id)
        self._room_id = room_id
        self._user_agent = user_agent
        self._cookie = cookie
        self._update_headers()
        self._html_page_url = f'https://live.bilibili.com/{room_id}'
        self._session = aiohttp.ClientSession(
            connector=get_connector(), connector_owner=False, raise_for_status=True, trust_env=True, timeout=timeout
        )
        self._appapi = AppApi(self._session, self.headers, room_id=room_id)
        self._webapi = WebApi(self._session, self.headers, room_id=room_id)
        self._room_info: RoomInfo
        self._user_info: UserInfo
        self._user_info_updated_at: Optional[float] = None
        self._no_flv_stream: bool
        self._hevc_fallback_until: float = 0.0
        self._hevc_fallback_stream_key: str = ''
        self._hevc_strategy: HevcStrategy = 'off'
        self._last_hevc_logged_live_start: int = 0

    @property
    def hevc_strategy(self) -> HevcStrategy:
        return self._hevc_strategy

    @hevc_strategy.setter
    def hevc_strategy(self, value: Any) -> None:
        normalized = str(value).strip().lower() if value is not None else 'off'
        if normalized in _VALID_HEVC_STRATEGIES:
            self._hevc_strategy = normalized  # type: ignore[assignment]
        else:
            self._hevc_strategy = 'off'

    def _set_api_attr(self, attr_name: str, value: Any) -> None:
        setattr(self._webapi, attr_name, value)
        setattr(self._appapi, attr_name, value)

    @property
    def base_api_urls(self) -> List[str]:
        return self._webapi.base_api_urls

    @base_api_urls.setter
    def base_api_urls(self, value: List[str]) -> None:
        self._set_api_attr('base_api_urls', value)

    @property
    def base_live_api_urls(self) -> List[str]:
        return self._webapi.base_live_api_urls

    @base_live_api_urls.setter
    def base_live_api_urls(self, value: List[str]) -> None:
        self._set_api_attr('base_live_api_urls', value)

    @property
    def base_play_info_api_urls(self) -> List[str]:
        return self._webapi.base_play_info_api_urls

    @base_play_info_api_urls.setter
    def base_play_info_api_urls(self, value: List[str]) -> None:
        self._set_api_attr('base_play_info_api_urls', value)

    @property
    def user_agent(self) -> str:
        return self._user_agent

    @user_agent.setter
    def user_agent(self, value: str) -> None:
        self._user_agent = value
        self._update_headers()
        self._set_api_attr('headers', self.headers)

    @property
    def cookie(self) -> str:
        return self._cookie

    @cookie.setter
    def cookie(self, value: str) -> None:
        self._cookie = value
        self._update_headers()
        self._set_api_attr('headers', self.headers)

    @property
    def headers(self) -> Dict[str, str]:
        return self._headers

    def _update_headers(self) -> None:
        def _sanitize(val: str) -> str:
            cleaned = val.replace('\r', '').replace('\n', '')
            if cleaned.isascii():
                return cleaned
            return ''.join(ch if ord(ch) < 128 else quote(ch, safe='') for ch in cleaned)

        self._headers = {
            **BASE_HEADERS,
            'Referer': f'https://live.bilibili.com/{self._room_id}',
            'User-Agent': _sanitize(self._user_agent) or BASE_HEADERS['User-Agent'],
            'Cookie': _sanitize(self._cookie),
        }

    @property
    def session(self) -> aiohttp.ClientSession:
        return self._session

    @property
    def appapi(self) -> AppApi:
        return self._appapi

    @property
    def webapi(self) -> WebApi:
        return self._webapi

    @property
    def room_id(self) -> int:
        return self._room_id

    @property
    def room_info(self) -> RoomInfo:
        return self._room_info

    @property
    def user_info(self) -> UserInfo:
        return self._user_info

    async def init(self) -> None:
        self._room_info = await self.get_room_info()
        self._user_info = await self.get_user_info(self._room_info.uid)
        if self._has_valid_user_info():
            self._user_info_updated_at = time.monotonic()
        self._no_flv_stream = False
        if self.is_living():
            streams = await self.get_live_streams()
            if streams:
                self._no_flv_stream = not extract_formats(streams, 'flv')

    async def deinit(self) -> None:
        await self._session.close()

    def has_no_flv_streams(self) -> bool:
        return self._no_flv_stream

    async def get_live_status(self) -> LiveStatus:
        try:
            live_status = await self._get_live_status_via_api()
        except Exception:
            live_status = await self._get_live_status_via_html_page()
        return LiveStatus(live_status)

    def is_living(self) -> bool:
        return self._room_info.live_status == LiveStatus.LIVE

    async def check_connectivity(self) -> bool:
        try:
            async with self._session.head(
                'https://live.bilibili.com/', timeout=3, headers={'User-Agent': self._headers['User-Agent']}
            ):
                return True
        except Exception as e:
            self._logger.warning(f'Check connectivity failed: {repr(e)}')
            return False

    def _has_valid_user_info(self) -> bool:
        info = getattr(self, '_user_info', None)
        return info is not None and isinstance(info.name, str) and bool(info.name.strip())

    async def update_info(
        self, raise_exception: bool = False, *, force_user_info: bool = False
    ) -> bool:
        return all(
            await asyncio.gather(
                self.update_user_info(
                    raise_exception=raise_exception, force=force_user_info
                ),
                self.update_room_info(raise_exception=raise_exception),
            )
        )

    async def update_user_info(
        self, raise_exception: bool = False, *, force: bool = False
    ) -> bool:
        if (
            not force
            and self._has_valid_user_info()
            and self._user_info_updated_at is not None
            and (time.monotonic() - self._user_info_updated_at) < self._USER_INFO_CACHE_TTL
        ):
            return True
        try:
            user_info = await self.get_user_info(self._room_info.uid)
        except Exception as e:
            self._logger.error(f'Failed to update user info: {repr(e)}')
            if raise_exception:
                raise
            return False
        if not user_info or not isinstance(user_info.name, str) or not user_info.name.strip():
            self._logger.warning('Ignored empty user info name; keeping cached user info')
            if raise_exception:
                raise ValueError('Empty user name')
            return False
        self._user_info = user_info
        self._user_info_updated_at = time.monotonic()
        return True

    async def update_room_info(self, raise_exception: bool = False) -> bool:
        try:
            self._room_info = await self.get_room_info()
            return True
        except Exception as e:
            self._logger.error(f'Failed to update room info: {repr(e)}')
            if raise_exception:
                raise
            return False

    @retry(
        retry=retry_if_exception_type((asyncio.TimeoutError, aiohttp.ClientError, ValueError)),
        wait=wait_exponential(max=10),
        stop=stop_after_delay(60),
    )
    async def get_room_info(self) -> RoomInfo:
        try:
            data = await self._get_room_info_via_api()
        except Exception:
            data = await self._get_room_info_via_html_page()
        return RoomInfo.from_data(data)

    @retry(
        retry=retry_if_exception_type((asyncio.TimeoutError, aiohttp.ClientError)),
        wait=wait_exponential(max=10),
        stop=stop_after_delay(60),
    )
    async def get_user_info(self, uid: int) -> UserInfo:
        try:
            return await self._get_user_info_via_api(uid)
        except Exception:
            return await self._get_user_info_via_html_page()

    async def get_timestamp(self) -> int:
        try:
            return await self.get_server_timestamp()
        except Exception as e:
            self._logger.warning(f'Failed to get timestamp from server: {repr(e)}')
            return int(time.time())

    async def get_server_timestamp(self) -> int:
        return await self._webapi.get_timestamp()

    async def get_play_infos(
        self, qn: QualityNumber = 10000, api_platform: ApiPlatform = 'web'
    ) -> List[Any]:
        api = self._webapi if api_platform == 'web' else self._appapi
        return await api.get_room_play_infos(self._room_id, qn)

    async def get_live_streams(
        self, qn: QualityNumber = 10000, api_platform: ApiPlatform = 'web'
    ) -> List[Any]:
        play_infos = await self.get_play_infos(qn, api_platform)
        for info in play_infos:
            self._check_room_play_info(info)
        return extract_streams(play_infos)

    def _pick_hevc_codecs(
        self, formats: List[Any], qn: QualityNumber, *, check_cooldown: bool = True
    ) -> Optional[List[Any]]:
        hevc_codecs = extract_codecs(formats, 'hevc')
        if not hevc_codecs:
            return None
        hevc_accept = jsonpath(hevc_codecs, '$[*].accept_qn[*]')
        hevc_curr = jsonpath(hevc_codecs, '$[*].current_qn')
        if qn not in hevc_accept or not all(q == qn for q in hevc_curr):
            return None
        if check_cooldown and self.is_hevc_fallback_active(stream_key=str(hevc_codecs[0].get('base_url', ''))):
            return None
        return hevc_codecs

    async def has_stream_format(
        self,
        stream_format: StreamFormat,
        *,
        qn: QualityNumber = 10000,
        api_platform: ApiPlatform = 'web',
        stream_codec: StreamCodec = 'avc',
    ) -> bool:
        streams = await self.get_live_streams(qn, api_platform=api_platform)
        if not streams:
            return False
        formats = extract_formats(streams, stream_format)
        if not formats:
            return False
        codecs = extract_codecs(formats, stream_codec)
        if not codecs and stream_format == 'fmp4' and stream_codec == 'avc':
            codecs = extract_codecs(formats, 'hevc')
        return bool(codecs)

    @staticmethod
    def _select_fallback_quality(
        current_qns: List[Any], accept_qns: List[Any]
    ) -> Optional[QualityNumber]:
        accept_ints = [int(q) for q in accept_qns if isinstance(q, (int, float))]
        curr_ints = [int(q) for q in current_qns if isinstance(q, (int, float))]
        for cand in (400, 250):
            if cand in accept_ints:
                return cand  # type: ignore[return-value]
        if curr_ints:
            return max(curr_ints)  # type: ignore[return-value]
        if accept_ints:
            return max(accept_ints)  # type: ignore[return-value]
        return None

    async def get_live_stream_urls(
        self,
        qn: QualityNumber = 10000,
        *,
        api_platform: ApiPlatform = 'web',
        stream_format: StreamFormat = 'flv',
        stream_codec: StreamCodec = 'avc',
        allow_quality_fallback: bool = False,
    ) -> list[str]:
        streams = await self.get_live_streams(qn, api_platform=api_platform)
        if not streams:
            raise NoStreamAvailable(stream_format, stream_codec, qn)
        formats = extract_formats(streams, stream_format)
        if not formats:
            raise NoStreamFormatAvailable(stream_format, stream_codec, qn)

        can_try_hevc = stream_format == 'fmp4' and stream_codec == 'avc'
        codecs = extract_codecs(formats, stream_codec)
        if not codecs:
            if can_try_hevc and (hevc := self._pick_hevc_codecs(formats, qn)):
                self._logger.info(
                    f'No AVC codec available for fmp4 qn={qn}; falling back to same-quality HEVC stream'
                )
                codecs = hevc
            else:
                raise NoStreamCodecAvailable(stream_format, stream_codec, qn)

        accept_qns = jsonpath(codecs, '$[*].accept_qn[*]')
        current_qns = jsonpath(codecs, '$[*].current_qn')
        if qn not in accept_qns or not all(q == qn for q in current_qns):
            hevc_fallback_used = False
            if can_try_hevc and (hevc := self._pick_hevc_codecs(formats, qn)):
                self._logger.info(
                    f'AVC stream does not offer qn={qn}; falling back to same-quality HEVC stream'
                )
                codecs = hevc
                hevc_fallback_used = True
            if not hevc_fallback_used and allow_quality_fallback:
                fallback_qn = self._select_fallback_quality(current_qns, accept_qns)
                if fallback_qn is not None:
                    if all(q == fallback_qn for q in current_qns):
                        qn = fallback_qn
                        hevc_fallback_used = True
                    else:
                        fb_streams = await self.get_live_streams(
                            fallback_qn, api_platform=api_platform
                        )
                        fb_formats = extract_formats(fb_streams, stream_format) if fb_streams else []
                        fb_codecs = extract_codecs(fb_formats, stream_codec) if fb_formats else []
                        if fb_codecs:
                            codecs = fb_codecs
                            qn = fallback_qn
                            hevc_fallback_used = True
            if not hevc_fallback_used:
                curr_list = list(current_qns) if current_qns else []
                accept_list = list(accept_qns) if accept_qns else []
                exc = NoStreamQualityAvailable(
                    stream_format,
                    stream_codec,
                    qn,
                    f'current_qn={curr_list}, accept_qn={accept_list}',
                )
                exc.current_qns = curr_list  # type: ignore[attr-defined]
                exc.accept_qns = accept_list  # type: ignore[attr-defined]
                raise exc

        if can_try_hevc:
            hevc_cand = self._pick_hevc_codecs(formats, qn, check_cooldown=False)
            live_start = int(getattr(getattr(self, '_room_info', None), 'live_start_time', 0) or 0)
            log_key = live_start if live_start > 0 else -1
            if log_key != self._last_hevc_logged_live_start:
                self._last_hevc_logged_live_start = log_key
                self._logger.info(
                    f'Room {self._room_id} H.265 stream availability: '
                    f'{"available" if hevc_cand else "unavailable"} (qn={qn})'
                )
            strategy = self._effective_hevc_strategy(stream_key=str(codecs[0].get('base_url', '')))
            if strategy == 'always' and hevc_cand:
                self._logger.info(
                    f'Room {self._room_id} preferring HEVC (_prohevc) stream (strategy=always)'
                )
                codecs = hevc_cand
            elif (
                strategy == 'on_bluray'
                and all('_bluray' in str(c.get('base_url', '')) for c in codecs)
                and hevc_cand
            ):
                self._logger.info(
                    f'Room {self._room_id} is on transcoded _bluray; '
                    'preferring HEVC (_prohevc) for better quality at low bitrate (strategy=on_bluray)'
                )
                codecs = hevc_cand

        url_infos = sorted(
            ({**i, 'base_url': c['base_url']} for c in codecs for i in c['url_info']),
            key=_sort_by_host,
        )
        return [i['host'] + i['base_url'] + i['extra'] for i in url_infos]

    async def get_live_stream_url(
        self,
        qn: QualityNumber = 10000,
        *,
        api_platform: ApiPlatform = 'web',
        stream_format: StreamFormat = 'flv',
        stream_codec: StreamCodec = 'avc',
        select_alternative: bool = False,
    ) -> str:
        urls = await self.get_live_stream_urls(
            qn, api_platform=api_platform, stream_format=stream_format, stream_codec=stream_codec
        )
        if not select_alternative:
            return urls[0]
        if len(urls) > 1:
            return urls[1]
        raise NoAlternativeStreamAvailable(stream_format, stream_codec, qn)

    def mark_hevc_404(self, cooldown_sec: float = 900.0, stream_key: str = '') -> None:
        now = time.monotonic()
        until = now + max(0.0, float(cooldown_sec))
        norm_key = _normalize_stream_key(stream_key)
        was_active = now < self._hevc_fallback_until and (
            not norm_key or norm_key == self._hevc_fallback_stream_key
        )
        if norm_key:
            self._hevc_fallback_stream_key = norm_key
        if until > self._hevc_fallback_until or not was_active:
            self._hevc_fallback_until = until
        if not was_active:
            self._logger.warning(
                f'HEVC (_prohevc) returned consecutive HTTP 404; '
                f'falling back to AVC for {cooldown_sec:.0f}s'
                + (f' (stream={norm_key})' if norm_key else '')
            )

    def reset_hevc_fallback(self) -> None:
        self._hevc_fallback_until = 0.0
        self._hevc_fallback_stream_key = ''

    def is_hevc_fallback_active(self, stream_key: str = '') -> bool:
        if time.monotonic() >= self._hevc_fallback_until:
            return False
        norm_key = _normalize_stream_key(stream_key)
        if norm_key and self._hevc_fallback_stream_key and norm_key != self._hevc_fallback_stream_key:
            old_key = self._hevc_fallback_stream_key
            self.reset_hevc_fallback()
            self._logger.debug(f'Cleared HEVC fallback cooldown on new stream: {old_key} -> {norm_key}')
            return False
        return True

    def _effective_hevc_strategy(self, stream_key: str = '') -> HevcStrategy:
        if self.is_hevc_fallback_active(stream_key=stream_key):
            return 'off'
        if self._hevc_strategy in ('on_bluray', 'always'):
            return self._hevc_strategy
        raw = os.environ.get('BLREC_HEVC_ROOMS', '').strip()
        if not raw or raw.lower() in ('0', 'false', 'off', 'none'):
            return 'off'
        tokens = {t.strip() for t in raw.split(',') if t.strip()}
        if '*' in tokens or str(self._room_id) in tokens:
            return 'on_bluray'
        return 'off'

    def _should_prefer_hevc_on_bluray(self, stream_key: str = '') -> bool:
        return self._effective_hevc_strategy(stream_key=stream_key) != 'off'

    def _check_room_play_info(self, data: ResponseData) -> None:
        if data.get('is_hidden'):
            raise LiveRoomHidden()
        if data.get('is_locked'):
            raise LiveRoomLocked()
        if data.get('encrypted') and not data.get('pwd_verified'):
            raise LiveRoomEncrypted()

    async def _get_live_status_via_api(self) -> int:
        return int((await self._get_room_info_via_api())['live_status'])

    async def _get_user_info_via_api(self, uid: int) -> UserInfo:
        try:
            return UserInfo.from_info_by_room(await self._webapi.get_info_by_room(self._room_id))
        except Exception:
            try:
                return UserInfo.from_info_by_room(await self._appapi.get_info_by_room(self._room_id))
            except Exception:
                return UserInfo.from_app_api_data(await self._appapi.get_user_info(uid))

    async def _get_room_info_via_api(self) -> ResponseData:
        try:
            return (await self._webapi.get_info_by_room(self._room_id))['room_info']
        except Exception:
            try:
                return (await self._appapi.get_info_by_room(self._room_id))['room_info']
            except Exception:
                return await self._webapi.get_info(self._room_id)

    async def _get_live_status_via_html_page(self) -> int:
        async with self._session.get(self._html_page_url) as response:
            data = await response.read()
        m = _LIVE_STATUS_PATTERN.search(data)
        assert m is not None, data
        return int(m.group(1))

    async def _get_html_res(self, key: str) -> ResponseData:
        info = await self._get_info_via_html_page()
        if info[key]['code'] != 0:
            raise ValueError(f'Invaild {key}: {info[key]}')
        return info[key]['data']

    async def _get_user_info_via_html_page(self) -> UserInfo:
        return UserInfo.from_info_by_room(await self._get_html_res('roomInfoRes'))

    async def _get_room_info_via_html_page(self) -> ResponseData:
        return (await self._get_html_res('roomInfoRes'))['room_info']

    async def _get_room_play_info_via_html_page(self) -> ResponseData:
        return await self._get_html_res('roomInitRes')

    async def _get_info_via_html_page(self) -> ResponseData:
        async with self._session.get(self._html_page_url) as response:
            data = await response.read()
        match = _INFO_PATTERN.search(data)
        if not match:
            raise ValueError('Can not extract info from html page')
        return json.loads(match.group(1).decode(encoding='utf8'))
