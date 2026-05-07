from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable, List

from enterprise_rag_playwright.models.domain import CodeChunk
from enterprise_rag_playwright.utils.files import read_text
from enterprise_rag_playwright.utils.tokens import estimate_tokens

TOP_LEVEL_BOUNDARY = re.compile(
    r"(^\s*(?:export\s+)?(?:async\s+)?function\s+\w+.*?$"
    r"|^\s*class\s+\w+.*?$"
    r"|^\s*(?:export\s+)?const\s+\w+\s*=\s*.*?$"
    r"|^\s*(?:async\s+)?\w+\s*\([^)]*\)\s*\{.*?$)",
    flags=re.MULTILINE,
)

def _guess_symbol(text: str) -> str:
    for pattern in [
        r"class\s+([A-Za-z0-9_]+)",
        r"function\s+([A-Za-z0-9_]+)",
        r"const\s+([A-Za-z0-9_]+)\s*=",
        r"async\s+([A-Za-z0-9_]+)\s*\(",
        r"([A-Za-z0-9_]+)\s*\([^)]*\)\s*\{",
    ]:
        match = re.search(pattern, text)
        if match:
            return match.group(1)
    return "anonymous"

def _fallback_window_chunks(file_path: Path, category: str, text: str, max_tokens: int, overlap_tokens: int, start_line_offset: int = 1) -> List[CodeChunk]:
    lines = text.splitlines()
    chunks: List[CodeChunk] = []
    window: List[str] = []
    start_line = 1
    running_tokens = 0

    for idx, line in enumerate(lines, start=1):
        line_tokens = estimate_tokens(line + "\n")
        if window and running_tokens + line_tokens > max_tokens:
            chunk_text = "\n".join(window)
            chunk_id = hashlib.sha1(f"{file_path}:{start_line}:{idx-1}".encode("utf-8")).hexdigest()[:16]
            chunks.append(CodeChunk(
                chunk_id=chunk_id,
                file_path=str(file_path),
                category=category,
                symbol=_guess_symbol(chunk_text),
                text=chunk_text,
                start_line=start_line_offset + start_line - 1,
                end_line=start_line_offset + idx - 2,
                token_count=estimate_tokens(chunk_text),
                metadata={"fallback_window": True},
            ))
            overlap_lines: List[str] = []
            overlap_running = 0
            for existing in reversed(window):
                overlap_running += estimate_tokens(existing + "\n")
                overlap_lines.insert(0, existing)
                if overlap_running >= overlap_tokens:
                    break
            window = overlap_lines + [line]
            running_tokens = sum(estimate_tokens(item + "\n") for item in window)
            start_line = idx - len(overlap_lines)
        else:
            window.append(line)
            running_tokens += line_tokens

    if window:
        chunk_text = "\n".join(window)
        chunk_id = hashlib.sha1(f"{file_path}:{start_line}:{len(lines)}".encode("utf-8")).hexdigest()[:16]
        chunks.append(CodeChunk(
            chunk_id=chunk_id,
            file_path=str(file_path),
            category=category,
            symbol=_guess_symbol(chunk_text),
            text=chunk_text,
            start_line=start_line_offset + start_line - 1,
            end_line=start_line_offset + len(lines) - 1,
            token_count=estimate_tokens(chunk_text),
            metadata={"fallback_window": True},
        ))
    return chunks

def _chunk_text_semantically(file_path: Path, category: str, text: str, max_tokens: int, overlap_tokens: int) -> List[CodeChunk]:
    lines = text.splitlines()
    boundaries = [0]
    for match in TOP_LEVEL_BOUNDARY.finditer(text):
        line_number = text[: match.start()].count("\n")
        if line_number not in boundaries:
            boundaries.append(line_number)

    if len(boundaries) == 1:
        return _fallback_window_chunks(file_path, category, text, max_tokens, overlap_tokens)

    boundaries = sorted(set(boundaries + [len(lines)]))
    chunks: List[CodeChunk] = []
    for idx in range(len(boundaries) - 1):
        start = boundaries[idx]
        end = boundaries[idx + 1]
        chunk_lines = lines[start:end]
        chunk_text = "\n".join(chunk_lines).strip()
        if not chunk_text:
            continue
        token_count = estimate_tokens(chunk_text)
        if token_count > max_tokens:
            chunks.extend(_fallback_window_chunks(file_path, category, chunk_text, max_tokens, overlap_tokens, start_line_offset=start + 1))
            continue
        chunk_id = hashlib.sha1(f"{file_path}:{start}:{end}".encode("utf-8")).hexdigest()[:16]
        chunks.append(CodeChunk(
            chunk_id=chunk_id,
            file_path=str(file_path),
            category=category,
            symbol=_guess_symbol(chunk_text),
            text=chunk_text,
            start_line=start + 1,
            end_line=end,
            token_count=token_count,
            metadata={},
        ))
    return chunks

def build_chunks(framework_dir: Path, scanned_files: Iterable[dict], max_tokens: int, overlap_tokens: int) -> List[CodeChunk]:
    chunks: List[CodeChunk] = []
    for item in scanned_files:
        file_path = Path(item["file_path"])
        text = read_text(file_path)
        chunks.extend(_chunk_text_semantically(file_path, item["category"], text, max_tokens, overlap_tokens))
    return chunks
