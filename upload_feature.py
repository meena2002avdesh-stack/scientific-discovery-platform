#!/usr/bin/env python3
"""Real upload feature for the Unified AI Scientific Discovery Platform.

Path B on the Home screen: a user uploads their own file - PDF, DOCX,
PPTX, TXT, MD, CSV, XLSX, JSON, JPG or PNG (maximum 200 MB, decided by
the platform owner on 29 December 2026, replacing the earlier 100 MB
limit; all common formats added on 28 December 2026 at his instruction
that everything should work. Large files may still stall on Streamlit
Cloud: a 73.1 MB PPTX did not finish in 14 minutes on Wi-Fi in the
first-user live test, so 200 MB is the accepted limit, not a reliability
promise. A robust direct-to-storage upload route is still pending.)
and the platform reads it locally, shows its SHA-256 hash, and gives
evidence lines (documents) or basic statistics (datasets), every note with
a confidence label and an honest "what was left out" section.

Honest limits, stated in the UI as well:
- Notes are extractive: sentences taken from the document itself.
  Confidence is Partial at best. Nothing is verified against outside
  sources, and no claim is labelled Verified from an upload alone.
- PDF text extraction uses pypdf when installed, otherwise a small
  standard-library extractor. Scanned/image PDFs, encrypted PDFs and
  some complex encodings will yield little or no text; the UI says so
  instead of inventing notes.
- DOCX and PPTX are read with standard-library zip + XML parsing
  (paragraph / slide text only; images, charts and formatting inside
  them are left out and the UI says so). Images (JPG/PNG) are shown
  with size, dimensions and hash; text inside an image is NOT read -
  OCR is not included and no OCR claim is made.
- Uploads are recorded in a local uploads log (uploads/uploads_log.jsonl
  next to this file) with hash, date and size. The test log and Failure
  Memory are never written by this feature. On Streamlit Cloud the
  local disk is temporary, so the log does not survive a restart there.

Only the Python standard library is required. pypdf is optional and
improves PDF extraction when present.
"""
import csv
import hashlib
import io
import json
import os
import re
import statistics
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timezone
from xml.etree import ElementTree

MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB, owner's decision 29 Dec 2026
# Large-file safety limits (29 Dec 2026, after a 73 MB PPTX upload):
# slide text is read, media parts are never decompressed, and extracted
# text is capped so one huge file cannot hang the page on every rerun.
MAX_SLIDES_READ = 500
MAX_SLIDE_XML_BYTES = 8 * 1024 * 1024
MAX_EXTRACTED_CHARS = 1_500_000
MAX_STORED_COPY_BYTES = 20 * 1024 * 1024  # bigger uploads: log only, no copy
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt", ".md", ".csv",
                      ".xlsx", ".json", ".jpg", ".jpeg", ".png"}
BASE = os.path.dirname(os.path.abspath(__file__))
UPLOADS_DIR = os.path.join(BASE, "uploads")
UPLOADS_LOG = os.path.join(UPLOADS_DIR, "uploads_log.jsonl")


class UploadRefused(Exception):
    """Raised with a clear user-facing message when an upload is refused."""


def human_size(nbytes):
    size = float(nbytes)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "bytes" else f"{int(size)} bytes"
        size /= 1024
    return f"{size:.1f} GB"


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def check_upload(name, data):
    """Validate an upload. Returns (extension, size). Raises UploadRefused."""
    ext = os.path.splitext(name or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadRefused(
            f"File type '{ext or 'unknown'}' is not accepted. "
            "Please upload a PDF, DOCX, PPTX, TXT, MD, CSV, XLSX, JSON, "
            "JPG or PNG file.")
    size = len(data)
    if size == 0:
        raise UploadRefused("The file is empty (0 bytes). Nothing was read.")
    if size > MAX_UPLOAD_BYTES:
        raise UploadRefused(
            f"This file is {human_size(size)} ({size:,} bytes). The maximum upload size is "
            f"200 MB. Please upload a smaller file, or split it into parts "
            f"under 200 MB. Nothing was read or stored.")
    return ext, size


def record_upload(name, data, ext, summary, log_path=UPLOADS_LOG,
                  save_file=True, digest=None):
    """Append one entry to the local uploads log and keep a local copy.

    Never writes to the test log or Failure Memory. Returns the entry.
    """
    # Reuse the hash from analyse_upload when given: hashing a large
    # file twice is wasted time.
    if digest is None:
        digest = sha256_hex(data)
    entry = {
        "uploaded_at_utc": datetime.now(timezone.utc).isoformat(),
        "file_name": os.path.basename(name or "upload"),
        "extension": ext,
        "size_bytes": len(data),
        "sha256": digest,
        "summary": summary,
        "confidence": "Partial",
        "note": "Local uploads log only. Not a test record; "
                "Failure Memory and the test log are not written here.",
    }
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    if save_file and len(data) > MAX_STORED_COPY_BYTES:
        # A second full copy of a very large file on temporary cloud
        # disk is slow and wasteful; the log entry (hash/size) is kept.
        entry["stored_as"] = None
        entry["note"] += (" File copy not stored because the file is "
                          "larger than 20 MB.")
        save_file = False
    if save_file:
        files_dir = os.path.join(os.path.dirname(log_path), "files")
        os.makedirs(files_dir, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", entry["file_name"])
        stored = os.path.join(files_dir, f"{digest[:12]}_{safe_name}")
        if not os.path.exists(stored):
            with open(stored, "wb") as fh:
                fh.write(data)
        entry["stored_as"] = os.path.basename(stored)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


# --------------------------------------------------------------------------
# Document text extraction (PDF / TXT) and evidence lines
# --------------------------------------------------------------------------

def _pdf_unescape(text):
    text = text.replace("\\n", "\n").replace("\\r", "\n")
    text = text.replace("\\t", " ").replace("\\(", "(").replace("\\)", ")")
    text = text.replace("\\\\", "\\")
    return re.sub(r"\\[0-7]{1,3}",
                  lambda m: chr(int(m.group(0)[1:], 8)), text)


def _extract_pdf_stdlib(data):
    """Small standard-library PDF text extractor (fallback).

    Handles FlateDecode streams and Tj/TJ text operators, which covers
    many simple text PDFs. It is not a full PDF parser.
    """
    page_count = len(re.findall(rb"/Type\s*/Page[^s]", data))
    if page_count == 0:
        m = re.search(rb"/Count\s+(\d+)", data)
        page_count = int(m.group(1)) if m else 0
    chunks = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = match.group(1)
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            content = raw
        for tj in re.finditer(rb"\((?:[^()\\]|\\.)*\)\s*Tj", content):
            inner = tj.group(0)[1:tj.group(0).rindex(b")")]
            chunks.append(_pdf_unescape(inner.decode("latin-1", "replace")))
        for tj in re.finditer(rb"\[(.*?)\]\s*TJ", content, re.S):
            parts = re.findall(rb"\((?:[^()\\]|\\.)*\)", tj.group(1))
            text = "".join(
                _pdf_unescape(p[1:-1].decode("latin-1", "replace"))
                for p in parts)
            if text.strip():
                chunks.append(text)
        chunks.append("\n")
    text = "\n".join(c for c in chunks if c.strip())
    return text, page_count


def extract_pdf(data):
    """Return (text, page_count, method). Never invents text."""
    try:
        from pypdf import PdfReader  # optional, improves extraction
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                return "", len(reader.pages), "pypdf (encrypted)"
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                pages.append("")
        return "\n".join(pages), len(reader.pages), "pypdf"
    except ImportError:
        text, pages = _extract_pdf_stdlib(data)
        return text, pages, "built-in extractor (install pypdf for better PDF reading)"
    except Exception:
        text, pages = _extract_pdf_stdlib(data)
        return text, pages, "built-in extractor (pypdf could not read this file)"


_STOPWORDS = set(
    "the a an and or of to in is are was were for on with as by at from "
    "this that it be has have had not but can will would should may "
    "hai hain ka ki ke mein se aur par bhi ye wo".split())


def evidence_lines(text, max_notes=8):
    """Extractive evidence lines: the document's own key sentences.

    Returns (notes, left_out) where each note is a dict with text and a
    confidence label. Confidence is Partial: the sentence is really in
    the document, but it is not checked against outside sources.
    """
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned)
                 if 40 <= len(s.strip()) <= 400]
    if not sentences:
        return [], ("No readable sentences were extracted, so no notes "
                    "were made. Nothing was invented.")
    words = Counter(w for w in re.findall(r"[a-z]{3,}", cleaned.lower())
                    if w not in _STOPWORDS)
    top_words = {w for w, _ in words.most_common(30)}

    def score(sentence):
        low = sentence.lower()
        value = sum(1 for w in top_words if w in low)
        if re.search(r"\d", sentence):
            value += 2  # numbers, dates and quantities matter as evidence
        if re.search(r"\b(must|should|required|important|maximum|minimum|"
                     r"limit|rate|percent|%)\b", low):
            value += 1
        return value

    ranked = sorted(range(len(sentences)),
                    key=lambda i: (-score(sentences[i]), i))
    chosen = sorted(ranked[:max_notes])  # keep document order
    notes = [{
        "text": sentences[i],
        "confidence": "Partial",
        "reason": "Sentence taken directly from your document; "
                  "not checked against outside sources.",
    } for i in chosen]
    left_out = (
        f"{len(sentences) - len(notes)} of {len(sentences)} extracted "
        "sentences were left out of these evidence lines. Tables, images, "
        "footnotes and scanned pages are not included. Always check the "
        "original document before relying on a note.")
    return notes, left_out



# --------------------------------------------------------------------------
# DOCX / PPTX / MD text extraction (standard library zip + XML)
# --------------------------------------------------------------------------

def _xml_texts(root, local_name):
    """All text nodes with the given local tag name, in document order."""
    return [el.text or "" for el in root.iter()
            if el.tag.rsplit("}", 1)[-1] == local_name]


def extract_docx(data):
    """Return (text, paragraph_count). Paragraph text only."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise UploadRefused(
                    "This DOCX file has no readable document part. "
                    "Nothing was read.")
            root = ElementTree.fromstring(zf.read("word/document.xml"))
    except UploadRefused:
        raise
    except Exception:
        raise UploadRefused(
            "This file is not a readable DOCX file. Nothing was read.")
    paragraphs = []
    for para in root.iter():
        if para.tag.rsplit("}", 1)[-1] != "p":
            continue
        text = "".join(_xml_texts(para, "t")).strip()
        if text:
            paragraphs.append(text)
    return paragraphs


def extract_pptx_detailed(data):
    """Return (slide_texts, info). Media parts are never decompressed,
    so an image-heavy 70 MB PPTX reads only its small slide XML parts.
    Broken/oversized slides are skipped and counted, not fatal, unless
    no slide at all can be read."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = {i.filename: i for i in zf.infolist()}
            names = [n for n in infos
                     if re.match(r"ppt/slides/slide\d+\.xml$", n)]
            if not names:
                raise UploadRefused(
                    "No slides were found in this PPTX file. "
                    "Nothing was read.")
            names.sort(key=lambda n: int(re.search(r"(\d+)", n).group(1)))
            media_count = sum(1 for n in infos
                              if n.startswith("ppt/media/"))
            slides, skipped, chars = [], 0, 0
            for name in names[:MAX_SLIDES_READ]:
                if infos[name].file_size > MAX_SLIDE_XML_BYTES:
                    # Very large slide (huge table/text): pull text
                    # nodes with a light scan instead of building a
                    # big XML tree, capped by MAX_EXTRACTED_CHARS.
                    try:
                        raw = zf.read(name)[:32 * 1024 * 1024]
                        pieces = [p.decode("utf-8", "replace").strip()
                                  for p in re.findall(
                                      rb"<a:t[^>]*>([^<]*)</a:t>", raw)]
                        text = " ".join(p for p in pieces if p)
                    except Exception:
                        text = ""
                    if not text:
                        skipped += 1
                        slides.append("")
                        continue
                    if chars + len(text) > MAX_EXTRACTED_CHARS:
                        text = text[:max(0, MAX_EXTRACTED_CHARS - chars)]
                    chars += len(text)
                    slides.append(text)
                    if chars >= MAX_EXTRACTED_CHARS:
                        break
                    continue
                try:
                    root = ElementTree.fromstring(zf.read(name))
                except Exception:
                    # ParseError, unsupported compression, encrypted
                    # part, etc.: skip this slide honestly.
                    skipped += 1
                    slides.append("")
                    continue
                pieces = [t.strip() for t in _xml_texts(root, "t")
                          if t.strip()]
                text = " ".join(pieces)
                if chars + len(text) > MAX_EXTRACTED_CHARS:
                    text = text[:max(0, MAX_EXTRACTED_CHARS - chars)]
                chars += len(text)
                slides.append(text)
                if chars >= MAX_EXTRACTED_CHARS:
                    break
            info = {
                "slides_total": len(names),
                "slides_read": len(slides),
                "slides_skipped": skipped,
                "media_count": media_count,
                "text_truncated": chars >= MAX_EXTRACTED_CHARS,
            }
            if skipped and not any(slides):
                raise UploadRefused(
                    "No slide text could be read from this PPTX file "
                    f"({skipped} slide(s) were broken, encrypted or too "
                    "large to read). Nothing was invented. Please try "
                    "saving the presentation again, or upload a PDF "
                    "export of it.")
            return slides, info
    except UploadRefused:
        raise
    except Exception:
        raise UploadRefused(
            "This file is not a readable PPTX file. Nothing was read. "
            "Please check the file, or upload a PDF export of it.")


def extract_pptx(data):
    """Return list of slide texts (one string per slide)."""
    return extract_pptx_detailed(data)[0]


def _paragraphs_to_text(paragraphs):
    """Join paragraphs so each can become a note sentence."""
    parts = []
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if para[-1] not in ".!?":
            para += "."
        parts.append(para)
    return " ".join(parts)


def _clean_markdown(text):
    """Light Markdown cleanup so notes read as plain sentences."""
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s{0,3}#{1,6}\s*", "", line)
        line = re.sub(r"^\s*[-*+]\s+", "", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        if line.strip():
            lines.append(line.strip())
    return lines



DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"\'<>\])}]+")

def detect_dois(text):
    """DOIs found in the document text. Detection only, not verification."""
    seen=[]
    for m in DOI_RE.findall(text or ""):
        doi=m.rstrip(".,;:)")
        if doi not in seen: seen.append(doi)
    return seen[:20]

GAP_WORDS=("unknown","limitation","future work","further research","research gap",
           "not studied","remains unclear","no data","not known","open question")

def gap_signals(text, max_signals=5):
    """Sentences signalling a research gap. Signals only, human review."""
    out=[]
    for sent in re.split(r"(?<=[.!?])\s+", (text or "").replace("\n"," ")):
        low=sent.lower()
        if any(w in low for w in GAP_WORDS) and 30 < len(sent) < 400:
            out.append({"text":sent.strip(),"confidence":"Partial",
                        "reason":"Gap signal from your document; human review needed."})
        if len(out)>=max_signals: break
    return out

def analyse_document(name, data, ext):
    pages = slides = paragraphs = headings = None
    extra_left_out = ""
    if ext == ".pdf":
        text, pages, method = extract_pdf(data)
    elif ext == ".docx":
        paras = extract_docx(data)
        paragraphs = len(paras)
        text = _paragraphs_to_text(paras)
        method = "built-in DOCX reader (paragraph text)"
        extra_left_out = ("Images, charts, headers, footers and "
                          "formatting inside the DOCX were left out. ")
    elif ext == ".pptx":
        slide_texts, pptx_info = extract_pptx_detailed(data)
        slides = pptx_info["slides_total"]
        text = _paragraphs_to_text([t for t in slide_texts if t])
        method = "built-in PPTX reader (slide text)"
        extra_left_out = (
            f"{pptx_info['media_count']} image/media part(s), charts, "
            "animations and speaker notes inside the PPTX were left "
            "out; text inside images is not read (no OCR). ")
        if pptx_info["slides_read"] < slides:
            extra_left_out += (
                f"Only the first {pptx_info['slides_read']} of {slides} "
                "slides were read. ")
        if pptx_info["slides_skipped"]:
            extra_left_out += (
                f"{pptx_info['slides_skipped']} slide(s) could not be "
                "read and were skipped. ")
        if pptx_info["text_truncated"]:
            extra_left_out += ("Slide text was very large and was "
                               "capped for reading. ")
    elif ext == ".md":
        raw = data.decode("utf-8", "replace")
        headings = len(re.findall(r"^\s{0,3}#{1,6}\s", raw, re.M))
        text = _paragraphs_to_text(_clean_markdown(raw))
        method = "Markdown text"
    else:
        text = data.decode("utf-8", "replace")
        method = "plain text"
    if len(text) > MAX_EXTRACTED_CHARS:
        text = text[:MAX_EXTRACTED_CHARS]
        extra_left_out += ("Extracted text was very large and only the "
                           "first part was read. ")
    notes, left_out = evidence_lines(text)
    word_count = len(re.findall(r"\S+", text))
    if pages:
        lead = f"{pages} pages, "
    elif slides is not None:
        lead = f"{slides} slides, "
    elif paragraphs is not None:
        lead = f"{paragraphs} paragraphs, "
    else:
        lead = ""
    return {
        "kind": "document",
        "pages": pages,
        "slides": slides,
        "paragraphs": paragraphs,
        "headings": headings,
        "method": method,
        "characters_extracted": len(text),
        "words_extracted": word_count,
        "notes": notes,
        "dois": detect_dois(text),
        "gap_signals": gap_signals(text),
        "left_out": extra_left_out + left_out,
        "confidence": "Partial" if notes else "Unverified",
        "summary": lead
                   + f"{word_count} words extracted, {len(notes)} evidence lines",
    }


# --------------------------------------------------------------------------
# Image (JPG/PNG) and JSON structure
# --------------------------------------------------------------------------

def image_dimensions(data, ext):
    """Return (width, height, format) from the file header, or Nones."""
    if ext == ".png" and data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        return width, height, "PNG"
    if ext in (".jpg", ".jpeg") and data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                break
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):  # start of frame
                height = int.from_bytes(data[i + 5:i + 7], "big")
                width = int.from_bytes(data[i + 7:i + 9], "big")
                return width, height, "JPEG"
            length = int.from_bytes(data[i + 2:i + 4], "big")
            if length < 2:
                break
            i += 2 + length
        return None, None, "JPEG"
    return None, None, ext.lstrip(".").upper()


def analyse_image(name, data, ext):
    width, height, fmt = image_dimensions(data, ext)
    dims = f"{width} x {height} pixels" if width and height \
        else "dimensions could not be read from the header"
    return {
        "kind": "image",
        "image_format": fmt,
        "width": width,
        "height": height,
        "dimensions": dims,
        "notes": [],
        "confidence": "Partial",
        "left_out": ("Text inside this image was not read. OCR (reading "
                     "text from a photo or scan) is not available yet, so "
                     "no notes were made from the image and nothing was "
                     "invented. The file name, size, dimensions and "
                     "SHA-256 hash above are exact."),
        "summary": f"{fmt} image, {dims}",
    }


def _json_structure(value, depth=0):
    """Short honest structure lines for a parsed JSON value."""
    lines = []
    indent = "  " * depth
    if isinstance(value, dict):
        lines.append(f"{indent}object with {len(value)} key(s)")
        if depth < 2:
            for key in list(value)[:15]:
                child = value[key]
                if isinstance(child, (dict, list)):
                    lines.append(f"{indent}- {key}:")
                    lines.extend(_json_structure(child, depth + 1))
                else:
                    lines.append(f"{indent}- {key}: {type(child).__name__}")
            if len(value) > 15:
                lines.append(f"{indent}- ... and {len(value) - 15} more keys")
    elif isinstance(value, list):
        kinds = Counter(type(v).__name__ for v in value)
        kind_text = ", ".join(f"{k} x{c}" for k, c in kinds.most_common())
        lines.append(f"{indent}list with {len(value)} item(s)"
                     + (f" ({kind_text})" if kind_text else ""))
        if value and depth < 2 and isinstance(value[0], (dict, list)):
            lines.append(f"{indent}first item:")
            lines.extend(_json_structure(value[0], depth + 1))
    else:
        lines.append(f"{indent}{type(value).__name__} value")
    return lines


def analyse_json(name, data, ext):
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UploadRefused(
            f"This file is not valid JSON ({exc}). Nothing was read. "
            "Please check the file, or upload it as TXT to read it as "
            "plain text.")
    lines = _json_structure(value)
    if isinstance(value, dict):
        lead = f"JSON object, {len(value)} keys"
    elif isinstance(value, list):
        lead = f"JSON list, {len(value)} items"
    else:
        lead = "JSON value"
    return {
        "kind": "structure",
        "structure_lines": lines,
        "notes": [],
        "confidence": "Partial",
        "left_out": ("Only the structure is shown. Values were not "
                     "checked against outside sources, and this does "
                     "not prove any hypothesis."),
        "summary": lead,
    }


# --------------------------------------------------------------------------
# Dataset analysis (CSV / XLSX)
# --------------------------------------------------------------------------

def _rows_from_csv(data):
    text = data.decode("utf-8-sig", "replace")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    return [row for row in reader if any(cell.strip() for cell in row)]


def _rows_from_xlsx(data):
    """Read the first sheet of an XLSX file with the standard library."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(
                    t.text or "" for t in si.iter(
                        "{http://schemas.openxmlformats.org/"
                        "spreadsheetml/2006/main}t")))
        sheet_names = sorted(n for n in names
                             if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheet_names:
            raise UploadRefused("No worksheet was found in this XLSX file.")
        root = ElementTree.fromstring(zf.read(sheet_names[0]))
        rows = []
        for row_el in root.iter(
                "{http://schemas.openxmlformats.org/"
                "spreadsheetml/2006/main}row"):
            cells = {}
            for cell in row_el:
                ref = cell.get("r", "")
                col = re.match(r"[A-Z]+", ref)
                if not col:
                    continue
                index = 0
                for ch in col.group(0):
                    index = index * 26 + (ord(ch) - 64)
                index -= 1
                value_el = cell.find("m:v", ns)
                inline = cell.find("m:is/m:t", ns)
                if cell.get("t") == "s" and value_el is not None:
                    value = shared[int(value_el.text)] \
                        if int(value_el.text) < len(shared) else ""
                elif inline is not None:
                    value = inline.text or ""
                elif value_el is not None:
                    value = value_el.text or ""
                else:
                    value = ""
                cells[index] = value
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(width)])
        return [r for r in rows if any(str(c).strip() for c in r)], \
            len(sheet_names)


def analyse_dataset(name, data, ext):
    sheets = None
    if ext == ".xlsx":
        rows, sheets = _rows_from_xlsx(data)
    else:
        rows = _rows_from_csv(data)
    if not rows:
        raise UploadRefused("No data rows were found in this file.")
    header = [str(c).strip() or f"column_{i + 1}"
              for i, c in enumerate(rows[0])]
    body = rows[1:]
    width = len(header)
    columns = []
    for i, col_name in enumerate(header):
        values = [(r[i] if i < len(r) else "") for r in body]
        values = [str(v).strip() for v in values]
        missing = sum(1 for v in values if v == "")
        numbers = []
        for v in values:
            try:
                numbers.append(float(v.replace(",", "")))
            except ValueError:
                pass
        col = {"name": col_name, "missing": missing,
               "missing_percent": round(100 * missing / len(values), 1)
               if values else 0.0}
        if numbers and len(numbers) >= max(1, len(values) - missing) * 0.8:
            col["numeric"] = {
                "count": len(numbers),
                "min": min(numbers), "max": max(numbers),
                "mean": round(statistics.fmean(numbers), 4),
                "median": round(statistics.median(numbers), 4),
            }
        else:
            common = Counter(v for v in values if v).most_common(3)
            col["top_values"] = common
        columns.append(col)
    preview = [[str(c) for c in (r + [""] * width)[:width]]
               for r in body[:5]]
    return {
        "kind": "dataset",
        "sheets": sheets,
        "rows": len(body),
        "columns": width,
        "column_stats": columns,
        "preview_header": header,
        "preview_rows": preview,
        "confidence": "Partial",
        "left_out": ("Only the first sheet was read." if sheets and sheets > 1
                     else "Statistics describe this file only; they do not "
                          "prove any hypothesis. Check missing values and "
                          "column meanings before testing."),
        "gap_signals": [{"text": f"Column {c['name']} has {c['missing']} missing values ({c['missing_percent']}%) - check before testing.", "confidence": "Partial", "reason": "Dataset quality signal."} for c in columns if c["missing"]],
        "summary": f"{len(body)} rows, {width} columns",
    }


def analyse_upload(name, data):
    """Validate and analyse one upload. Returns a result dict."""
    ext, size = check_upload(name, data)
    if ext in (".pdf", ".docx", ".pptx", ".txt", ".md"):
        result = analyse_document(name, data, ext)
    elif ext in (".jpg", ".jpeg", ".png"):
        result = analyse_image(name, data, ext)
    elif ext == ".json":
        result = analyse_json(name, data, ext)
    else:
        result = analyse_dataset(name, data, ext)
    result.setdefault("dois", [])
    result.setdefault("gap_signals", [])
    result.update({
        "file_name": os.path.basename(name or "upload"),
        "extension": ext,
        "size_bytes": size,
        "size_human": human_size(size),
        "sha256": sha256_hex(data),
    })
    return result
