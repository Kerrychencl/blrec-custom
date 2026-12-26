import os
import re
from contextlib import suppress
from subprocess import PIPE, Popen, TimeoutExpired
from typing import Any, Dict, Final, List, Optional, Tuple, Union

import attr
from reactivex import Observable, abc, create
from reactivex.disposable import CompositeDisposable, Disposable, SerialDisposable
from reactivex.scheduler.currentthreadscheduler import CurrentThreadScheduler
from tqdm import tqdm

from blrec.path.helpers import video_path
from blrec.utils.job_object import assign_process_to_job

__all__ = 'RemuxingResult', 'remux_video', 'summarize_remux_error'

_ERROR_PATTERN = re.compile(
    r'\b(error|missing|invalid|corrupt|illegal|overflow|out of range)\b', re.IGNORECASE
)
_EMPTY_MEDIA_PATTERN = re.compile(r'video:\s*0\s*KiB\s+audio:\s*0\s*KiB', re.IGNORECASE)
_FATAL_DIAGNOSTIC_PATTERN = re.compile(
    r'\b(fail(?:ed|ure)?|cannot|unable|denied|no space|broken pipe|killed|abort(?:ed)?|not found|fatal)\b',
    re.IGNORECASE,
)
_SIZE_PATTERN: Final = re.compile(r'size=\s*(?P<number>\d+)(?P<unit>(?:[kKMG]i?)?B)')
_ADDR_PATTERN: Final = re.compile(r'@\s*(?:0x)?[0-9a-fA-F]{6,16}\b')
_HEX_PATTERN: Final = re.compile(r'\b0x[0-9a-fA-F]+\b')
_TIME_PATTERN: Final = re.compile(r'\b\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\b')
_NUM_PATTERN: Final = re.compile(r'(?<![A-Za-z_])[-+]?\d+(?:\.\d+)?')
_MAX_DIAGNOSTIC_LINE_CHARS: Final[int] = 1000
_UNIT_MULT = {
    'B': 1,
    'kB': 1024,
    'KB': 1024,
    'KiB': 1024,
    'MB': 1024**2,
    'MiB': 1024**2,
    'GB': 1024**3,
    'GiB': 1024**3,
}


@attr.s(auto_attribs=True, slots=True, frozen=True)
class RemuxingProgress:
    count: int
    total: int


@attr.s(auto_attribs=True, slots=True, frozen=True)
class RemuxingResult:
    return_code: int
    output: str

    def is_done(self) -> bool:
        return self.return_code == 0

    def is_empty_output(self) -> bool:
        return 'Output file is empty' in self.output or _EMPTY_MEDIA_PATTERN.search(self.output) is not None

    def is_successful(self) -> bool:
        return self.is_done() and not self.is_empty_output() and not self.may_timestamps_incorrect() and not self.has_errors()

    def is_warned(self) -> bool:
        return self.is_done() and self.may_timestamps_incorrect()

    def is_failed(self) -> bool:
        return not self.is_done() or self.has_errors()

    def has_errors(self) -> bool:
        return _ERROR_PATTERN.search(self.output) is not None

    def may_timestamps_incorrect(self) -> bool:
        return 'Non-monotonous DTS in output stream' in self.output


def summarize_remux_error(
    remux_result: Optional[RemuxingResult],
    fallback: str = 'ffmpeg remux failed',
) -> str:
    if remux_result is None:
        return fallback
    lines = [line.strip() for line in (remux_result.output or '').splitlines() if line.strip()]
    for line in reversed(lines):
        if any(
            kw in line.lower()
            for kw in ('error', 'invalid', 'corrupt', 'fail', 'no space', 'denied', 'cannot', 'unable', 'missing')
        ):
            return f'rc={remux_result.return_code}: {line[:300]}'
    if lines:
        return f'rc={remux_result.return_code}: {lines[-1][:300]}'
    return f'{fallback} (rc={remux_result.return_code})'


def _parse_size(line: str) -> int:
    match = _SIZE_PATTERN.search(line)
    assert match is not None
    unit = match.group('unit')
    if unit not in _UNIT_MULT:
        raise ValueError(unit)
    return int(match.group('number')) * _UNIT_MULT[unit]


def _should_output_line(line: str) -> bool:
    s = line.strip()
    return not (
        s.startswith(('frame=', 'Press [q]'))
        or (s.startswith('[hls') and 'Opening' in s and 'for reading' in s)
    )


def _normalize_diagnostic_line(line: str) -> str:
    text = line.strip()
    text = _ADDR_PATTERN.sub('@ <addr>', text)
    text = _HEX_PATTERN.sub('<hex>', text)
    text = _TIME_PATTERN.sub('<time>', text)
    text = _NUM_PATTERN.sub('<num>', text)
    return ' '.join(text.split())


def _is_empty_media_line(line: str) -> bool:
    return 'Output file is empty' in line or _EMPTY_MEDIA_PATTERN.search(line) is not None


def _is_critical_diagnostic_line(line: str, *, is_empty_media: bool = False) -> bool:
    return (
        is_empty_media
        or _ERROR_PATTERN.search(line) is not None
        or _FATAL_DIAGNOSTIC_PATTERN.search(line) is not None
        or 'Non-monotonous DTS in output stream' in line
    )


def _truncate_diagnostic_line(text: str, max_len: int = _MAX_DIAGNOSTIC_LINE_CHARS) -> str:
    if len(text) <= max_len:
        return text
    if max_len <= 16:
        return text[:max_len]

    suffix = '...[cut]'
    head_limit = max_len - len(suffix)
    head = text[:head_limit]

    critical_span: Optional[Tuple[int, int]] = None
    for literal in ('Output file is empty', 'Non-monotonous DTS in output stream'):
        idx = text.find(literal)
        if idx >= 0 and idx + len(literal) > head_limit:
            critical_span = (idx, idx + len(literal))
            break
    if critical_span is None:
        for pat in (_EMPTY_MEDIA_PATTERN, _ERROR_PATTERN, _FATAL_DIAGNOSTIC_PATTERN):
            match = pat.search(text)
            if match is not None and match.end() > head_limit:
                critical_span = match.span()
                break

    if critical_span is None:
        return head + suffix

    start, end = critical_span
    context_pad = 32
    win_start = max(0, start - context_pad)
    win_end = min(len(text), end + context_pad)
    snippet = text[win_start:win_end]
    sep = ' ... '
    remaining = max_len - len(sep) - len(snippet) - len(suffix)
    if remaining > 0:
        return text[:remaining] + sep + snippet + suffix
    return (snippet + suffix)[:max_len]


@attr.s(auto_attribs=True, slots=True)
class _DiagnosticEntry:
    sample: str
    is_empty_media: bool
    is_critical: bool
    count: int = 1


class _DiagnosticCollector:
    def __init__(
        self,
        *,
        max_entries: int = 200,
        max_chars: int = 16000,
        max_line_chars: int = _MAX_DIAGNOSTIC_LINE_CHARS,
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._max_critical_entries = max(self._max_entries, min(self._max_entries * 2, 400))
        self._max_chars = max(64, max_chars)
        self._max_line_chars = max(32, max_line_chars)
        self._entries: Dict[Tuple[bool, bool, str], _DiagnosticEntry] = {}
        self._omitted_entries: int = 0
        self._omitted_lines: int = 0

    def add(self, line: str) -> None:
        raw = line.rstrip('\r\n')
        is_empty_media = _is_empty_media_line(raw)
        is_critical = _is_critical_diagnostic_line(raw, is_empty_media=is_empty_media)
        key = (is_empty_media, is_critical, _normalize_diagnostic_line(raw))

        existing = self._entries.get(key)
        if existing is not None:
            existing.count += 1
            return

        if len(self._entries) >= self._max_entries:
            if not is_critical:
                self._omitted_entries += 1
                self._omitted_lines += 1
                return
            evicted_key: Optional[Tuple[bool, bool, str]] = None
            for k, entry in self._entries.items():
                if not entry.is_critical:
                    evicted_key = k
                    break
            if evicted_key is not None:
                evicted = self._entries.pop(evicted_key)
                self._omitted_entries += 1
                self._omitted_lines += evicted.count
            elif len(self._entries) >= self._max_critical_entries:
                self._omitted_entries += 1
                self._omitted_lines += 1
                return

        sample = _truncate_diagnostic_line(raw, self._max_line_chars)
        self._entries[key] = _DiagnosticEntry(
            sample=sample,
            is_empty_media=is_empty_media,
            is_critical=is_critical,
            count=1,
        )

    @staticmethod
    def _format_entry(entry: _DiagnosticEntry) -> str:
        if entry.count > 1:
            return f'{entry.sample} (repeated {entry.count} times)\n'
        return f'{entry.sample}\n'

    def render(self) -> str:
        entries = list(self._entries.values())
        rendered = [self._format_entry(e) for e in entries]
        total_len = sum(len(s) for s in rendered)

        if self._omitted_entries == 0 and total_len <= self._max_chars:
            return ''.join(rendered)

        omitted_entries = self._omitted_entries
        omitted_lines = self._omitted_lines
        kept = [True] * len(entries)

        def _summary_text(o_entries: int, o_lines: int) -> str:
            if o_entries <= 0:
                return ''
            return f'... ({o_entries} diagnostic entries, {o_lines} lines omitted)\n'

        def _current_total(o_entries: int, o_lines: int) -> int:
            return sum(len(rendered[i]) for i, flag in enumerate(kept) if flag) + len(
                _summary_text(o_entries, o_lines)
            )

        if _current_total(omitted_entries, omitted_lines) > self._max_chars:
            for i in range(len(entries)):
                if kept[i] and not entries[i].is_critical:
                    kept[i] = False
                    omitted_entries += 1
                    omitted_lines += entries[i].count
                    if _current_total(omitted_entries, omitted_lines) <= self._max_chars:
                        break

        if _current_total(omitted_entries, omitted_lines) > self._max_chars:
            for i in range(len(entries)):
                if (
                    kept[i]
                    and not entries[i].is_empty_media
                    and _ERROR_PATTERN.search(entries[i].sample) is None
                    and _FATAL_DIAGNOSTIC_PATTERN.search(entries[i].sample) is None
                ):
                    kept[i] = False
                    omitted_entries += 1
                    omitted_lines += entries[i].count
                    if _current_total(omitted_entries, omitted_lines) <= self._max_chars:
                        break

        if _current_total(omitted_entries, omitted_lines) > self._max_chars:
            for i in range(len(entries)):
                if kept[i] and not entries[i].is_empty_media:
                    kept[i] = False
                    omitted_entries += 1
                    omitted_lines += entries[i].count
                    if _current_total(omitted_entries, omitted_lines) <= self._max_chars:
                        break

        if _current_total(omitted_entries, omitted_lines) > self._max_chars:
            for i in range(len(entries)):
                if kept[i]:
                    kept[i] = False
                    omitted_entries += 1
                    omitted_lines += entries[i].count
                    if _current_total(omitted_entries, omitted_lines) <= self._max_chars:
                        break

        parts = [rendered[i] for i, flag in enumerate(kept) if flag]
        summary = _summary_text(omitted_entries, omitted_lines)
        if summary:
            parts.append(summary)
        result = ''.join(parts)
        if len(result) > self._max_chars:
            return result[: self._max_chars]
        return result


def remux_video(
    in_path: str,
    out_path: str,
    metadata_path: Optional[str] = None,
    *,
    display_progress: bool = False,
    remove_filler_data: bool = False,
    include_chapters: bool = True,
) -> Observable[Union[RemuxingProgress, RemuxingResult]]:
    src = video_path(in_path) if in_path.endswith('.m3u8') else in_path
    total, postfix = os.path.getsize(src), os.path.basename(src)

    def subscribe(
        observer: abc.ObserverBase[Union[RemuxingProgress, RemuxingResult]],
        scheduler: Optional[abc.SchedulerBase] = None,
    ) -> abc.DisposableBase:
        _scheduler = scheduler or CurrentThreadScheduler.singleton()
        disposed = False
        cancelable = SerialDisposable()
        proc_ref: Optional[Popen[str]] = None

        def action(scheduler: abc.SchedulerBase, state: Optional[Any] = None) -> None:
            nonlocal proc_ref
            if disposed:
                return
            args: List[str] = ['ffmpeg', '-i', in_path]
            if metadata_path is not None:
                chapter_map = '1' if include_chapters else '-1'
                args.extend(['-i', metadata_path, '-map_metadata', '1', '-map_chapters', chapter_map])
            args.extend(['-codec', 'copy'])
            if remove_filler_data:
                args.extend(['-bsf:v', 'filter_units=remove_types=12'])
            args.extend([out_path, '-y'])

            collector = _DiagnosticCollector()
            with tqdm(
                desc='Remuxing', total=total, unit='B', unit_scale=True,
                unit_divisor=1024, postfix=postfix, disable=not display_progress,
            ) as pbar:
                try:
                    with Popen(args, stderr=PIPE, encoding='utf8', errors='backslashreplace') as process:
                        assign_process_to_job(process)
                        proc_ref = process
                        assert process.stderr is not None
                        while not disposed:
                            line = process.stderr.readline()
                            if not line:
                                if process.poll() is not None:
                                    break
                                continue
                            with suppress(Exception):
                                size = _parse_size(line)
                                pbar.update(size - pbar.n)
                                observer.on_next(RemuxingProgress(size, total))
                            if _should_output_line(line):
                                collector.add(line)

                        if disposed and process.poll() is None:
                            with suppress(Exception):
                                process.terminate()
                            try:
                                process.wait(timeout=3)
                            except TimeoutExpired:
                                with suppress(Exception):
                                    process.kill()
                                with suppress(Exception):
                                    process.wait()

                        if not disposed and process.returncode == 0:
                            pbar.update(total)
                            observer.on_next(RemuxingProgress(total, total))
                except Exception as e:
                    if not disposed:
                        observer.on_error(e)
                else:
                    if not disposed:
                        observer.on_next(RemuxingResult(process.returncode, collector.render()))
                        observer.on_completed()
                finally:
                    proc_ref = None

        cancelable.disposable = _scheduler.schedule(action)

        def dispose() -> None:
            nonlocal disposed
            disposed = True
            proc = proc_ref
            if proc is not None and proc.poll() is None:
                with suppress(Exception):
                    proc.terminate()

        return CompositeDisposable(cancelable, Disposable(dispose))

    return create(subscribe)
