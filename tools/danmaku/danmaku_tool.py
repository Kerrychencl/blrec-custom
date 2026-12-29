#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
danmaku-tool — Bilibili 直播彈幕 XML 裁切 / 調整 / 樣式美化工具

支援 BililiveRecorder (mikufans錄播姬) 及 blrec 等錄製工具產生的 XML 格式。

功能：
  trim   — 裁切：刪除指定時間之前的彈幕，並將後續時間戳往前平移
  shift  — 平移：將所有彈幕的時間戳加上或減去指定秒數
  range  — 擷取：只保留指定時間範圍內的彈幕（時間戳歸零到範圍起點）
  style  — 注入UI樣式：將無樣式的 XML (如 blrec) 轉為錄播姬帶網頁 UI 的樣式（支援單檔/批量/資料夾遞迴）
  info   — 資訊：顯示 XML 檔案的統計資訊

用法：
  python danmaku_tool.py trim  INPUT -c 1:33:36.687 [-o OUTPUT]
  python danmaku_tool.py shift INPUT -s +60         [-o OUTPUT]
  python danmaku_tool.py shift INPUT -s -30.5       [-o OUTPUT]
  python danmaku_tool.py range INPUT --start 0:10:00 --end 1:00:00 [-o OUTPUT]
  python danmaku_tool.py style INPUT... [--inplace] [-r] [-o OUTPUT]
  python danmaku_tool.py info  INPUT
"""

import argparse
import glob
import os
import re
import sys
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# ── Fix Windows console encoding ────────────────────────────────────────
def _fix_console_encoding():
    """Ensure stdout/stderr can output UTF-8 on Windows."""
    for stream_name in ('stdout', 'stderr'):
        stream = getattr(sys, stream_name)
        if hasattr(stream, 'encoding') and stream.encoding and stream.encoding.lower() not in ('utf-8', 'utf8'):
            try:
                setattr(sys, stream_name,
                        open(stream.fileno(), mode='w', encoding='utf-8',
                             buffering=1, closefd=False))
            except Exception:
                pass

_fix_console_encoding()


# ── Built-in XSLT UI Style Template ─────────────────────────────────────
# This stylesheet allows browsers (Chrome/Edge/Firefox) to render the XML as an interactive HTML table.
XSLT_STYLE_TEMPLATE = """<BililiveRecorderXmlStyle><z:stylesheet version="1.0" id="s" xml:id="s" xmlns:z="http://www.w3.org/1999/XSL/Transform"><z:output method="html"/><z:template match="/"><html><meta name="viewport" content="width=device-width"/><title>mikufans录播姬弹幕文件 - <z:value-of select="/i/BililiveRecorderRecordInfo/@name"/></title><style>body{margin:0}h1,h2,p,table{margin-left:5px}table{border-spacing:0}td,th{border:1px solid grey;padding:1px}th{position:sticky;top:0;background:#4098de}tr:hover{background:#d9f4ff}div{overflow:auto;max-height:80vh;max-width:100vw;width:fit-content}</style><h1><a href="https://rec.danmuji.org">mikufans录播姬</a>弹幕XML文件</h1><p>本文件不支持在 IE 浏览器里预览，请使用 Chrome Firefox Edge 等浏览器。</p><p>文件用法参考文档 <a href="https://rec.danmuji.org/user/danmaku/">https://rec.danmuji.org/user/danmaku/</a></p><table><tr><td>录播姬版本</td><td><z:value-of select="/i/BililiveRecorder/@version"/></td></tr><tr><td>房间号</td><td><z:value-of select="/i/BililiveRecorderRecordInfo/@roomid"/></td></tr><tr><td>主播名</td><td><z:value-of select="/i/BililiveRecorderRecordInfo/@name"/></td></tr><tr><td>录制开始时间</td><td><z:value-of select="/i/BililiveRecorderRecordInfo/@start_time"/></td></tr><tr><td><a href="#d">弹幕</a></td><td>共<z:value-of select="count(/i/d)"/>条记录</td></tr><tr><td><a href="#guard">上船</a></td><td>共<z:value-of select="count(/i/guard)"/>条记录</td></tr><tr><td><a href="#sc">SC</a></td><td>共<z:value-of select="count(/i/sc)"/>条记录</td></tr><tr><td><a href="#gift">礼物</a></td><td>共<z:value-of select="count(/i/gift)"/>条记录</td></tr></table><h2 id="d">弹幕</h2><div id="dm"><table><tr><th>用户名</th><th>出现时间</th><th>用户ID</th><th>弹幕</th><th>参数</th></tr><z:for-each select="/i/d"><tr><td><z:value-of select="@user"/></td><td></td><td></td><td><z:value-of select="."/></td><td><z:value-of select="@p"/></td></tr></z:for-each></table></div><script>Array.from(document.querySelectorAll('#dm tr')).slice(1).map(t=>t.querySelectorAll('td')).forEach(t=>{let p=t[4].textContent.split(','),a=p[0];t[1].textContent=`${(Math.floor(a/60/60)+'').padStart(2,0)}:${(Math.floor(a/60%60)+'').padStart(2,0)}:${(a%60).toFixed(3).padStart(6,0)}`;t[2].innerHTML=`&lt;a target=_blank rel="nofollow noreferrer" href="https://space.bilibili.com/${p[6]}"&gt;${p[6]}&lt;/a&gt;`})</script><h2 id="guard">舰长购买</h2><div><table><tr><th>用户名</th><th>用户ID</th><th>舰长等级</th><th>购买数量</th><th>出现时间</th></tr><z:for-each select="/i/guard"><tr><td><z:value-of select="@user"/></td><td><a rel="nofollow noreferrer"><z:attribute name="href"><z:text>https://space.bilibili.com/</z:text><z:value-of select="@uid" /></z:attribute><z:value-of select="@uid"/></a></td><td><z:value-of select="@level"/></td><td><z:value-of select="@count"/></td><td><z:value-of select="@ts"/></td></tr></z:for-each></table></div><h2 id="sc">SuperChat 醒目留言</h2><div><table><tr><th>用户名</th><th>用户ID</th><th>内容</th><th>显示时长</th><th>价格</th><th>出现时间</th></tr><z:for-each select="/i/sc"><tr><td><z:value-of select="@user"/></td><td><a rel="nofollow noreferrer"><z:attribute name="href"><z:text>https://space.bilibili.com/</z:text><z:value-of select="@uid" /></z:attribute><z:value-of select="@uid"/></a></td><td><z:value-of select="."/></td><td><z:value-of select="@time"/></td><td><z:value-of select="@price"/></td><td><z:value-of select="@ts"/></td></tr></z:for-each></table></div><h2 id="gift">礼物</h2><div><table><tr><th>用户名</th><th>用户ID</th><th>礼物名</th><th>礼物数量</th><th>出现时间</th></tr><z:for-each select="/i/gift"><tr><td><z:value-of select="@user"/></td><td><a rel="nofollow noreferrer"><z:attribute name="href"><z:text>https://space.bilibili.com/</z:text><z:value-of select="@uid" /></z:attribute><z:value-of select="@uid"/></a></td><td><z:value-of select="@giftname"/></td><td><z:value-of select="@giftcount"/></td><td><z:value-of select="@ts"/></td></tr></z:for-each></table></div></html></z:template></z:stylesheet></BililiveRecorderXmlStyle>"""


# ── Time parsing / formatting ───────────────────────────────────────────
def parse_time(time_str: str) -> float:
    """
    Parse a time string into seconds.
    
    Supported formats:
      - "5616.687"        → 5616.687
      - "1:33:36.687"     → 5616.687
      - "1:33:36"         → 5616.0
      - "33:36.687"       → 2016.687
      - "+60" / "-30.5"   → 60.0 / -30.5
    """
    time_str = time_str.strip()
    
    # Handle sign prefix for shift operations
    sign = 1
    if time_str.startswith('+'):
        time_str = time_str[1:]
    elif time_str.startswith('-'):
        sign = -1
        time_str = time_str[1:]
    
    # Convert dot-separated timestamps like 00.55.16.695 or 02.09.43.521 (LosslessCut format)
    if ':' not in time_str and time_str.count('.') >= 2:
        parts = time_str.split('.')
        if len(parts) == 4:
            # HH.MM.SS.mmm -> HH:MM:SS.mmm
            time_str = f"{parts[0]}:{parts[1]}:{parts[2]}.{parts[3]}"
        elif len(parts) == 3:
            # Could be HH.MM.SS or MM.SS.mmm
            # If last part is 3 digits, treat as MM:SS.mmm, otherwise HH:MM:SS
            if len(parts[2]) == 3:
                time_str = f"{parts[0]}:{parts[1]}.{parts[2]}"
            else:
                time_str = f"{parts[0]}:{parts[1]}:{parts[2]}"

    if ':' in time_str:
        parts = time_str.split(':')
        if len(parts) == 3:
            h, m, s = parts
            seconds = int(h) * 3600 + int(m) * 60 + float(s)
        elif len(parts) == 2:
            m, s = parts
            seconds = int(m) * 60 + float(s)
        else:
            raise ValueError(f"無法解析時間格式: {time_str}")
    else:
        seconds = float(time_str)
    
    return sign * seconds


def format_time(seconds: float) -> str:
    """Format seconds into H:MM:SS.mmm string."""
    if seconds < 0:
        return f"-{format_time(-seconds)}"
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:06.3f}"


# ── XML Processing Core ────────────────────────────────────────────────
@dataclass
class DanmakuStats:
    """Statistics for a danmaku XML file."""
    total_lines: int = 0
    d_count: int = 0
    guard_count: int = 0
    sc_count: int = 0
    gift_count: int = 0
    d_first_ts: Optional[float] = None
    d_last_ts: Optional[float] = None
    file_size: int = 0
    has_ui_style: bool = False


@dataclass
class ProcessResult:
    """Result of a processing operation."""
    d_kept: int = 0
    d_dropped: int = 0
    guard_kept: int = 0
    guard_dropped: int = 0
    sc_kept: int = 0
    sc_dropped: int = 0
    gift_kept: int = 0
    gift_dropped: int = 0
    output_lines: int = 0
    output_size: int = 0


def split_header_body(content: str) -> Tuple[str, str]:
    """
    Split XML content into header (up to and including </BililiveRecorderXmlStyle> or <metadata>...</metadata>)
    and body (everything after).
    
    This is CRITICAL: the XSLT stylesheet in the header contains <d> patterns
    in its JavaScript code that would be corrupted by regex processing.
    """
    marker = "</BililiveRecorderXmlStyle>"
    pos = content.find(marker)
    if pos != -1:
        end_pos = content.index("\n", pos) + 1
        return content[:end_pos], content[end_pos:]
    
    # Check for blrec metadata end marker
    meta_end = "</metadata>"
    mpos = content.find(meta_end)
    if mpos != -1:
        end_pos = content.find("\n", mpos)
        end_pos = (end_pos + 1) if end_pos != -1 else (mpos + len(meta_end))
        return content[:end_pos], content[end_pos:]

    # Fallback: try to find the first <d> element
    first_d = re.search(r'^\s*<d\s', content, re.MULTILINE)
    if first_d:
        return content[:first_d.start()], content[first_d.start():]
    
    # No header found — treat everything as body
    return "", content


# Regex for matching danmaku elements in the body
# Handles multi-line <d> entries (content may contain newlines)
RE_ENTRY = re.compile(
    r'(?:'
    r'(?P<d_full>\s*<d\s+p="(?P<d_ts>[0-9]+(?:\.[0-9]+)?)(?P<d_rest>,.*?)</d>[ \t]*\n)'
    r'|'
    r'(?P<tse_full>\s*<(?P<tse_tag>guard|sc|gift)\s+ts="(?P<tse_ts>[0-9]+(?:\.[0-9]+)?)"(?P<tse_rest>.*?)(?:</(?:guard|sc|gift)>|/>)[ \t]*\n)'
    r')',
    re.DOTALL
)


def process_body(body: str, 
                 filter_fn, 
                 transform_fn) -> Tuple[str, ProcessResult]:
    """
    Process the body of the XML, applying filter and transform functions
    to each danmaku entry.
    """
    result = ProcessResult()
    parts = []
    last_end = 0
    
    for m in RE_ENTRY.finditer(body):
        # Preserve content between matches
        parts.append(body[last_end:m.start()])
        
        if m.group('d_full') is not None:
            ts = float(m.group('d_ts'))
            if filter_fn('d', ts):
                new_ts = transform_fn('d', ts)
                full = m.group('d_full')
                old_ts_str = m.group('d_ts')
                new_ts_str = f"{new_ts:.3f}"
                new_full = full.replace(f'p="{old_ts_str},', f'p="{new_ts_str},', 1)
                parts.append(new_full)
                result.d_kept += 1
            else:
                result.d_dropped += 1
        else:
            tag = m.group('tse_tag')
            ts = float(m.group('tse_ts'))
            stat_key = tag  # 'guard', 'sc', or 'gift'
            if filter_fn(tag, ts):
                new_ts = transform_fn(tag, ts)
                full = m.group('tse_full')
                old_ts_str = m.group('tse_ts')
                new_ts_str = f"{new_ts:.3f}"
                new_full = full.replace(f'ts="{old_ts_str}"', f'ts="{new_ts_str}"', 1)
                parts.append(new_full)
                setattr(result, f'{stat_key}_kept', getattr(result, f'{stat_key}_kept') + 1)
            else:
                setattr(result, f'{stat_key}_dropped', getattr(result, f'{stat_key}_dropped') + 1)
        
        last_end = m.end()
    
    # Append remaining content (</i> closing tag, etc.)
    parts.append(body[last_end:])
    
    return "".join(parts), result


def read_xml(filepath: str) -> str:
    """Read an XML file, handling BOM."""
    with open(filepath, "r", encoding="utf-8-sig") as f:
        return f.read()


def write_xml(filepath: str, content: str):
    """Write XML content as UTF-8 without BOM."""
    with open(filepath, "w", encoding="utf-8", newline="") as f:
        f.write(content)


def get_stats(content: str) -> DanmakuStats:
    """Get statistics about a danmaku XML file."""
    _, body = split_header_body(content)
    stats = DanmakuStats()
    stats.total_lines = len(content.splitlines())
    stats.has_ui_style = ('<BililiveRecorderXmlStyle>' in content or 'xml-stylesheet' in content)
    
    for m in RE_ENTRY.finditer(body):
        if m.group('d_full') is not None:
            ts = float(m.group('d_ts'))
            stats.d_count += 1
            if stats.d_first_ts is None or ts < stats.d_first_ts:
                stats.d_first_ts = ts
            if stats.d_last_ts is None or ts > stats.d_last_ts:
                stats.d_last_ts = ts
        else:
            tag = m.group('tse_tag')
            if tag == 'guard':
                stats.guard_count += 1
            elif tag == 'sc':
                stats.sc_count += 1
            elif tag == 'gift':
                stats.gift_count += 1
    
    return stats


def make_output_path(input_path: str, suffix: str = "-改") -> str:
    """Generate output path by adding suffix before extension."""
    base, ext = os.path.splitext(input_path)
    return base + suffix + ext


# ── Commands ────────────────────────────────────────────────────────────
def cmd_info(args):
    """Show information about a danmaku XML file."""
    filepath = args.input
    print(f"檔案: {filepath}")
    
    file_size = os.path.getsize(filepath)
    print(f"大小: {file_size:,} bytes")
    
    content = read_xml(filepath)
    stats = get_stats(content)
    
    print(f"行數: {stats.total_lines:,}")
    print(f"UI樣式表: {'已自帶 (瀏覽器可直接開啟)' if stats.has_ui_style else '無樣式 (純文字XML)'}")
    print(f"")
    print(f"  彈幕 <d>:      {stats.d_count:,} 條")
    print(f"  上艦 <guard>:  {stats.guard_count:,} 條")
    print(f"  SC   <sc>:     {stats.sc_count:,} 條")
    print(f"  禮物 <gift>:   {stats.gift_count:,} 條")
    print(f"")
    if stats.d_first_ts is not None:
        print(f"  彈幕時間範圍: {format_time(stats.d_first_ts)} ~ {format_time(stats.d_last_ts)}")
        duration = stats.d_last_ts - stats.d_first_ts
        print(f"  總時長 (約):  {format_time(duration)}")


def cmd_trim(args):
    """Trim: remove entries before cutoff and shift remaining timestamps."""
    filepath = args.input
    cutoff = parse_time(args.cutoff)
    output = args.output or make_output_path(filepath)
    
    print(f"來源: {filepath}")
    print(f"裁切點: {format_time(cutoff)} ({cutoff:.3f}s)")
    print(f"輸出: {output}")
    print()
    
    content = read_xml(filepath)
    header, body = split_header_body(content)
    
    def filter_fn(tag, ts):
        return ts >= cutoff
    
    def transform_fn(tag, ts):
        return ts - cutoff
    
    new_body, result = process_body(body, filter_fn, transform_fn)
    output_content = header + new_body
    
    write_xml(output, output_content)
    
    result.output_size = os.path.getsize(output)
    result.output_lines = len(output_content.splitlines())
    
    _print_result("裁切", result, output)


def cmd_shift(args):
    """Shift: add/subtract time from all timestamps."""
    filepath = args.input
    offset = parse_time(args.offset)
    output = args.output or make_output_path(filepath)
    
    direction = "後移" if offset > 0 else "前移"
    print(f"來源: {filepath}")
    print(f"偏移: {direction} {format_time(abs(offset))} ({offset:+.3f}s)")
    print(f"輸出: {output}")
    print()
    
    content = read_xml(filepath)
    header, body = split_header_body(content)
    
    def filter_fn(tag, ts):
        return (ts + offset) >= 0
    
    def transform_fn(tag, ts):
        return max(0, ts + offset)
    
    new_body, result = process_body(body, filter_fn, transform_fn)
    output_content = header + new_body
    
    write_xml(output, output_content)
    
    result.output_size = os.path.getsize(output)
    result.output_lines = len(output_content.splitlines())
    
    _print_result("平移", result, output)


def cmd_range(args):
    """Range: keep only entries within a time range, re-zero to start."""
    filepath = args.input
    start = parse_time(args.start)
    end = parse_time(args.end)
    output = args.output or make_output_path(filepath)
    
    if end <= start:
        print(f"錯誤: 結束時間 ({format_time(end)}) 必須大於起始時間 ({format_time(start)})")
        sys.exit(1)
    
    print(f"來源: {filepath}")
    print(f"擷取範圍: {format_time(start)} ~ {format_time(end)}")
    print(f"輸出: {output}")
    print()
    
    content = read_xml(filepath)
    header, body = split_header_body(content)
    
    def filter_fn(tag, ts):
        return start <= ts <= end
    
    def transform_fn(tag, ts):
        return ts - start
    
    new_body, result = process_body(body, filter_fn, transform_fn)
    output_content = header + new_body
    
    write_xml(output, output_content)
    
    result.output_size = os.path.getsize(output)
    result.output_lines = len(output_content.splitlines())
    
    _print_result("擷取", result, output)


def apply_style_to_file(filepath: str, output_path: str) -> bool:
    """
    Inject BililiveRecorder XSLT stylesheet into a single XML file.
    Returns True if injected, False if skipped (already styled).
    """
    content = read_xml(filepath)
    
    if '<BililiveRecorderXmlStyle>' in content or 'xml-stylesheet' in content:
        return False
    
    # Extract metadata if available (e.g. from blrec)
    roomid = "0"
    name = "Live"
    title = "Live"
    parent_area = "虚拟主播"
    area = "日常"
    start_time = "2026-01-01T00:00:00+08:00"
    
    meta_match = re.search(r'<metadata>(.*?)</metadata>', content, re.DOTALL)
    if meta_match:
        meta_str = meta_match.group(1)
        def get_tag(tag, default=""):
            m = re.search(rf'<{tag}>(.*?)</{tag}>', meta_str)
            return m.group(1).strip() if m else default
        roomid = get_tag('room_id', roomid)
        name = get_tag('user_name', name)
        title = get_tag('room_title', title)
        parent_area = get_tag('parent_area', parent_area)
        area = get_tag('area', area)
        start_time = get_tag('record_start_time', get_tag('live_start_time', start_time))
    
    header_inject = f"""  <BililiveRecorder version="2.20.0" />
  <BililiveRecorderRecordInfo roomid="{roomid}" shortid="0" name="{name}" title="{title}" areanameparent="{parent_area}" areanamechild="{area}" start_time="{start_time}" />
  {XSLT_STYLE_TEMPLATE}
"""
    
    lines = content.splitlines(keepends=True)
    out_lines = []
    injected_pi = False
    injected_style = False
    
    for line in lines:
        out_lines.append(line)
        if not injected_pi and line.startswith('<?xml'):
            out_lines.append('<?xml-stylesheet type="text/xsl" href="#s"?>\n')
            injected_pi = True
        elif not injected_style and line.strip().startswith('<i>'):
            out_lines.append(header_inject)
            injected_style = True
    
    output_content = "".join(out_lines)
    write_xml(output_path, output_content)
    return True


def collect_xml_files(inputs: List[str], recursive: bool = False) -> List[str]:
    """Collect all valid XML file paths from inputs (files, glob patterns, or directories)."""
    collected = []
    for item in inputs:
        # Check if item is an existing directory
        if os.path.isdir(item):
            pattern = os.path.join(item, "**", "*.xml") if recursive else os.path.join(item, "*.xml")
            collected.extend(glob.glob(pattern, recursive=recursive))
        elif any(ch in item for ch in ('*', '?')):
            collected.extend(glob.glob(item, recursive=recursive))
        elif os.path.isfile(item):
            collected.append(item)
    # Deduplicate while preserving order
    seen = set()
    unique = []
    for p in collected:
        norm = os.path.normpath(p)
        if norm.lower() not in seen:
            seen.add(norm.lower())
            unique.append(norm)
    return unique


def cmd_style(args):
    """Style: inject BililiveRecorder XSLT stylesheet so browsers display an interactive UI."""
    raw_inputs = args.inputs
    files = collect_xml_files(raw_inputs, recursive=args.recursive)
    
    if not files:
        print("錯誤: 未找到任何有效的 XML 檔案！")
        sys.exit(1)
    
    # Single file mode with explicit -o
    if len(files) == 1 and args.output:
        src = files[0]
        dst = args.output
        print(f"處理檔案: {src}")
        ok = apply_style_to_file(src, dst)
        if ok:
            print(f"✅ 樣式注入完成 -> {dst}")
        else:
            print(f"⏩ 該檔案已自帶樣式，跳過。")
        return

    # Batch / multi-file mode
    print(f"{'='*60}")
    print(f"  批量注入 UI 樣式模式 (共發現 {len(files)} 個 XML 檔案)")
    if args.inplace:
        print(f"  覆蓋模式: --inplace (直接修改原檔案)")
    else:
        print(f"  輸出模式: 預設自動生成 *-ui.xml 檔案")
    print(f"{'='*60}\n")
    
    success_count = 0
    skipped_count = 0
    
    for i, src in enumerate(files, 1):
        if args.inplace:
            dst = src
        else:
            dst = make_output_path(src, suffix="-ui")
        
        ok = apply_style_to_file(src, dst)
        if ok:
            print(f"[{i}/{len(files)}] ✅ 已注入: {os.path.basename(src)}")
            success_count += 1
        else:
            print(f"[{i}/{len(files)}] ⏩ 已有樣式(跳過): {os.path.basename(src)}")
            skipped_count += 1
            
    print(f"\n{'='*60}")
    print(f"  處理完畢！成功注入: {success_count} 個，跳過已存在: {skipped_count} 個")
    print(f"{'='*60}")
    print(f"\n💡 注入樣式後的 XML 可以直接拖入 Chrome / Edge / Firefox 瀏覽器觀看互動表格！")


def _print_result(operation: str, result: ProcessResult, output_path: str):
    """Print processing results."""
    print(f"{'='*50}")
    print(f"  {operation}完成！")
    print(f"  彈幕 <d>:      保留 {result.d_kept:,}, 移除 {result.d_dropped:,}")
    print(f"  上艦 <guard>:  保留 {result.guard_kept:,}, 移除 {result.guard_dropped:,}")
    print(f"  SC   <sc>:     保留 {result.sc_kept:,}, 移除 {result.sc_dropped:,}")
    print(f"  禮物 <gift>:   保留 {result.gift_kept:,}, 移除 {result.gift_dropped:,}")
    total_kept = result.d_kept + result.guard_kept + result.sc_kept + result.gift_kept
    total_dropped = result.d_dropped + result.guard_dropped + result.sc_dropped + result.gift_dropped
    print(f"  合計:          保留 {total_kept:,}, 移除 {total_dropped:,}")
    print(f"")
    print(f"  輸出檔案: {output_path}")
    print(f"  檔案大小: {result.output_size:,} bytes")
    print(f"  總行數:   {result.output_lines:,}")
    print(f"{'='*50}")
    
    # Quick verification
    print(f"\n--- 驗證 ---")
    content = read_xml(output_path)
    print(f"  首行: {content.splitlines()[0].strip()[:60]}")
    last_line = content.rstrip().splitlines()[-1].strip()
    print(f"  末行: {last_line}")
    print(f"  XML 完整: {'✅' if content.rstrip().endswith('</i>') else '❌'}")
    
    # Show first 3 <d> entries
    _, body = split_header_body(content)
    print(f"\n  前 3 條彈幕:")
    count = 0
    for m in RE_ENTRY.finditer(body):
        if m.group('d_full') is not None:
            ts = float(m.group('d_ts'))
            text_match = re.search(r'>([^<]*)</d>', m.group('d_full'))
            text = text_match.group(1) if text_match else ''
            user_match = re.search(r'user="([^"]*)"', m.group('d_full'))
            user = user_match.group(1) if user_match else ''
            print(f"    [{format_time(ts)}] {user}: {text[:40]}")
            count += 1
            if count >= 3:
                break


# ── CLI ─────────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="danmaku-tool",
        description="Bilibili 直播彈幕 XML 裁切 / 調整 / 樣式美化工具",
        epilog="支援 BililiveRecorder (mikufans錄播姬) 及 blrec 等格式。\n"
               "時間格式: 秒數 (如 5616.687) 或 時:分:秒 (如 1:33:36.687)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", help="可用指令")
    
    # ── info ──
    p_info = subparsers.add_parser("info", help="顯示 XML 檔案的統計資訊與樣式狀態")
    p_info.add_argument("input", help="輸入 XML 檔案路徑")
    
    # ── trim ──
    p_trim = subparsers.add_parser(
        "trim",
        help="裁切: 刪除指定時間之前的彈幕並平移後續時間戳",
        description="刪除時間戳 < cutoff 的所有彈幕，並將剩餘彈幕的時間戳減去 cutoff。\n"
                    "適用於影片前段被裁切後，需要同步處理彈幕的場景。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_trim.add_argument("input", help="輸入 XML 檔案路徑")
    p_trim.add_argument("-c", "--cutoff", required=True,
                        help="裁切時間點 (如 1:33:36.687 或 5616.687)")
    p_trim.add_argument("-o", "--output", help="輸出檔案路徑 (預設: 原檔名加 -改 後綴)")
    
    # ── shift ──
    p_shift = subparsers.add_parser(
        "shift",
        help="平移: 將所有時間戳加上或減去指定秒數",
        description="將所有彈幕的時間戳平移指定秒數。\n"
                    "正值表示後移（延遲），負值表示前移（提前）。\n"
                    "平移後時間戳 < 0 的彈幕會被自動移除。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_shift.add_argument("input", help="輸入 XML 檔案路徑")
    p_shift.add_argument("-s", "--offset", required=True,
                         help="偏移秒數 (如 +60, -30.5, 1:00)")
    p_shift.add_argument("-o", "--output", help="輸出檔案路徑 (預設: 原檔名加 -改 後綴)")
    
    # ── range ──
    p_range = subparsers.add_parser(
        "range",
        help="擷取: 只保留指定時間範圍內的彈幕",
        description="只保留在 [start, end] 範圍內的彈幕，\n"
                    "並將時間戳歸零到起始時間（減去 start）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_range.add_argument("input", help="輸入 XML 檔案路徑")
    p_range.add_argument("--start", required=True, help="起始時間 (如 0:10:00)")
    p_range.add_argument("--end", required=True, help="結束時間 (如 1:00:00)")
    p_range.add_argument("-o", "--output", help="輸出檔案路徑 (預設: 原檔名加 -改 後綴)")
    
    # ── style ──
    p_style = subparsers.add_parser(
        "style",
        help="注入UI樣式: 將無樣式 XML (如 blrec) 轉為錄播姬帶網頁 UI 的樣式",
        description="在 XML 檔案中注入 XSLT 樣式表與直播資訊。\n"
                    "注入後，直接用 Chrome / Edge / Firefox 打開該 XML，即可呈現排版表格與直觀 UI。\n"
                    "支援傳入多個檔案、萬用字元（如 *.xml）或資料夾路徑。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_style.add_argument("inputs", nargs="+", help="輸入 XML 檔案、萬用字元或資料夾路徑")
    p_style.add_argument("-o", "--output", help="輸出檔案路徑 (僅在單一檔案時有效；多檔案時自動略過)")
    p_style.add_argument("-i", "--inplace", action="store_true",
                         help="覆蓋模式: 直接修改原檔案，不額外生成 -ui.xml 檔")
    p_style.add_argument("-r", "--recursive", action="store_true",
                         help="遞迴模式: 自動尋找資料夾及子資料夾內所有 .xml 檔案")
    
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    
    if args.command is None:
        parser.print_help()
        sys.exit(0)
    
    # Validate input file exists for single-input commands
    if args.command in ("info", "trim", "shift", "range"):
        if not os.path.isfile(args.input):
            print(f"錯誤: 找不到檔案 '{args.input}'")
            sys.exit(1)
    
    commands = {
        "info": cmd_info,
        "trim": cmd_trim,
        "shift": cmd_shift,
        "range": cmd_range,
        "style": cmd_style,
    }
    
    commands[args.command](args)


if __name__ == "__main__":
    main()
