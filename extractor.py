"""Real document text extraction and structured syllabus analyzer for Campus OS.

Supports:
- .pdf  (pure-Python stream/FlateDecode/TJ/Tj/UTF-16BE extraction + per-page diagnostics)
- .pptx (zipfile + DrawingML slide XML + speaker notes)
- .docx (zipfile + WordprocessingML paragraphs, headings, tables)
- .txt / .md / .csv (UTF-8 / Latin-1 fallback)
- .png / .jpg / .jpeg / .webp (explicit OCR check via Tesseract CLI or Gemini if configured)

Never silently skips unreadable or scanned pages: every page warning is returned
so students can verify and edit before generating their study schedule.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

# Topic classification keywords (tailored for engineering curricula)
DERIVATION_RE = re.compile(
    r"\b(deriv(?:e|ation)|proof|prove|theorem|lemma|law of|maxwell|euler|laplace|fourier|transform|equation|formula|identity|hamilton|lagrang|schrodinger|bernoulli|navier|gauss|stokes|green's)\b",
    re.I,
)
NUMERICAL_RE = re.compile(
    r"\b(numerical|problem|calculate|matrix|matrices|eigen|determinant|integral|integration|differential|solve|series|convergence|vector|circuit|mesh|nodal|stress|strain|moment|kinematics|thermodynamic|cycle|efficiency|probability|distribution|regression|correlation|interpolation|newton|raphson|runge)\b",
    re.I,
)
PROGRAMMING_RE = re.compile(
    r"\b(program(?:ming)?|algorithm|code|coding|c\+\+|python|java|javascript|sql|pointer|struct(?:ure)?|linked list|tree|graph|stack|queue|sorting|searching|recursion|array|function|class|oop|object[- ]oriented|api|database|thread|process|deadlock|scheduling|compiler|parser|git|linux|shell|html|css|react|node)\b",
    re.I,
)
PRACTICAL_RE = re.compile(
    r"\b(lab(?:oratory)?|practical|experiment|viva|workshop|demo(?:nstration)?|calibration|measurement|oscilloscope|circuit assembly|simulation|matlab|cad|autocad|project|mini[- ]project|fabrication|welding|testing|titration|spectrophotometer)\b",
    re.I,
)

MODULE_HEADER_RE = re.compile(
    r"^\s*(?:module|unit|chapter|section|part|week)\s*[-:#.]?\s*([IVXLC]+|\d+)\s*[-:.)]?\s*(.*)$",
    re.I,
)
TOPIC_BULLET_RE = re.compile(r"^\s*(?:[-*•▪◦‣]|\d+(?:\.\d+)*[.)]|[a-zA-Z][.)])\s+(.+)$")


def _clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t\x0b\x0c]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _decode_pdf_literal(raw: bytes) -> str:
    """Decode PDF literal string bytes including escapes and UTF-16BE BOM."""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b == 0x5C and i + 1 < n:  # backslash escape
            nxt = raw[i + 1]
            mapping = {
                ord("n"): 0x0A,
                ord("r"): 0x0D,
                ord("t"): 0x09,
                ord("b"): 0x08,
                ord("f"): 0x0C,
                ord("("): 0x28,
                ord(")"): 0x29,
                ord("\\"): 0x5C,
            }
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            if nxt in (0x0D, 0x0A):
                i += 2
                if nxt == 0x0D and i < n and raw[i] == 0x0A:
                    i += 1
                continue
            if 48 <= nxt <= 55:  # octal escape
                oct_digits = raw[i + 1 : i + 4]
                m = re.match(rb"^[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                    continue
            out.append(nxt)
            i += 2
        else:
            out.append(b)
            i += 1
    if out.startswith(b"\xfe\xff"):
        try:
            return out[2:].decode("utf-16-be", errors="replace")
        except Exception:
            pass
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", errors="replace")


def _decode_pdf_hex(hex_bytes: bytes) -> str:
    cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", hex_bytes)
    if len(cleaned) % 2 == 1:
        cleaned += b"0"
    try:
        raw = bytes.fromhex(cleaned.decode("ascii"))
    except Exception:
        return ""
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


import time

def _iter_pdf_streams_linear(raw: bytes, max_seconds: float = 8.0):
    """Strict O(N) linear PDF stream scanner (zero regex backtracking / ReDoS)."""
    pos = 0
    n = len(raw)
    deadline = time.monotonic() + max_seconds
    while pos < n and time.monotonic() < deadline:
        s_idx = raw.find(b"stream", pos)
        if s_idx == -1:
            break
        # Verify "stream" is followed by \r\n, \n, or \r (and preceded by whitespace or '>')
        prev_ok = s_idx == 0 or raw[s_idx - 1 : s_idx] in (b" ", b"\t", b"\r", b"\n", b">")
        after = s_idx + 6
        if not prev_ok or after >= n:
            pos = after
            continue
        if raw[after : after + 2] == b"\r\n":
            body_start = after + 2
        elif raw[after : after + 1] in (b"\n", b"\r"):
            body_start = after + 1
        else:
            pos = after
            continue
        e_idx = raw.find(b"endstream", body_start)
        if e_idx == -1:
            break
        # Locate nearest preceding object dictionary '<< ... >>' within 4 KB window
        win_start = max(0, s_idx - 4096)
        dict_end = raw.rfind(b">>", win_start, s_idx)
        dict_start = raw.rfind(b"<<", win_start, dict_end) if dict_end != -1 else -1
        dict_part = raw[dict_start + 2 : dict_end] if (dict_start != -1 and dict_end > dict_start) else b""
        # Strip trailing CRLF / LF right before endstream
        body_end = e_idx
        if body_end >= 2 and raw[body_end - 2 : body_end] == b"\r\n":
            body_end -= 2
        elif body_end >= 1 and raw[body_end - 1 : body_end] in (b"\n", b"\r"):
            body_end -= 1
        yield dict_part, raw[body_start:body_end]
        pos = e_idx + 9


def _parse_pdf_literal_at(buf: bytes, start: int) -> tuple[bytes, int]:
    """Scan balanced PDF literal string starting at '(' in strict O(k) time."""
    n = len(buf)
    i = start + 1
    depth = 1
    out_start = i
    while i < n and depth > 0:
        b = buf[i]
        if b == 0x5C:  # backslash escape
            i += 2
            continue
        if b == 0x28:  # '('
            depth += 1
        elif b == 0x29:  # ')'
            depth -= 1
            if depth == 0:
                return buf[out_start:i], i + 1
        i += 1
    return buf[out_start:n], n


def _extract_text_from_pdf_stream(stream_data: bytes) -> str:
    """Strict O(N) extractor for PDF text operators (Tj, TJ, ', \") — ReDoS-free."""
    if not stream_data or len(stream_data) > 2_000_000:
        return ""
    if b"Tj" not in stream_data and b"TJ" not in stream_data and b"'" not in stream_data:
        return ""

    # Collect BT .. ET regions linearly
    blocks: list[bytes] = []
    pos = 0
    n = len(stream_data)
    while pos < n:
        bt = stream_data.find(b"BT", pos)
        if bt == -1:
            break
        prev_ok = bt == 0 or stream_data[bt - 1 : bt].isspace() or stream_data[bt - 1 : bt] in (b"]", b")", b">")
        nxt_ok = bt + 2 >= n or stream_data[bt + 2 : bt + 3].isspace() or stream_data[bt + 2 : bt + 3] in (b"/", b"(")
        if not (prev_ok and nxt_ok):
            pos = bt + 2
            continue
        et = stream_data.find(b"ET", bt + 2)
        if et == -1:
            blocks.append(stream_data[bt + 2 :])
            break
        blocks.append(stream_data[bt + 2 : et])
        pos = et + 2

    if not blocks:
        blocks = [stream_data]

    chunks: list[str] = []
    for block in blocks:
        bn = len(block)
        i = 0
        line_parts: list[str] = []
        last_str: str = ""
        has_last = False
        while i < bn:
            b = block[i]
            if b == 0x28:  # '(' literal string
                raw_lit, i = _parse_pdf_literal_at(block, i)
                last_str = _decode_pdf_literal(raw_lit)
                has_last = True
                continue
            if b == 0x3C and i + 1 < bn and block[i + 1 : i + 2] != b"<":  # '<hex>'
                end_h = block.find(b">", i + 1)
                if end_h != -1 and end_h - i < 8192:
                    last_str = _decode_pdf_hex(block[i + 1 : end_h])
                    has_last = True
                    i = end_h + 1
                    continue
            if b == 0x5B:  # '[' TJ array
                j = i + 1
                arr_parts: list[str] = []
                num_buf = bytearray()
                while j < bn and block[j] != 0x5D:
                    cb = block[j]
                    if cb == 0x28:
                        raw_lit, j = _parse_pdf_literal_at(block, j)
                        arr_parts.append(_decode_pdf_literal(raw_lit))
                        num_buf.clear()
                    elif cb == 0x3C and j + 1 < bn and block[j + 1 : j + 2] != b"<":
                        eh = block.find(b">", j + 1)
                        if eh != -1:
                            arr_parts.append(_decode_pdf_hex(block[j + 1 : eh]))
                            j = eh + 1
                        else:
                            j += 1
                        num_buf.clear()
                    elif cb in b"-+0123456789.":
                        num_buf.append(cb)
                        j += 1
                    else:
                        if num_buf:
                            try:
                                if float(num_buf) < -180:
                                    arr_parts.append(" ")
                            except ValueError:
                                pass
                            num_buf.clear()
                        j += 1
                if num_buf:
                    try:
                        if float(num_buf) < -180:
                            arr_parts.append(" ")
                    except ValueError:
                        pass
                i = j + 1 if j < bn else bn
                # Check if followed by TJ
                k = i
                while k < bn and block[k : k + 1] in (b" ", b"\t", b"\r", b"\n"):
                    k += 1
                if block[k : k + 2] == b"TJ":
                    if arr_parts:
                        line_parts.append("".join(arr_parts))
                    i = k + 2
                continue
            if b == 0x54 and i + 1 < bn:  # T*, Td, TD, Tj, TJ
                nb = block[i + 1 : i + 2]
                if nb == b"j":
                    if has_last and last_str:
                        line_parts.append(last_str)
                    has_last = False
                    i += 2
                    continue
                if nb in (b"*", b"d", b"D"):
                    if line_parts:
                        txt_line = "".join(line_parts).strip()
                        if txt_line:
                            chunks.append(txt_line)
                        line_parts = []
                    i += 2
                    continue
            if b in (0x27, 0x22):  # ' or "
                if line_parts:
                    txt_line = "".join(line_parts).strip()
                    if txt_line:
                        chunks.append(txt_line)
                    line_parts = []
                if has_last and last_str:
                    line_parts.append(last_str)
                has_last = False
                i += 1
                continue
            i += 1
        if line_parts:
            txt_line = "".join(line_parts).strip()
            if txt_line:
                chunks.append(txt_line)
    return "\n".join(chunks)


def _decompress_stream(dict_part: bytes, body: bytes) -> tuple[bytes, str | None]:
    if b"/FlateDecode" in dict_part or b"/Fl" in dict_part:
        for wbits in (15, -15, 31):
            try:
                return zlib.decompress(body, wbits), None
            except zlib.error:
                continue
        return b"", "FlateDecode decompression failed"
    if b"/DCTDecode" in dict_part or b"/JPXDecode" in dict_part or b"/JBIG2Decode" in dict_part or b"/CCITTFaxDecode" in dict_part:
        return b"", "IMAGE_STREAM"
    return body, None


def _run_tesseract(file_path: Path) -> str | None:
    cmd = os.environ.get("TESSERACT_CMD", "").strip() or shutil.which("tesseract")
    if not cmd:
        return None
    try:
        res = subprocess.run(
            [cmd, str(file_path), "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if res.returncode == 0 and res.stdout.strip():
            return _clean_text(res.stdout)
    except Exception:
        return None
    return None


def extract_pdf(file_path: Path) -> dict[str, Any]:
    raw = file_path.read_bytes()
    warnings: list[str] = []

    if not raw.startswith(b"%PDF") and b"%PDF" not in raw[:1024]:
        warnings.append("File header does not look like a standard PDF.")

    # Count /Type /Page objects (excluding /Pages)
    page_objs = re.findall(rb"/Type\s*/Page\b(?!s)", raw)
    declared_pages = len(page_objs)

    # Extract streams linearly (ReDoS-free) with a hard time cap
    pages_text: list[str] = []
    image_stream_count = 0
    unreadable_streams = 0
    deadline = time.monotonic() + 8.0

    content_index = 0
    for dict_part, body in _iter_pdf_streams_linear(raw, max_seconds=8.0):
        if time.monotonic() >= deadline:
            warnings.append("PDF parsing hit safety time limit on a large file; remaining pages were skipped — please review extracted topics.")
            break
        if b"/Subtype" in dict_part and b"/Image" in dict_part:
            image_stream_count += 1
            continue
        if b"/Subtype" in dict_part and b"/Form" not in dict_part and b"/XML" in dict_part:
            continue
        data, err = _decompress_stream(dict_part, body)
        if err == "IMAGE_STREAM":
            image_stream_count += 1
            continue
        if err:
            unreadable_streams += 1
            continue
        txt = _extract_text_from_pdf_stream(data)
        # Filter out pure font cmap noise
        readable_chars = sum(1 for ch in txt if ch.isalnum() or ch.isspace() or ch in ".,;:-()/+&")
        if txt and len(txt) >= 3 and (readable_chars / max(len(txt), 1)) > 0.6:
            content_index += 1
            pages_text.append(_clean_text(txt))
        elif b"/Contents" in dict_part or b"BT" in data:
            content_index += 1
            pages_text.append("")
            warnings.append(f"Page/stream {content_index} contained no readable text (may be scanned or custom-encoded font).")

    # Compare extracted non-empty streams against declared pages
    page_count = max(declared_pages, len(pages_text), 1 if (declared_pages or pages_text) else 0)
    non_empty_pages = [p for p in pages_text if p.strip()]

    if unreadable_streams > 0:
        warnings.append(f"{unreadable_streams} compressed PDF stream(s) could not be decompressed.")

    if declared_pages > 0 and len(non_empty_pages) < declared_pages:
        missing = declared_pages - len(non_empty_pages)
        warnings.append(
            f"Detected {declared_pages} page(s), extracted readable text from {len(non_empty_pages)}. "
            f"{missing} page(s) appear blank, scanned, or use unsupported font encoding — please review manually or enable OCR."
        )

    if not non_empty_pages and (image_stream_count > 0 or declared_pages > 0):
        # Attempt OCR fallback flag
        warnings.append(
            "This PDF appears to be scanned/image-only or uses embedded CID fonts without extractable text. "
            "Configure GEMINI_API_KEY (multimodal OCR) or install Tesseract OCR, or paste/edit topics manually."
        )

    if declared_pages == 0 and not non_empty_pages:
        warnings.append("No text could be extracted from this PDF.")

    # Format page-labeled text
    labeled_pages: list[dict[str, str]] = []
    if pages_text:
        for idx, pt in enumerate(pages_text, 1):
            labeled_pages.append({"label": f"Page {idx}", "text": pt})
    elif declared_pages:
        for idx in range(1, declared_pages + 1):
            labeled_pages.append({"label": f"Page {idx}", "text": ""})

    full_text = "\n\n".join(
        f"--- {p['label']} ---\n{p['text']}" for p in labeled_pages if p["text"].strip()
    ).replace("\x00", "")

    if not full_text.strip():
        status = "needs_ocr"
    elif warnings:
        status = "partial"
    else:
        status = "extracted"

    return {
        "text": full_text,
        "pages": labeled_pages,
        "page_count": page_count,
        "warnings": warnings,
        "status": status,
        "method": "native_pdf_parser",
        "image_stream_count": image_stream_count,
    }


def extract_docx(file_path: Path) -> dict[str, Any]:
    warnings: list[str] = []
    paragraphs: list[str] = []
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return {
                    "text": "",
                    "pages": [],
                    "page_count": 0,
                    "warnings": ["DOCX archive is missing word/document.xml."],
                    "status": "failed",
                    "method": "docx_xml",
                }
            xml_data = zf.read("word/document.xml")
            root = ET.fromstring(xml_data)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag == "p":
                    texts = [t.text for t in elem.findall(".//w:t", ns) if t.text]
                    line = "".join(texts).strip()
                    if line:
                        paragraphs.append(line)
            media = [n for n in zf.namelist() if n.startswith("word/media/")]
            if media:
                warnings.append(
                    f"Document contains {len(media)} embedded image(s); text inside images is not extracted without OCR."
                )
    except Exception as exc:
        return {
            "text": "",
            "pages": [],
            "page_count": 0,
            "warnings": [f"Failed to read DOCX file: {exc}"],
            "status": "failed",
            "method": "docx_xml",
        }

    full_text = _clean_text("\n".join(paragraphs))
    if not full_text:
        warnings.append("No readable text found inside DOCX file.")
    return {
        "text": full_text,
        "pages": [{"label": "Document", "text": full_text}] if full_text else [],
        "page_count": max(1, len(paragraphs) // 25 + 1) if full_text else 0,
        "warnings": warnings,
        "status": "partial" if warnings and full_text else ("extracted" if full_text else "needs_ocr"),
        "method": "docx_xml",
    }


def extract_pptx(file_path: Path) -> dict[str, Any]:
    warnings: list[str] = []
    pages: list[dict[str, str]] = []
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            slide_names = sorted(
                (n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
                key=lambda n: int(re.search(r"slide(\d+)\.xml", n).group(1)),
            )
            if not slide_names:
                return {
                    "text": "",
                    "pages": [],
                    "page_count": 0,
                    "warnings": ["PPTX archive contains no slide XML files."],
                    "status": "failed",
                    "method": "pptx_xml",
                }
            for sname in slide_names:
                snum = re.search(r"slide(\d+)\.xml", sname).group(1)
                root = ET.fromstring(zf.read(sname))
                texts = [e.text.strip() for e in root.iter() if e.tag.endswith("}t") and e.text and e.text.strip()]
                # Also check speaker notes if present
                notes_name = f"ppt/notesSlides/notesSlide{snum}.xml"
                notes_texts: list[str] = []
                if notes_name in zf.namelist():
                    nroot = ET.fromstring(zf.read(notes_name))
                    notes_texts = [e.text.strip() for e in nroot.iter() if e.tag.endswith("}t") and e.text and e.text.strip()]
                combined = "\n".join(texts)
                if notes_texts:
                    combined += ("\nNotes: " if combined else "Notes: ") + " ".join(notes_texts)
                combined = _clean_text(combined)
                pages.append({"label": f"Slide {snum}", "text": combined})
                if not combined:
                    warnings.append(f"Slide {snum} had no extractable text (possibly image-only).")
    except Exception as exc:
        return {
            "text": "",
            "pages": [],
            "page_count": 0,
            "warnings": [f"Failed to read PPTX file: {exc}"],
            "status": "failed",
            "method": "pptx_xml",
        }

    full_text = "\n\n".join(f"--- {p['label']} ---\n{p['text']}" for p in pages if p["text"].strip())
    return {
        "text": full_text,
        "pages": pages,
        "page_count": len(pages),
        "warnings": warnings,
        "status": "partial" if warnings and full_text else ("extracted" if full_text else "needs_ocr"),
        "method": "pptx_xml",
    }


def extract_text_file(file_path: Path) -> dict[str, Any]:
    raw = file_path.read_bytes()
    warnings: list[str] = []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")
        warnings.append("File was not valid UTF-8; decoded using Latin-1 fallback.")
    text = _clean_text(text)
    if not text:
        warnings.append("File appears to be empty.")
    return {
        "text": text,
        "pages": [{"label": "Section 1", "text": text}] if text else [],
        "page_count": 1 if text else 0,
        "warnings": warnings,
        "status": "extracted" if text else "needs_review",
        "method": "plain_text",
    }


def extract_image_file(file_path: Path) -> dict[str, Any]:
    ocr_text = _run_tesseract(file_path)
    if ocr_text:
        return {
            "text": ocr_text,
            "pages": [{"label": "Image (OCR)", "text": ocr_text}],
            "page_count": 1,
            "warnings": ["Extracted via local Tesseract OCR — please verify technical terms and equations."],
            "status": "partial",
            "method": "tesseract_ocr",
        }
    return {
        "text": "",
        "pages": [{"label": "Image", "text": ""}],
        "page_count": 1,
        "warnings": [
            "Image upload saved, but OCR is not available locally (no Tesseract or GEMINI_API_KEY configured). "
            "Add GEMINI_API_KEY in .env or install Tesseract to auto-extract text from scanned notes, or enter topics manually."
        ],
        "status": "needs_ocr",
        "method": "ocr_unavailable",
    }


def extract_document(file_path: Path, filename: str) -> dict[str, Any]:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return extract_pdf(file_path)
    if ext == ".docx":
        return extract_docx(file_path)
    if ext == ".pptx":
        return extract_pptx(file_path)
    if ext in (".txt", ".md", ".csv", ".json"):
        return extract_text_file(file_path)
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        return extract_image_file(file_path)
    return {
        "text": "",
        "pages": [],
        "page_count": 0,
        "warnings": [f"Unsupported file format '{ext or 'unknown'}'. Upload PDF, PPTX, DOCX, TXT, MD, CSV, or image files."],
        "status": "unsupported",
        "method": "none",
    }


def classify_topic_type(title: str, context: str = "") -> str:
    combined = f"{title} {context}"
    if PRACTICAL_RE.search(combined):
        return "practical"
    if PROGRAMMING_RE.search(combined):
        return "programming"
    if DERIVATION_RE.search(combined):
        return "derivation"
    if NUMERICAL_RE.search(combined):
        return "numerical"
    return "concept"


def estimate_topic_minutes(topic_type: str, subtopic_count: int) -> int:
    base = {
        "concept": 40,
        "numerical": 55,
        "derivation": 60,
        "programming": 60,
        "practical": 50,
    }.get(topic_type, 45)
    extra = min(subtopic_count, 5) * 10
    return min(120, max(25, base + extra))


def estimate_topic_difficulty(title: str, topic_type: str) -> int:
    if topic_type in ("derivation", "numerical"):
        return 4
    if topic_type == "programming":
        return 3
    if re.search(r"\b(quantum|relativity|eigen|fourier|laplace|compiler|deadlock|concurrency|neural|stochastic|advanced)\b", title, re.I):
        return 4
    if re.search(r"\b(introduction|overview|basics|fundamentals|history|scope|definition)\b", title, re.I):
        return 2
    return 3


def _split_comma_outside_parens(text: str) -> list[str]:
    """Split on ',' or ';' except when nested inside parentheses like 'K-Map (2,3,4 Variable)'."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        if ch in (",", ";") and depth == 0:
            item = "".join(buf).strip(" .;-")
            if 2 <= len(item) <= 95:
                parts.append(item)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip(" .;-")
    if 2 <= len(tail) <= 95:
        parts.append(tail)
    return parts


def _split_inline_topics(line: str) -> list[str]:
    """Split a dense syllabus paragraph separated by semicolons/commas into clean topics."""
    if ";" in line:
        parts = [p.strip(" .;-•") for p in line.split(";")]
    elif line.count(",") >= 3:
        parts = [p.strip(" .;-•") for p in line.split(",")]
    else:
        return [line.strip(" .;-•")]
    return [p for p in parts if len(p) >= 3 and len(p) <= 140]


UNIT_NUMBERED_RE = re.compile(r"^(\d+\.\d+(?:\.\d+)?)\s+(.+)$")
SELF_LEARNING_RE = re.compile(r"^(?:#\s*)?self[- ]?learning(?:\s+topic)?\s*[:\-–]?\s*(.+)$", re.I)
NOISE_LINE_RE = re.compile(
    r"^(?:somaiya vidyavihar|k\s*j\s*somaiya|svu-kjsse|foet dated|ac dated|fy\s*b\.?\s*tech|"
    r"module\s*no\.?\b|unit\s*no\.?\b|sr\.?\s*no\.?\b|details\s*\||contents\s*\||"
    r"hrs\.?$|hours$|credits?\s*assigned|teaching scheme|examination scheme|"
    r"total\s*\d*$|page\s*\d+$|\d+/\d+$|note\s*:.*|students should prepare.*)$",
    re.I,
)
STOP_SECTION_RE = re.compile(
    r"^(?:textbooks?|references?|recommended books?|suggested readings?|laboratory outcomes?)\b",
    re.I,
)
SKIP_SECTION_RE = re.compile(
    r"^(?:course prerequisites?|course objectives?|course outcomes?|grading|evaluation)\b",
    re.I,
)


def _extract_hrs_co(text: str) -> tuple[str, str]:
    """Strip trailing '09 CO1' / '10 hrs CO2' from a module title and return (clean_title, desc)."""
    t = text.strip(" :-–—|")
    hrs = ""
    co = ""
    m_co = re.search(r"\b(CO\s*\d+)\b\s*$", t, re.I)
    if m_co:
        co = re.sub(r"\s+", "", m_co.group(1)).upper()
        t = t[: m_co.start()].strip(" :-–—|,·")
    m_hrs = re.search(r"\b(\d{1,2})\s*(?:hrs?\.?|hours?)?\s*$", t, re.I)
    if m_hrs and len(t[: m_hrs.start()].strip()) >= 3:
        hrs_val = int(m_hrs.group(1))
        if 1 <= hrs_val <= 60:
            hrs = f"{hrs_val} Hrs"
            t = t[: m_hrs.start()].strip(" :-–—|,·")
    desc = " · ".join(p for p in (hrs, co) if p)
    return t.strip(" :-–—|"), desc


def parse_syllabus_heuristic(text: str, doc_type: str = "syllabus") -> dict[str, Any]:
    """Deterministically structure extracted text into modules, topics, subtopics, Hrs/CO & prerequisites.

    Handles both classic 'Module 1: Title' layouts and Indian engineering table layouts
    with numbered units (1.1, 1.2, ...), '# Self-learning topic:' rows, and Hrs./CO tags.
    """
    if not text or not text.strip():
        return {"modules": [], "warnings": ["No text available to extract syllabus topics from."]}

    lines = [ln.strip() for ln in text.splitlines()]
    modules: list[dict[str, Any]] = []
    current_module: dict[str, Any] | None = None
    last_topic: dict[str, Any] | None = None
    warnings: list[str] = []
    in_ignored_section = False
    evidence = "pyq" if doc_type == "pyq" else ("official" if doc_type in ("syllabus", "academic_calendar", "exam_timetable") else "estimated")

    def ensure_module(title: str, number: int, description: str = "") -> dict[str, Any]:
        nonlocal current_module, last_topic, in_ignored_section
        in_ignored_section = False
        last_topic = None
        clean_t, auto_desc = _extract_hrs_co(title)
        mod = {
            "module_number": number,
            "title": clean_t or f"Module {number}",
            "description": description or auto_desc,
            "topics": [],
        }
        modules.append(mod)
        current_module = mod
        return mod

    def append_structured_topic(
        mod: dict[str, Any],
        title: str,
        subtopics: list[str] | None = None,
        notes: str = "",
        unit_prefix: str = "",
    ) -> dict[str, Any] | None:
        nonlocal last_topic
        before = len(mod["topics"])
        display = f"{unit_prefix} {title}".strip() if unit_prefix else title
        _append_topic(mod, display, evidence, subtopics=subtopics)
        if len(mod["topics"]) > before:
            t = mod["topics"][-1]
            if notes:
                t["notes"] = notes
            last_topic = t
            return t
        return None

    for raw_line in lines:
        if not raw_line or raw_line.startswith("--- Page ") or raw_line.startswith("--- Slide "):
            continue
        if NOISE_LINE_RE.match(raw_line):
            continue
        if STOP_SECTION_RE.match(raw_line):
            in_ignored_section = True
            current_module = None
            last_topic = None
            continue
        if SKIP_SECTION_RE.match(raw_line):
            in_ignored_section = True
            continue

        # Classic "Module 1: Title" / "Unit II - Title" header
        hm = MODULE_HEADER_RE.match(raw_line)
        if hm:
            raw_num, raw_title = hm.group(1), hm.group(2)
            if raw_num.isdigit():
                mnum = int(raw_num)
            else:
                roman_map = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}
                mnum = roman_map.get(raw_num.upper(), len(modules) + 1)
            if raw_title and (":" in raw_title or ";" in raw_title) and not re.search(r"\bCO\s*\d+\b", raw_title, re.I):
                head, rest = re.split(r"[:;]", raw_title, maxsplit=1)
                mod = ensure_module(head.strip(), mnum)
                for chunk in _split_inline_topics(rest):
                    append_structured_topic(mod, chunk)
            else:
                ensure_module(raw_title.strip() or f"Module {mnum}", mnum)
            continue

        if in_ignored_section:
            continue

        # Self-learning row ('# Self-learning topic: Quine-McCluskey method')
        sm = SELF_LEARNING_RE.match(raw_line)
        if sm and current_module is not None:
            sl_body = sm.group(1).strip(" .:-")
            if ":" in sl_body:
                head, tail = sl_body.split(":", 1)
                subs = [s.strip(" .;-") for s in re.split(r"[,;]", tail) if 2 <= len(s.strip(" .;-")) <= 90]
                append_structured_topic(
                    current_module,
                    f"# Self-learning: {head.strip()}",
                    subtopics=subs,
                    notes="Self-learning topic (#) — assessment may be included in laboratory.",
                )
            else:
                append_structured_topic(
                    current_module,
                    f"# Self-learning: {sl_body}",
                    subtopics=["Self-learning topic (#)"],
                    notes="Self-learning topic (#) — assessment may be included in laboratory.",
                )
            continue

        # Numbered unit row ('1.1 Number Systems and Conversions: Binary, Octal...')
        um = UNIT_NUMBERED_RE.match(raw_line)
        if um:
            unit_no, body = um.group(1), um.group(2).strip()
            major_num = int(unit_no.split(".")[0])
            if current_module is None or (current_module["module_number"] != major_num and major_num == len(modules) + 1):
                ensure_module(f"Module {major_num}", major_num)
            if ":" in body and len(body.split(":", 1)[0]) < 75:
                head, tail = body.split(":", 1)
                subs = _split_comma_outside_parens(tail)
                append_structured_topic(current_module, head.strip(" .-"), subtopics=subs, unit_prefix=unit_no)
            else:
                append_structured_topic(current_module, body, unit_prefix=unit_no)
            continue

        if current_module is None:
            if len(modules) == 0 and 5 <= len(raw_line) <= 180:
                ensure_module("General / Extracted Topics", 1)
            else:
                continue

        # Detect bullet item
        bm = TOPIC_BULLET_RE.match(raw_line)
        if bm:
            candidate = bm.group(1).strip()
            if len(candidate) < 4 or len(candidate) > 360:
                continue
            if ":" in candidate and len(candidate.split(":", 1)[0]) < 65:
                head, tail = candidate.split(":", 1)
                subs = [s.strip(" .;-") for s in re.split(r"[,;]", tail) if 2 <= len(s.strip(" .;-")) <= 90]
                append_structured_topic(current_module, head.strip(" .-"), subtopics=subs)
            else:
                for chunk in _split_inline_topics(candidate):
                    append_structured_topic(current_module, chunk)
            continue

        # Continuation line inside a numbered unit / previous topic (avoid fragmenting wrapped PDF lines!)
        if last_topic is not None and (raw_line[0].islower() or "," in raw_line or raw_line.endswith(",")):
            extra_subs = [s.strip(" .;-") for s in re.split(r"[,;]", raw_line) if 2 <= len(s.strip(" .;-")) <= 90]
            if extra_subs:
                merged = list(last_topic.get("subtopics") or [])
                for es in extra_subs:
                    if es not in merged and len(merged) < 12:
                        merged.append(es)
                last_topic["subtopics"] = merged
                last_topic["estimated_minutes"] = estimate_topic_minutes(last_topic["topic_type"], len(merged))
            continue

        candidate = raw_line
        if len(candidate) < 4 or len(candidate) > 360:
            continue
        if re.match(r"^(hours?|credits?|lectures?|note:|marks?:)\s*\d*", candidate, re.I) and len(candidate) < 25:
            continue
        if ":" in candidate and len(candidate.split(":", 1)[0]) < 65:
            head, tail = candidate.split(":", 1)
            subs = [s.strip(" .;-") for s in re.split(r"[,;]", tail) if 2 <= len(s.strip(" .;-")) <= 90]
            append_structured_topic(current_module, head.strip(" .-"), subtopics=subs)
        else:
            for chunk in _split_inline_topics(candidate):
                append_structured_topic(current_module, chunk)

    # Drop noise/header prefixes once real numbered modules exist
    if any(m["title"] != "General / Extracted Topics" for m in modules):
        modules = [m for m in modules if m["title"] != "General / Extracted Topics"]

    # Deduplicate empty modules & link sequential prerequisites inside each module
    modules = [m for m in modules if m["topics"]]
    for idx, m in enumerate(modules, 1):
        if not m["module_number"]:
            m["module_number"] = idx
        seen: set[str] = set()
        unique_topics = []
        for t in m["topics"]:
            key = t["title"].lower().strip()
            if key not in seen:
                seen.add(key)
                unique_topics.append(t)
        m["topics"] = unique_topics[:25]
        for ti, t in enumerate(m["topics"]):
            t["recommended_order"] = ti + 1
            if ti > 0 and t["topic_type"] in ("derivation", "numerical", "programming", "practical"):
                t["prerequisite_title"] = m["topics"][ti - 1]["title"]
            else:
                t["prerequisite_title"] = None

    if not modules:
        warnings.append(
            "Could not automatically identify structured Module/Unit headings. "
            "Add GEMINI_API_KEY in Vercel Environment Variables for accurate table/photo AI extraction, or add modules manually."
        )

    return {"modules": modules, "warnings": warnings}


def _append_topic(
    mod: dict[str, Any],
    title: str,
    evidence: str,
    subtopics: list[str] | None = None,
) -> None:
    clean_title = re.sub(r"\s+", " ", title).strip(" .;-•:")
    if len(clean_title) < 3 or len(clean_title) > 150:
        return
    subs = subtopics or []
    t_type = classify_topic_type(clean_title, " ".join(subs))
    mod["topics"].append(
        {
            "title": clean_title,
            "subtopics": subs[:12],
            "topic_type": t_type,
            "estimated_minutes": estimate_topic_minutes(t_type, len(subs)),
            "difficulty": estimate_topic_difficulty(clean_title, t_type),
            "weightage_source": evidence,
            "weightage_score": 1.25 if evidence == "pyq" else 1.0,
            "prerequisite_title": None,
        }
    )


def detect_subject_meta(text: str, filename: str = "") -> dict[str, Any]:
    """Best-effort subject name & course code detection from syllabus text or filename."""
    detected_name = ""
    detected_code = ""
    # Look for explicit "Subject: ..." / "Course Name: ..." / "Course Title: ..." lines
    for line in (text or "").splitlines()[:40]:
        ln = line.strip()
        if not ln or ln.startswith("---"):
            continue
        cm = re.search(r"\b(?:course\s*code|subject\s*code|code)\s*[:\-]\s*([A-Z]{2,5}[\s\-]?\d{2,4}[A-Z]?)\b", ln, re.I)
        if cm and not detected_code:
            detected_code = re.sub(r"\s+", "", cm.group(1)).upper()
        nm = re.match(r"^(?:subject(?:\s+name)?|course(?:\s+name|\s+title)?)\s*[:\-]\s*(.+)$", ln, re.I)
        if nm and not detected_name:
            cand = nm.group(1).strip(" .;-|")
            code_inline = re.search(r"\(([A-Z]{2,5}[\s\-]?\d{2,4}[A-Z]?)\)", cand)
            if code_inline and not detected_code:
                detected_code = re.sub(r"\s+", "", code_inline.group(1)).upper()
                cand = cand.replace(code_inline.group(0), "").strip(" .;-|")
            if 3 <= len(cand) <= 80:
                detected_name = cand
        if not detected_code:
            c2 = re.match(r"^([A-Z]{2,5}\d{3,4})\s*[:\-–]\s*(.+)$", ln)
            if c2:
                detected_code = c2.group(1).upper()
                if not detected_name and 3 <= len(c2.group(2).strip()) <= 80:
                    detected_name = c2.group(2).strip(" .;-|")

    # Fallback: clean filename (e.g. "MA201_Engineering_Mathematics_Syllabus.pdf")
    if not detected_name and filename:
        stem = Path(filename).stem
        if not detected_code:
            cf = re.search(r"\b([A-Z]{2,5}\d{3,4})\b", stem, re.I)
            if cf:
                detected_code = cf.group(1).upper()
                stem = stem.replace(cf.group(0), " ")
        stem = re.sub(r"[_\-]+", " ", stem)
        stem = re.sub(r"\b(syllabus|notes|pyq|important|questions|final|updated|pdf|doc|rev|20\d{2}|sem\s*\d+)\b", " ", stem, flags=re.I)
        stem = re.sub(r"\s+", " ", stem).strip(" .-_")
        if 3 <= len(stem) <= 80:
            detected_name = stem.title()

    return {"name": detected_name, "code": detected_code}


def chunk_text(text: str, max_chars: int = 750, overlap: int = 120) -> list[dict[str, str]]:
    """Split extracted document text into overlapping chunks for grounded mentor retrieval."""
    if not text or not text.strip():
        return []
    chunks: list[dict[str, str]] = []
    # Split on page/slide markers first
    sections = re.split(r"(--- (?:Page|Slide|Section|Document|Image)[^-\n]*---)", text)
    current_label = "Document"
    for seg in sections:
        seg = seg.strip()
        if not seg:
            continue
        m = re.match(r"^---\s*(.+?)\s*---$", seg)
        if m:
            current_label = m.group(1)
            continue
        pos = 0
        while pos < len(seg):
            end = min(len(seg), pos + max_chars)
            piece = seg[pos:end].strip()
            if len(piece) >= 20:
                chunks.append({"page_label": current_label, "content": piece})
            if end >= len(seg):
                break
            pos = max(pos + 1, end - overlap)
    return chunks[:200]
