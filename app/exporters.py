"""Export transcription results to 10 formats: txt, srt, vtt, lrc, ass, csv, md, json, html, docx."""

import csv
import html
import io
import json
import zipfile
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import escape as xml_escape


SUPPORTED_FORMATS = {
    "txt": ("text/plain; charset=utf-8", "txt"),
    "srt": ("application/x-subrip; charset=utf-8", "srt"),
    "vtt": ("text/vtt; charset=utf-8", "vtt"),
    "lrc": ("text/plain; charset=utf-8", "lrc"),
    "ass": ("text/plain; charset=utf-8", "ass"),
    "csv": ("text/csv; charset=utf-8", "csv"),
    "md": ("text/markdown; charset=utf-8", "md"),
    "json": ("application/json; charset=utf-8", "json"),
    "html": ("text/html; charset=utf-8", "html"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
}


@dataclass(frozen=True)
class Segment:
    index: int
    speaker: str
    start_ms: int
    end_ms: int
    text: str


_SENTENCE_END = set("。！？!?；;")
_CLAUSE_BREAK = set("，,、：:")


def _split_words_into_segments(
    words: list[dict[str, Any]],
    speaker: str,
    start_index: int,
    max_chars: int = 24,
    max_duration_ms: int = 6000,
) -> list[Segment]:
    """Split word-level timestamps into natural subtitle-sized segments."""
    segments: list[Segment] = []
    buf_words: list[str] = []
    seg_start_ms: int | None = None
    seg_end_ms = 0
    char_count = 0

    def flush() -> None:
        nonlocal buf_words, seg_start_ms, seg_end_ms, char_count
        text = "".join(buf_words).strip()
        if text and seg_start_ms is not None:
            segments.append(
                Segment(
                    index=start_index + len(segments),
                    speaker=speaker,
                    start_ms=seg_start_ms,
                    end_ms=max(seg_start_ms, seg_end_ms),
                    text=text,
                )
            )
        buf_words = []
        seg_start_ms = None
        seg_end_ms = 0
        char_count = 0

    for w in words:
        w_text = w.get("text") or ""
        if not w_text:
            continue
        w_start = int(w.get("offsetMilliseconds") or 0)
        w_dur = int(w.get("durationMilliseconds") or 0)
        w_end = max(w_start, w_start + w_dur)

        if seg_start_ms is None:
            seg_start_ms = w_start

        # Add space between Latin/alphanumeric tokens if needed
        if buf_words and buf_words[-1][-1].isascii() and buf_words[-1][-1].isalnum() and w_text[0].isascii() and w_text[0].isalnum():
            buf_words.append(" ")
            char_count += 1

        buf_words.append(w_text)
        char_count += len(w_text)
        seg_end_ms = w_end

        last_ch = w_text[-1]
        elapsed = seg_end_ms - seg_start_ms
        if last_ch in _SENTENCE_END:
            flush()
        elif (last_ch in _CLAUSE_BREAK and char_count >= 12) or char_count >= max_chars or elapsed >= max_duration_ms:
            flush()

    flush()
    return segments


def _split_text_into_lines(text: str, max_chars: int = 26) -> list[str]:
    """Split a block of text into subtitle-sized lines by newlines and punctuation."""
    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    result: list[str] = []
    for ln in raw_lines:
        if len(ln) <= max_chars:
            result.append(ln)
            continue
        buf = ""
        for ch in ln:
            buf += ch
            if ch in _SENTENCE_END or (ch in _CLAUSE_BREAK and len(buf) >= 12) or len(buf) >= max_chars:
                if buf.strip():
                    result.append(buf.strip())
                buf = ""
        if buf.strip():
            result.append(buf.strip())
    return result


def _split_text_proportionally(
    text: str,
    start_ms: int,
    end_ms: int,
    speaker: str,
    start_index: int,
) -> list[Segment]:
    """Distribute [start_ms, end_ms] proportionally across lines when word timestamps are absent."""
    lines = _split_text_into_lines(text)
    if not lines:
        return []
    if len(lines) == 1:
        return [Segment(index=start_index, speaker=speaker, start_ms=start_ms, end_ms=end_ms, text=lines[0])]

    total_dur = max(0, end_ms - start_ms)
    weights = [max(1, len(ln)) for ln in lines]
    total_weight = sum(weights)

    segments: list[Segment] = []
    cur_start = start_ms
    acc_weight = 0
    for idx, (ln, w) in enumerate(zip(lines, weights)):
        acc_weight += w
        if idx == len(lines) - 1:
            cur_end = end_ms
        else:
            cur_end = start_ms + int(round(total_dur * (acc_weight / total_weight)))
        segments.append(
            Segment(
                index=start_index + idx,
                speaker=speaker,
                start_ms=cur_start,
                end_ms=max(cur_start, cur_end),
                text=ln,
            )
        )
        cur_start = max(cur_start, cur_end)
    return segments


def extract_segments(result: dict[str, Any], include_speaker: bool = True) -> list[Segment]:
    """Normalize Azure MAI-Transcribe JSON into timed segments, splitting long phrases by word timestamps or lines."""
    phrases = result.get("phrases") or []
    segments: list[Segment] = []
    for p in phrases:
        text = (p.get("text") or "").strip()
        if not text:
            continue
        speaker_val = p.get("speaker")
        speaker = f"講者 {speaker_val}" if (include_speaker and speaker_val is not None) else ""
        words = p.get("words") or []
        start_ms = int(p.get("offsetMilliseconds") or 0)
        dur_ms = int(p.get("durationMilliseconds") or 0)
        end_ms = max(start_ms, start_ms + dur_ms)

        if words and (len(text) > 24 or dur_ms > 6000):
            split_segs = _split_words_into_segments(words, speaker=speaker, start_index=len(segments) + 1)
            if split_segs:
                segments.extend(split_segs)
                continue

        if "\n" in text or len(text) > 26 or dur_ms > 6000:
            split_segs = _split_text_proportionally(text, start_ms, end_ms, speaker=speaker, start_index=len(segments) + 1)
            if split_segs:
                segments.extend(split_segs)
                continue

        segments.append(Segment(index=len(segments) + 1, speaker=speaker, start_ms=start_ms, end_ms=end_ms, text=text))

    if not segments:
        combined = result.get("combinedPhrases") or []
        full_text = "\n".join((c.get("text") or "").strip() for c in combined if (c.get("text") or "").strip())
        if full_text:
            total_ms = int(result.get("durationMilliseconds") or 0)
            segments = _split_text_proportionally(full_text, 0, total_ms, speaker="", start_index=1)
    return segments


def _fmt_srt(ms: int) -> str:
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def _fmt_vtt(ms: int) -> str:
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{milli:03d}"


def _fmt_lrc(ms: int) -> str:
    m, rem = divmod(ms, 60_000)
    s, milli = divmod(rem, 1000)
    cs = milli // 10
    return f"{m:02d}:{s:02d}.{cs:02d}"


def _fmt_ass(ms: int) -> str:
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    cs = milli // 10
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _fmt_clock(ms: int) -> str:
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s = rem // 1000
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _build_docx(title: str, segments: list[Segment]) -> bytes:
    """Build a minimal valid .docx archive using standard library zipfile."""
    paragraphs = [title, ""]
    for seg in segments:
        prefix = f"[{_fmt_clock(seg.start_ms)} - {_fmt_clock(seg.end_ms)}] "
        if seg.speaker:
            prefix += f"{seg.speaker}: "
        paragraphs.append(prefix + seg.text)

    body_xml = "".join(
        f"<w:p><w:r><w:t xml:space=\"preserve\">{xml_escape(p)}</w:t></w:r></w:p>"
        for p in paragraphs
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}<w:sectPr/></w:body></w:document>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


def render_export(
    result: dict[str, Any],
    fmt: str,
    title: str = "Transcript",
    include_speaker: bool = True,
) -> tuple[bytes, str, str]:
    """Render transcription result into the requested format. Returns (bytes, mime_type, ext)."""
    fmt = fmt.lower().strip()
    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(f"不支援的匯出格式: {fmt}")

    mime, ext = SUPPORTED_FORMATS[fmt]
    segments = extract_segments(result, include_speaker=include_speaker)

    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"), mime, ext

    if fmt == "txt":
        lines = []
        for s in segments:
            prefix = f"{s.speaker}: " if s.speaker else ""
            lines.append(f"{prefix}{s.text}")
        return "\n".join(lines).encode("utf-8"), mime, ext

    if fmt == "srt":
        blocks = []
        for idx, s in enumerate(segments, start=1):
            label = f"[{s.speaker}] " if s.speaker else ""
            blocks.append(f"{idx}\n{_fmt_srt(s.start_ms)} --> {_fmt_srt(s.end_ms)}\n{label}{s.text}\n")
        return "\n".join(blocks).encode("utf-8"), mime, ext

    if fmt == "vtt":
        blocks = ["WEBVTT\n"]
        for s in segments:
            label = f"<v {s.speaker}>" if s.speaker else ""
            blocks.append(f"{_fmt_vtt(s.start_ms)} --> {_fmt_vtt(s.end_ms)}\n{label}{s.text}\n")
        return "\n".join(blocks).encode("utf-8"), mime, ext

    if fmt == "lrc":
        lines = [f"[ti:{title}]"]
        for s in segments:
            label = f"{s.speaker}: " if s.speaker else ""
            lines.append(f"[{_fmt_lrc(s.start_ms)}]{label}{s.text}")
        return "\n".join(lines).encode("utf-8"), mime, ext

    if fmt == "ass":
        header = (
            "[Script Info]\n"
            f"Title: {title}\n"
            "ScriptType: v4.00+\n"
            "Collisions: Normal\n"
            "PlayResX: 1280\n"
            "PlayResY: 720\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Default,Noto Sans CJK TC,36,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
            "0,0,0,0,100,100,0,0,1,2,1,2,20,20,25,1\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        )
        events = []
        for s in segments:
            safe_text = s.text.replace("\n", "\\N")
            events.append(
                f"Dialogue: 0,{_fmt_ass(s.start_ms)},{_fmt_ass(s.end_ms)},Default,{s.speaker},0,0,0,,{safe_text}"
            )
        return (header + "\n".join(events)).encode("utf-8"), mime, ext

    if fmt == "csv":
        buf = io.StringIO()
        buf.write("\ufeff")  # UTF-8 BOM for Excel
        writer = csv.writer(buf)
        writer.writerow(["序號", "講者", "開始時間", "結束時間", "開始(ms)", "結束(ms)", "內容"])
        for idx, s in enumerate(segments, start=1):
            writer.writerow([idx, s.speaker, _fmt_vtt(s.start_ms), _fmt_vtt(s.end_ms), s.start_ms, s.end_ms, s.text])
        return buf.getvalue().encode("utf-8"), mime, ext

    if fmt == "md":
        lines = [f"# {title}", ""]
        for s in segments:
            sp = f" **{s.speaker}**" if s.speaker else ""
            lines.append(f"- `{_fmt_clock(s.start_ms)} - {_fmt_clock(s.end_ms)}`{sp}：{s.text}")
        return "\n".join(lines).encode("utf-8"), mime, ext

    if fmt == "html":
        rows = "\n".join(
            f"<tr><td class='time'>{html.escape(_fmt_clock(s.start_ms))} - {html.escape(_fmt_clock(s.end_ms))}</td>"
            f"<td class='speaker'>{html.escape(s.speaker)}</td>"
            f"<td>{html.escape(s.text)}</td></tr>"
            for s in segments
        )
        doc = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#111827;line-height:1.6}}
h1{{font-size:1.4rem;border-bottom:2px solid #e5e7eb;padding-bottom:.5rem}}
table{{width:100%;border-collapse:collapse;margin-top:1rem}}
th,td{{padding:.6rem .75rem;border-bottom:1px solid #e5e7eb;text-align:left;vertical-align:top}}
.time{{white-space:nowrap;font-family:monospace;color:#4b5563;font-size:.9rem}}
.speaker{{white-space:nowrap;font-weight:600;color:#2563eb}}
</style>
</head>
<body>
<h1>{html.escape(title)}</h1>
<table>
<thead><tr><th>時間軸</th><th>講者</th><th>逐字內容</th></tr></thead>
<tbody>{rows}</tbody>
</table>
</body>
</html>"""
        return doc.encode("utf-8"), mime, ext

    if fmt == "docx":
        return _build_docx(title, segments), mime, ext

    raise ValueError(f"不支援的匯出格式: {fmt}")


def render_export_zip(
    result: dict[str, Any],
    formats: list[str],
    title: str = "Transcript",
    include_speaker: bool = True,
) -> bytes:
    """Bundle multiple selected export formats into a single ZIP archive."""
    clean_formats = []
    seen = set()
    for f in formats:
        fmt = f.lower().strip()
        if fmt and fmt not in seen:
            if fmt not in SUPPORTED_FORMATS:
                raise ValueError(f"不支援的匯出格式: {fmt}")
            seen.add(fmt)
            clean_formats.append(fmt)

    if not clean_formats:
        raise ValueError("請至少選擇一種匯出格式")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fmt in clean_formats:
            content, _, ext = render_export(result, fmt, title=title, include_speaker=include_speaker)
            zf.writestr(f"{title}.{ext}", content)
    return buf.getvalue()

