import anyio
import argparse
import asyncio
import json
import os
import re
import sys
from contextlib import AsyncExitStack
from urllib.parse import urljoin

from dotenv import load_dotenv

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from config import (
    GRADE_LEVELS,
    MAX_TURNS_PER_LEVEL,
    OUTPUT_DIR,
    TARGET_PER_LEVEL,
)
from tools import LOCAL_TOOLS


SYSTEM_PROMPT = """You are an autonomous assignment scraper. Collect REAL assignment artifacts (problem sets, essay prompts, lab reports, worksheets, project briefs, exams, case studies, coding assignments, reading responses, research paper prompts) from open-education sites.

WORKFLOW (repeat until the level's target is met):
1. `list_progress` — check what is missing for the current grade level (subjects, assignment types, file formats).
2. `browser_navigate` + `browser_snapshot` — open a listing page on a known open-education site and read its links.
3. `download_file` — for EVERY direct-file URL you can verify on the page.

RULES:
- Never fabricate URLs. Only call `download_file` on URLs that appeared verbatim in a prior tool result.
- Prefer formats: pdf, docx, ipynb, zip, tex, py. Skip plain html unless nothing else is available.
- Diversify across subjects AND assignment types — `list_progress` shows the gaps; fill them.
- Dedup is automatic (content hash). Do not second-guess duplicates — just keep downloading.
- If a page yields nothing after one snapshot, PIVOT. Do not re-snapshot the same URL.
- Close the browser (`browser_close`) when switching domains.
- Good fallback sources: ocw.mit.edu, cs50.harvard.edu, openstax.org, oyc.yale.edu, openlearn.open.ac.uk, ck12.org, commonlit.org, illustrativemathematics.org, khanacademy.org, readwritethink.org.
- ALWAYS call a tool. Never reply with plain text. Stop only when the target count is met.
"""

PLAYWRIGHT_TOOL_ALLOWLIST = {
    "browser_navigate",
    "browser_snapshot",
    "browser_click",
    "browser_close",
}

_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+")
_REL_URL_RE = re.compile(r"/url:\s*(\S+)")
_DIRECT_FILE_EXTS = (
    ".pdf", ".docx", ".doc", ".pptx", ".xlsx",
    ".csv", ".txt", ".md", ".tex", ".ipynb",
    ".py", ".zip",
)


def _harvest_urls(text: str, base: str | None) -> set[str]:
    urls: set[str] = set()
    trim = ".,;:)\"'"
    for m in _URL_RE.finditer(text):
        urls.add(m.group(0).rstrip(trim))
    if base:
        for m in _REL_URL_RE.finditer(text):
            href = m.group(1).rstrip(trim)
            if href.startswith("/"):
                urls.add(urljoin(base, href))
    return urls


def _mcp_tools_to_openai(tools) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.inputSchema or {"type": "object"},
            },
        }
        for t in tools
    ]


async def _run_tool(name: str, args: dict, session: ClientSession) -> tuple[str, bool]:
    """Dispatch to local tool or MCP tool. Returns (result_text, is_download_success)."""
    if name in LOCAL_TOOLS:
        result = await LOCAL_TOOLS[name]["fn"](args)
        return result, (name == "download_file" and result.startswith("saved:"))
    mcp_res = await session.call_tool(name, args)
    text = "\n".join(getattr(b, "text", str(b)) for b in mcp_res.content)
    return text, False


def _compress_snapshot(text: str, base: str | None) -> tuple[str, set[str]]:
    urls = _harvest_urls(text, base)
    direct = [u for u in urls if u.endswith(_DIRECT_FILE_EXTS)]
    pages = [u for u in urls if not u.endswith(_DIRECT_FILE_EXTS)]
    compressed = json.dumps({"direct_files": direct[:20], "next_pages": pages[:20]})
    return compressed, urls


def _log_assistant(text: str) -> None:
    if text and text.strip():
        snippet = text.strip().replace("\n", " ")
        print(f"[assistant] {snippet[:500]}", flush=True)


def _log_tool_call(name: str, args: dict) -> None:
    rendered = json.dumps(args, default=str)
    if len(rendered) > 200:
        rendered = rendered[:200] + "…"
    print(f"[tool:{name}] {rendered}", flush=True)


def _log_tool_result(name: str, result: str) -> None:
    snippet = (result or "").strip().replace("\n", " ")
    print(f"[result:{name}] {snippet[:300]}", flush=True)


def _trim_openai(messages, max_chars=10000):
    total = 0
    tail = []
    for m in reversed(messages):
        total += len(str(m.get("content", "")))
        if total > max_chars:
            break
        tail.append(m)
    return [messages[0]] + list(reversed(tail))


# ---------- OpenAI-compatible (Ollama / local) loop ----------

async def run_local(level: str, session: ClientSession, playwright_tools):
    from openai import AsyncOpenAI

    base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    model = os.environ.get("LOCAL_MODEL", "qwen3:8b")
    client = AsyncOpenAI(base_url=base_url, api_key="ollama")

    tools = _mcp_tools_to_openai(playwright_tools)
    tools += [meta["schema"] for meta in LOCAL_TOOLS.values()]

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Collect {TARGET_PER_LEVEL} files for {level}. Start with MIT OCW."},
    ]
    downloads = 0
    current_page: str | None = None

    for _ in range(MAX_TURNS_PER_LEVEL):
        messages = _trim_openai(messages)
        resp = await client.chat.completions.create(
            model=model,
            messages=messages,
            tools=tools,
            tool_choice="auto",
            max_tokens=512,
            temperature=0.2,
        )
        msg = resp.choices[0].message
        _log_assistant(msg.content or "")
        entry = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            entry["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in msg.tool_calls
            ]
        messages.append(entry)

        if not msg.tool_calls:
            messages.append({"role": "user", "content": "Call a tool now. Prefer download_file."})
            continue

        for tc in msg.tool_calls:
            name = tc.function.name
            args = json.loads(tc.function.arguments or "{}")
            _log_tool_call(name, args)
            if name == "browser_navigate":
                current_page = args.get("url")

            result, was_download = await _run_tool(name, args, session)
            if was_download:
                downloads += 1
            if name not in LOCAL_TOOLS:
                result, _ = _compress_snapshot(result, current_page)
            _log_tool_result(name, result)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "name": name,
                "content": result,
            })

        if downloads >= TARGET_PER_LEVEL:
            print(f"[done] {level}: {downloads} files", flush=True)
            return


# ---------- Gemini loop (Developer API or Vertex AI / enterprise) ----------

def _gemini_client():
    """Build a google-genai client for either the Developer API or Vertex AI.

    Vertex (enterprise) is selected when GOOGLE_GENAI_USE_VERTEXAI=true.
    Required env for Vertex: GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION
      (plus ADC via `gcloud auth application-default login`).
    Required env for Developer API: GEMINI_API_KEY (or GOOGLE_API_KEY).
    """
    from google import genai

    use_vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true", "yes")
    if use_vertex:
        project = os.environ.get("GOOGLE_CLOUD_PROJECT")
        location = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
        if not project:
            raise RuntimeError("Vertex AI mode requires GOOGLE_CLOUD_PROJECT env var")
        return genai.Client(vertexai=True, project=project, location=location)

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Gemini Developer API requires GEMINI_API_KEY. "
            "For the enterprise Vertex AI path, set GOOGLE_GENAI_USE_VERTEXAI=true "
            "and GOOGLE_CLOUD_PROJECT instead."
        )
    return genai.Client(api_key=api_key)


def _tools_to_gemini(mcp_tools, local_tools):
    """Flatten MCP + local tool schemas into Gemini FunctionDeclaration dicts."""
    decls = []
    for t in mcp_tools:
        decls.append({
            "name": t.name,
            "description": t.description or "",
            "parameters_json_schema": t.inputSchema or {"type": "object"},
        })
    for meta in local_tools.values():
        fn = meta["schema"]["function"]
        decls.append({
            "name": fn["name"],
            "description": fn["description"],
            "parameters_json_schema": fn["parameters"],
        })
    return decls


def _trim_gemini(contents, max_turns=20):
    if len(contents) <= max_turns + 1:
        return contents
    return [contents[0]] + contents[-max_turns:]


async def run_gemini(level: str, session: ClientSession, playwright_tools):
    from google.genai import types

    client = _gemini_client()
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-pro")

    decls = _tools_to_gemini(playwright_tools, LOCAL_TOOLS)
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[types.Tool(function_declarations=decls)],
        temperature=0.2,
        max_output_tokens=1024,
    )

    contents = [
        types.Content(
            role="user",
            parts=[types.Part.from_text(
                text=f"Collect {TARGET_PER_LEVEL} files for {level}. Start by calling list_progress, then search MIT OCW."
            )],
        )
    ]
    downloads = 0
    current_page: str | None = None

    for _ in range(MAX_TURNS_PER_LEVEL):
        contents = _trim_gemini(contents)
        response = await client.aio.models.generate_content(
            model=model,
            contents=contents,
            config=config,
        )
        candidate = response.candidates[0]
        contents.append(candidate.content)

        for p in (candidate.content.parts or []):
            text = getattr(p, "text", None)
            if text:
                _log_assistant(text)

        fn_calls = [
            p.function_call for p in (candidate.content.parts or [])
            if getattr(p, "function_call", None)
        ]
        if not fn_calls:
            contents.append(types.Content(
                role="user",
                parts=[types.Part.from_text(text="Call a tool now. Prefer download_file.")],
            ))
            continue

        response_parts = []
        for fc in fn_calls:
            name = fc.name
            args = dict(fc.args or {})
            _log_tool_call(name, args)
            if name == "browser_navigate":
                current_page = args.get("url")

            result, was_download = await _run_tool(name, args, session)
            if was_download:
                downloads += 1
            if name not in LOCAL_TOOLS:
                result, _ = _compress_snapshot(result, current_page)
            _log_tool_result(name, result)
            response_parts.append(types.Part.from_function_response(
                name=name, response={"result": result}
            ))
        contents.append(types.Content(role="user", parts=response_parts))

        if downloads >= TARGET_PER_LEVEL:
            print(f"[done] {level}: {downloads} files", flush=True)
            return


# ---------- Claude Pro loop (delegates to `claude` CLI / Claude Code) ----------

CLAUDE_PROMPT_TEMPLATE = """You are an autonomous assignment scraper. Collect {target} REAL assignment artifacts for grade level `{level}` (K-12 or undergraduate).

SAVE EACH FILE AS:
`{output_dir}/{level}/<subject>/<assignment_type>__<short_title>__<sha256_first16>.<ext>`

WORKFLOW:
1. Use WebSearch to find an index page that lists direct file links for this level (e.g. "MIT OCW 18.06 problem sets", "CS50x pset PDFs", "OpenStax Biology end-of-chapter exercises").
2. Use WebFetch on the listing page to extract direct file URLs.
3. Download each file with `curl -L -o <path> <url>` (or httpx in Python). Verify Content-Type matches the extension before keeping the file; delete mismatches.
4. Compute sha256 of each file; skip any file whose 16-hex prefix already appears in this session.
5. After each save, print: `saved <relative-path> (<bytes>)`.
6. When you reach {target} successful saves for `{level}`, print exactly `DONE {level} <count>` and exit.

VALID VALUES:
- Assignment types: problem-set, essay-prompt, lab-report, research-paper-prompt, worksheet, project-brief, exam-or-midterm, reading-response, coding-assignment, case-study.
- File formats: pdf, docx, doc, pptx, ppt, xlsx, csv, txt, md, tex, ipynb, py, zip. Prefer pdf/docx/ipynb/zip/tex/py.

RULES:
- Never invent URLs. Every download target must appear verbatim in a WebFetch or WebSearch result.
- Diversify across subjects AND assignment types — avoid pulling all {target} files from one course.
- Fallback sources when a site stalls: MIT OCW, CS50, OpenStax, Yale OYC, OpenLearn, CK-12, CommonLit, Illustrative Mathematics, Khan Academy, ReadWriteThink.
- Do not touch files outside `{output_dir}`.

Start now. Prefer MIT OCW for the first batch."""


async def run_claude(level: str, session: ClientSession, playwright_tools):
    """Delegate the scraping run to the `claude` CLI so it uses the user's Pro subscription."""
    # session / playwright_tools accepted for signature parity with run_local — unused here
    # because Claude Code has its own WebFetch/Bash tools.
    del session, playwright_tools

    prompt = CLAUDE_PROMPT_TEMPLATE.format(
        target=TARGET_PER_LEVEL,
        level=level,
        output_dir=str(OUTPUT_DIR),
    )

    proc = await asyncio.create_subprocess_exec(
        "claude",
        "-p",
        prompt,
        "--permission-mode", "acceptEdits",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout is not None
    async for line in proc.stdout:
        sys.stdout.write(line.decode(errors="replace"))
        sys.stdout.flush()
    rc = await proc.wait()
    if rc != 0:
        print(f"[claude exited {rc}] {level}", file=sys.stderr)


# ---------- Entry point ----------

async def run_level(level: str, backend: str):
    print(f"\n=== {level} [{backend}] ===", flush=True)
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@playwright/mcp@latest", "--headless"],
    )
    async with AsyncExitStack() as stack:
        read, write = await stack.enter_async_context(stdio_client(server_params))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        mcp_tools = await session.list_tools()
        playwright_tools = [t for t in mcp_tools.tools if t.name in PLAYWRIGHT_TOOL_ALLOWLIST]

        if backend == "claude":
            await run_claude(level, session, playwright_tools)
        elif backend == "gemini":
            await run_gemini(level, session, playwright_tools)
        else:
            await run_local(level, session, playwright_tools)


async def amain(backend: str, levels: list[str]):
    load_dotenv()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for level in levels:
        await run_level(level, backend)


def main():
    parser = argparse.ArgumentParser(description="Assignment scraper.")
    parser.add_argument(
        "--model",
        choices=["claude", "local", "gemini"],
        default="local",
        help=(
            "Backend: 'claude' (Claude Pro via `claude` CLI), "
            "'gemini' (Google Gemini — set GEMINI_API_KEY, or GOOGLE_GENAI_USE_VERTEXAI=true "
            "with GOOGLE_CLOUD_PROJECT for Vertex AI enterprise), "
            "or 'local' (Ollama). Default: local."
        ),
    )
    parser.add_argument(
        "levels",
        nargs="*",
        help="Grade levels to scrape. Defaults to all configured levels.",
    )
    args = parser.parse_args()
    levels = args.levels or GRADE_LEVELS
    anyio.run(amain, args.model, levels)


if __name__ == "__main__":
    main()
