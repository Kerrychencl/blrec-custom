from __future__ import annotations

import asyncio
import html
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Final, List, Optional

import aiofiles
import attr
from lxml import etree

from .models import Danmu, GiftSendRecord, GuardBuyRecord, Metadata, SuperChatRecord, UserToast
from .typing import Element

__all__ = 'DanmakuReader', 'DanmakuWriter'


class DanmakuReader:
    def __init__(self, path: str) -> None:
        self._path = path

    async def __aenter__(self) -> DanmakuReader:
        await self.init()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        pass

    async def init(self) -> None:
        self._tree = await asyncio.get_running_loop().run_in_executor(None, etree.parse, self._path)

    async def read_metadata(self) -> Metadata:
        return await asyncio.get_running_loop().run_in_executor(None, self._read_metadata)

    async def read_danmus(self) -> AsyncIterator[Danmu]:
        elems: List[Element] = await asyncio.get_running_loop().run_in_executor(None, self._tree.xpath, '/i/d')
        for elem in elems:
            yield self._make_danmu(elem)

    def _read_metadata(self) -> Metadata:
        rec_infos = self._tree.xpath('/i/BililiveRecorderRecordInfo')
        if rec_infos:
            info = rec_infos[0]
            start_ts = int(datetime.fromisoformat(info.get('start_time')).timestamp())
            rec_nodes = self._tree.xpath('/i/BililiveRecorder')
            rec_ver = rec_nodes[0].get('version', '2.20.0') if rec_nodes else '2.20.0'
            return Metadata(
                user_name=info.get('name', ''),
                room_id=int(info.get('roomid', '0')),
                room_title=info.get('title', ''),
                area=info.get('areanamechild', ''),
                parent_area=info.get('areanameparent', ''),
                live_start_time=start_ts,
                record_start_time=start_ts,
                recorder=f'BililiveRecorder {rec_ver}',
            )
        get = lambda name: self._tree.xpath(f'/i/metadata/{name}')[0].text
        return Metadata(
            user_name=get('user_name'),
            room_id=int(get('room_id')),
            room_title=get('room_title'),
            area=get('area'),
            parent_area=get('parent_area'),
            live_start_time=int(datetime.fromisoformat(get('live_start_time')).timestamp()),
            record_start_time=int(datetime.fromisoformat(get('record_start_time')).timestamp()),
            recorder=get('recorder'),
        )

    def _make_danmu(self, elem: Element) -> Danmu:
        p = elem.get('p').split(',')
        uid_val = elem.get('uid') or p[6]
        return Danmu(
            stime=float(p[0]), mode=int(p[1]), size=int(p[2]), color=int(p[3]),
            date=int(p[4]), pool=int(p[5]), uid_hash=p[6], uid=uid_val,
            uname=elem.get('user'), dmid=int(p[7]), text=elem.text,
        )


class DanmakuWriter:
    _XML_STYLE: Final[str] = (
        '<BlrecXmlStyle>'
        '<z:stylesheet version="1.0" id="s" xml:id="s" xmlns:z="http://www.w3.org/1999/XSL/Transform">'
        '<z:output method="html"/>'
        '<z:template match="/">'
        '<html><meta name="viewport" content="width=device-width"/>'
        '<title>blrec 彈幕文件 - <z:value-of select="/i/metadata/user_name"/></title>'
        '<style>'
        'body{margin:0;font-family:system-ui,-apple-system,sans-serif}'
        'h1,h2,p,table{margin-left:8px}'
        'table{border-spacing:0;border-collapse:collapse}'
        'td,th{border:1px solid grey;padding:2px 6px}'
        'th{position:sticky;top:0;background:#4098de;color:#fff}'
        'tr:hover{background:#d9f4ff}'
        'div.tbl{overflow:auto;max-height:80vh;max-width:100vw;width:fit-content}'
        '</style>'
        '<h1>blrec 彈幕 XML 文件</h1>'
        '<p>本文件相容 B 站彈幕 XML 格式，自帶樣式可直接使用 Chrome / Edge / Firefox 開啟預覽。</p>'
        '<table>'
        '<tr><td>錄播工具</td><td><z:value-of select="/i/metadata/recorder"/></td></tr>'
        '<tr><td>房間號</td><td><z:value-of select="/i/metadata/room_id"/></td></tr>'
        '<tr><td>主播名</td><td><z:value-of select="/i/metadata/user_name"/></td></tr>'
        '<tr><td>直播標題</td><td><z:value-of select="/i/metadata/room_title"/></td></tr>'
        '<tr><td>分區</td><td><z:value-of select="/i/metadata/parent_area"/> / <z:value-of select="/i/metadata/area"/></td></tr>'
        '<tr><td>錄製開始時間</td><td><z:value-of select="/i/metadata/record_start_time"/></td></tr>'
        '<tr><td><a href="#d">彈幕</a></td><td>共 <z:value-of select="count(/i/d)"/> 條記錄</td></tr>'
        '<tr><td><a href="#guard">上船</a></td><td>共 <z:value-of select="count(/i/guard)"/> 條記錄</td></tr>'
        '<tr><td><a href="#sc">SC</a></td><td>共 <z:value-of select="count(/i/sc)"/> 條記錄</td></tr>'
        '<tr><td><a href="#gift">禮物</a></td><td>共 <z:value-of select="count(/i/gift)"/> 條記錄</td></tr>'
        '</table>'
        '<h2 id="d">彈幕</h2>'
        '<div id="dm" class="tbl"><table>'
        '<tr><th>用戶名</th><th>出現時間</th><th>用戶ID</th><th>彈幕</th><th>參數</th></tr>'
        '<z:for-each select="/i/d">'
        '<tr><td><z:value-of select="@user"/></td><td></td><td><z:value-of select="@uid"/></td>'
        '<td><z:value-of select="."/></td><td><z:value-of select="@p"/></td></tr>'
        '</z:for-each></table></div>'
        '<h2 id="guard">艦長購買</h2>'
        '<div id="gd" class="tbl"><table>'
        '<tr><th>用戶名</th><th>用戶ID</th><th>艦長等級</th><th>購買數量</th><th>價格</th><th>出現時間</th></tr>'
        '<z:for-each select="/i/guard">'
        '<tr><td><z:value-of select="@user"/></td>'
        '<td><a target="_blank" rel="nofollow noreferrer"><z:attribute name="href"><z:text>https://space.bilibili.com/</z:text><z:value-of select="@uid"/></z:attribute><z:value-of select="@uid"/></a></td>'
        '<td><z:value-of select="@level"/></td><td><z:value-of select="@count"/></td>'
        '<td><z:value-of select="@price"/></td><td><z:value-of select="@ts"/></td></tr>'
        '</z:for-each></table></div>'
        '<h2 id="sc">SuperChat 醒目留言</h2>'
        '<div id="sct" class="tbl"><table>'
        '<tr><th>用戶名</th><th>用戶ID</th><th>內容</th><th>顯示時長</th><th>價格</th><th>出現時間</th></tr>'
        '<z:for-each select="/i/sc">'
        '<tr><td><z:value-of select="@user"/></td>'
        '<td><a target="_blank" rel="nofollow noreferrer"><z:attribute name="href"><z:text>https://space.bilibili.com/</z:text><z:value-of select="@uid"/></z:attribute><z:value-of select="@uid"/></a></td>'
        '<td><z:value-of select="."/></td><td><z:value-of select="@time"/></td>'
        '<td><z:value-of select="@price"/></td><td><z:value-of select="@ts"/></td></tr>'
        '</z:for-each></table></div>'
        '<h2 id="gift">禮物</h2>'
        '<div id="gft" class="tbl"><table>'
        '<tr><th>用戶名</th><th>用戶ID</th><th>禮物名</th><th>禮物數量</th><th>價格</th><th>出現時間</th></tr>'
        '<z:for-each select="/i/gift">'
        '<tr><td><z:value-of select="@user"/></td>'
        '<td><a target="_blank" rel="nofollow noreferrer"><z:attribute name="href"><z:text>https://space.bilibili.com/</z:text><z:value-of select="@uid"/></z:attribute><z:value-of select="@uid"/></a></td>'
        '<td><z:value-of select="@giftname"/></td><td><z:value-of select="@giftcount"/></td>'
        '<td><z:attribute name="data-coin"><z:value-of select="@cointype"/></z:attribute><z:attribute name="data-rp"><z:value-of select="@red_pocket"/></z:attribute><z:value-of select="@price"/></td><td><z:value-of select="@ts"/></td></tr>'
        '</z:for-each></table></div>'
        '<script>'
        'const fmt=s=>{const v=parseFloat(s);if(isNaN(v))return s;const ms=Math.round(Math.max(0,v)*1000),h=Math.floor(ms/3600000),m=Math.floor(ms/60000)%60,sec=Math.floor(ms/1000)%60,rem=ms%1000;'
        'return `${String(h).padStart(2,"0")}:${String(m).padStart(2,"0")}:${String(sec).padStart(2,"0")}.${String(rem).padStart(3,"0")}`};'
        'const fy=v=>"¥"+String(Math.round(v*100)/100);'
        'Array.from(document.querySelectorAll("#dm tr")).slice(1).forEach(r=>{'
        'const t=r.querySelectorAll("td"),p=t[4].textContent.split(",");'
        't[1].textContent=fmt(p[0]);'
        'const uid=(t[2].textContent||p[6]||"").trim();'
        'if(uid){const el=document.createElement("a");el.target="_blank";el.rel="nofollow noreferrer";'
        'el.href="https://space.bilibili.com/"+encodeURIComponent(uid);el.textContent=uid;t[2].replaceChildren(el);}'
        '});'
        '["#gd","#sct","#gft"].forEach(id=>Array.from(document.querySelectorAll(id+" tr")).slice(1).forEach(r=>{'
        'const t=r.querySelectorAll("td");'
        'if(t[4]){'
        'const p=parseFloat(t[4].textContent);'
        'if(!isNaN(p)){'
        'if(id==="#gd"){const c=Math.max(1,parseInt(t[3]?t[3].textContent:"1",10)||1),u=p/1000,tot=u*c;t[4].textContent=p>0?(c>1?`${fy(tot)} (單價 ${fy(u)})`:fy(tot)):"-";}'
        'else if(id==="#sct"){const dur=parseFloat(t[3]?t[3].textContent:"0")||0;let scY=p;if(p>=10000){if(p%1000===0)scY=p/1000;}else if(dur>0){if(!(dur>30)){if(p>=1000){if(p%100===0)scY=p/1000;}}}t[4].textContent=fy(scY);}'
        'else{const rpKws=["人气红包","人氣紅包","电池红包","電池紅包","舰长红包","艦長紅包","大航海红包","大航海紅包","航海红包","航海紅包"],coin=(t[4].getAttribute("data-coin")||"").trim().toLowerCase(),rp=(t[4].getAttribute("data-rp")||"").trim().toLowerCase(),gn=(t[2]?t[2].textContent:"").trim(),un=(t[0]?t[0].textContent:"").trim(),isRp=rp==="1"||rp==="true"||rp==="yes"||gn==="红包"||gn==="紅包"||rpKws.some(k=>gn.includes(k))||(un==="哔哩哔哩直播"?(gn.includes("红包")||gn.includes("紅包")):false),isSil=coin.includes("silver")||coin.includes("sliver")||coin.includes("银")||coin.includes("銀");if(isRp){const c=Math.max(1,parseInt(t[3].textContent,10)||1);t[4].textContent=(isSil||!(p>0))?"紅包（不計入流水）":`紅包 ${fy((p/1000)*c)}（不計入流水）`;}else if(isSil||!(p>0)){t[4].textContent=isSil?"免費（銀瓜子）":"免費";}else{const c=Math.max(1,parseInt(t[3].textContent,10)||1),u=p/1000,tot=u*c;t[4].textContent=c>1?`${fy(tot)} (單價 ${fy(u)})`:fy(tot);}}'
        '}}'
        'const td=r.lastElementChild;if(td)td.textContent=fmt(td.textContent);'
        '}));'
        '</script>'
        '</html>'
        '</z:template></z:stylesheet></BlrecXmlStyle>'
    )
    _XML_HEAD: Final[str] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<?xml-stylesheet type="text/xsl" href="#s"?>\n'
        '<i>\n'
        '    <chatserver>chat.bilibili.com</chatserver>\n'
        '    <chatid>0</chatid>\n'
        '    <mission>0</mission>\n'
        '    <maxlimit>0</maxlimit>\n'
        '    <state>0</state>\n'
        '    <real_name>0</real_name>\n'
        '    <source>e-r</source>\n'
        f'    {_XML_STYLE}\n'
    )

    _FLUSH_INTERVAL_SEC: Final[float] = 5.0

    def __init__(self, path: str):
        self._path = path
        self._last_flush_at: float = 0.0

    async def __aenter__(self) -> DanmakuWriter:
        await self.init()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.complete()

    async def init(self) -> None:
        self._file = await aiofiles.open(self._path, 'wt', encoding='utf8')
        await self._file.write(self._XML_HEAD)

    async def complete(self) -> None:
        await self._file.write('</i>')
        await self._file.close()

    async def _maybe_flush(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if force or (now - self._last_flush_at >= self._FLUSH_INTERVAL_SEC):
            await self._file.flush()
            self._last_flush_at = now

    async def write_metadata(self, metadata: Metadata) -> None:
        await self._file.write(self._serialize_metadata(metadata))
        await self._maybe_flush(force=True)

    async def write_danmu(self, danmu: Danmu) -> None:
        await self._file.write(self._serialize_danmu(danmu))
        await self._maybe_flush()

    async def write_user_toast(self, toast: UserToast) -> None:
        await self._file.write(self._serialize_record('toast', toast, text_field='msg'))
        await self._maybe_flush()

    async def write_gift_send_record(self, record: GiftSendRecord) -> None:
        await self._file.write(self._serialize_record('gift', record))
        await self._maybe_flush()

    async def write_guard_buy_record(self, record: GuardBuyRecord) -> None:
        await self._file.write(self._serialize_record('guard', record))
        await self._maybe_flush()

    async def write_super_chat_record(self, record: SuperChatRecord) -> None:
        await self._file.write(self._serialize_record('sc', record, text_field='message'))
        await self._maybe_flush()

    def _serialize_metadata(self, metadata: Metadata) -> str:
        tz = timezone(timedelta(hours=8))
        live_ts = datetime.fromtimestamp(metadata.live_start_time, tz).isoformat()
        rec_ts = datetime.fromtimestamp(metadata.record_start_time, tz).isoformat()
        esc = lambda s: html.escape(remove_control_characters(str(s)))
        return (
            '    <metadata>\n'
            f'        <user_name>{esc(metadata.user_name)}</user_name>\n'
            f'        <room_id>{metadata.room_id}</room_id>\n'
            f'        <room_title>{esc(metadata.room_title)}</room_title>\n'
            f'        <area>{esc(metadata.area)}</area>\n'
            f'        <parent_area>{esc(metadata.parent_area)}</parent_area>\n'
            f'        <live_start_time>{live_ts}</live_start_time>\n'
            f'        <record_start_time>{rec_ts}</record_start_time>\n'
            f'        <recorder>{esc(metadata.recorder)}</recorder>\n'
            '    </metadata>\n'
        )

    def _serialize_danmu(self, dm: Danmu) -> str:
        attrib = {
            'p': f'{dm.stime:.3f},{dm.mode},{dm.size},{dm.color},{dm.date},{dm.pool},{dm.uid_hash},{dm.dmid}',
            'uid': str(dm.uid),
            'user': dm.uname,
        }
        try:
            elem = etree.Element('d', attrib=attrib)
        except ValueError:
            attrib['user'] = remove_control_characters(dm.uname)
            elem = etree.Element('d', attrib=attrib)
        try:
            elem.text = dm.text
        except ValueError:
            elem.text = remove_control_characters(dm.text)
        return '    ' + etree.tostring(elem, encoding='utf8').decode() + '\n'

    def _serialize_record(self, tag: str, record: Any, *, text_field: Optional[str] = None) -> str:
        def _filter(a: attr.Attribute[Any], v: Any) -> bool:
            if text_field and a.name == text_field:
                return False
            if isinstance(record, GiftSendRecord) and a.name == 'red_pocket' and not v:
                return False
            return True

        attrib = attr.asdict(
            record,
            filter=_filter,
            value_serializer=record_value_serializer,
        )
        elem = etree.Element(tag, attrib=attrib)
        if text_field:
            elem.text = remove_control_characters(getattr(record, text_field))
        return '    ' + etree.tostring(elem, encoding='utf8').decode() + '\n'


def record_value_serializer(instance: Any, attribute: attr.Attribute[Any], value: Any) -> Any:
    if attribute.name == 'ts':
        return f'{value:.3f}'
    if isinstance(instance, SuperChatRecord) and attribute.name == 'price':
        if isinstance(value, (int, float)):
            yuan = value / 1000
            return str(int(yuan)) if yuan == int(yuan) else f'{yuan:g}'
    if attribute.name == 'cointype':
        return '金瓜子' if value == 'gold' else '银瓜子'
    if isinstance(instance, GiftSendRecord) and attribute.name == 'red_pocket':
        return '1' if value else '0'
    return remove_control_characters(value if isinstance(value, str) else str(value))


_XML_INVALID_CHARS: Final = re.compile(
    r'[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]'
)


def remove_control_characters(s: str) -> str:
    return _XML_INVALID_CHARS.sub('', s)
