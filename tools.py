import hashlib
import json
import re
from urllib.parse import unquote, urlparse

import httpx

from config import FILE_FORMATS, OUTPUT_DIR, STATE_FILE


def _load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"downloaded": {}, "counts": {}}


def _save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def _sanitize(name: str) -> str:
    name = unquote(name).strip().replace(" ", "_")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    return name[:120] or "file"


def _ext_from_url(url: str) -> str | None:
    path = urlparse(url).path
    if "." not in path:
        return None
    ext = path.rsplit(".", 1)[-1].lower()
    return ext if ext in FILE_FORMATS else None


def _ext_from_content_type(ct: str | None) -> str | None:
    if not ct:
        return None
    ct = ct.split(";", 1)[0].strip().lower()
    mapping = {
        "application/pdf": "pdf",
        "application/msword": "doc",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        "application/vnd.ms-powerpoint": "ppt",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
        "application/vnd.ms-excel": "xls",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
        "text/csv": "csv",
        "text/plain": "txt",
        "text/markdown": "md",
        "text/html": "html",
        "application/x-tex": "tex",
        "application/x-ipynb+json": "ipynb",
        "application/zip": "zip",
        "text/x-python": "py",
    }
    return mapping.get(ct)


async def download_file(args: dict) -> str:
    url = args["url"].strip()
    grade_level = args["grade_level"].strip()
    subject = _sanitize(args["subject"])
    assignment_type = _sanitize(args["assignment_type"])
    file_format = args["file_format"].strip().lower().lstrip(".")
    title = _sanitize(args.get("title") or "untitled")
    source_page = args.get("source_page", "").strip()
    notes = args.get("notes", "")

    if file_format not in FILE_FORMATS:
        return f"rejected: unsupported format '{file_format}'"

    state = _load_state()
    if url in state["downloaded"]:
        return f"skipped: already downloaded {url}"

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 AssignmentScraper/1.0"})
            resp.raise_for_status()
            body = resp.content
    except Exception as e:
        return f"error: fetch failed {url}: {e!s}"

    detected = _ext_from_content_type(resp.headers.get("content-type")) or _ext_from_url(url)
    if detected and detected != file_format:
        file_format = detected
    if file_format not in FILE_FORMATS:
        return f"rejected: could not verify format for {url}"

    digest = hashlib.sha256(body).hexdigest()[:16]
    for meta in state["downloaded"].values():
        if meta.get("sha256_16") == digest:
            return f"skipped: duplicate of {meta['path']}"

    folder = OUTPUT_DIR / grade_level / subject
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"{assignment_type}__{title}__{digest}.{file_format}"
    path = folder / filename
    path.write_bytes(body)

    state["downloaded"][url] = {
        "path": str(path.relative_to(OUTPUT_DIR.parent)),
        "sha256_16": digest,
        "grade_level": grade_level,
        "subject": subject,
        "assignment_type": assignment_type,
        "file_format": file_format,
        "title": title,
        "source_page": source_page,
        "notes": notes,
        "bytes": len(body),
    }
    state["counts"].setdefault(grade_level, {})
    state["counts"][grade_level][file_format] = state["counts"][grade_level].get(file_format, 0) + 1
    _save_state(state)

    return f"saved: {path} ({len(body)} bytes, format={file_format})"


async def list_progress(args: dict) -> str:
    state = _load_state()
    level = args.get("grade_level", "").strip()
    if level:
        counts = state["counts"].get(level, {})
        total = sum(counts.values())
        return f"{level}: total={total}, by_format={counts}"
    return json.dumps(state["counts"], indent=2)


LOCAL_TOOLS = {
    "download_file": {
        "fn": download_file,
        "schema": {
            "type": "function",
            "function": {
                "name": "download_file",
                "description": (
                    "Download an assignment file by URL into the organized assignments folder. "
                    "Use ONLY after visually confirming on a source page that the URL points to a "
                    "real assignment artifact (problem set, worksheet, essay prompt, lab, exam, "
                    "project brief, etc.). Deduplicates by content hash."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Direct URL to the assignment file."},
                        "grade_level": {"type": "string", "description": "e.g. grade-10, college-year-2-sophomore"},
                        "subject": {"type": "string", "description": "e.g. algebra-2, biology, intro-cs"},
                        "assignment_type": {
                            "type": "string",
                            "description": "problem-set, essay-prompt, lab-report, worksheet, project-brief, exam-or-midterm, reading-response, coding-assignment, case-study, research-paper-prompt",
                        },
                        "file_format": {
                            "type": "string",
                            "description": "pdf, docx, doc, pptx, ppt, xlsx, csv, txt, md, html, tex, ipynb, py, zip",
                        },
                        "title": {"type": "string", "description": "Short human title for the file."},
                        "source_page": {"type": "string", "description": "URL of the page where you found the link."},
                        "notes": {"type": "string", "description": "Optional notes."},
                    },
                    "required": [
                        "url",
                        "grade_level",
                        "subject",
                        "assignment_type",
                        "file_format",
                        "title",
                        "source_page",
                    ],
                },
            },
        },
    },
    "list_progress": {
        "fn": list_progress,
        "schema": {
            "type": "function",
            "function": {
                "name": "list_progress",
                "description": (
                    "Report how many assignments have been downloaded per grade level and per "
                    "file format. Call this before planning your next search so you prioritize "
                    "under-represented formats and types."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "grade_level": {"type": "string", "description": "Grade level to filter by, or empty for all."}
                    },
                    "required": [],
                },
            },
        },
    },
}
