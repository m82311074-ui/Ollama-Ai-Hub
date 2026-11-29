"""Safe file extraction and writing from Developer output.

Expected format in developer output:
    ### relative/path/file.ext
    ```lang
    <content>
    ```

Parser ignores "### Some Title" lines that don't end with .ext.
"""
from __future__ import annotations

import re
from pathlib import Path


_FILE_HEADER_PREFIXED = re.compile(
    r"^###\s+(?:FILE|DOSYA)\s*:\s*(.+?)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_FILE_HEADER_PATHLIKE = re.compile(
    r"^###\s+([\w\-./ ]+\.\w{1,10})\s*$",
    re.MULTILINE,
)
_FENCE_RE = re.compile(
    r"^```[^\n]*\n(.*?)\n```\s*$",
    re.DOTALL | re.MULTILINE,
)


class FileSpec:
    def __init__(self, rel_path: str, content: str):
        self.rel_path = rel_path
        self.content = content

    def __repr__(self):
        return f"FileSpec({self.rel_path!r}, {len(self.content)} bytes)"


class WriteResult:
    def __init__(self, root: Path):
        self.root = root
        self.written: list[tuple[str, int]] = []   # (rel, byte_size)
        self.skipped: list[tuple[str, str]] = []   # (rel, reason)
        self.errors: list[tuple[str, str]] = []    # (rel, error)

    def summary(self) -> str:
        lines = [f"Hedef: {self.root}"]
        for rel, size in self.written:
            lines.append(f"  OK  {rel}  ({size} B)")
        for rel, reason in self.skipped:
            lines.append(f"  --  {rel} -- {reason}")
        for rel, err in self.errors:
            lines.append(f"  XX  {rel} -- {err}")
        if not self.written and not self.skipped and not self.errors:
            lines.append("  (yazilacak dosya yok)")
        return "\n".join(lines)


def extract_files(text: str) -> list[FileSpec]:
    """Parse developer output into FileSpec list.

    Accepts:
        ### relative/path.ext
        ```lang
        content
        ```

        ### FILE: relative/path.ext
        ```lang
        content
        ```
    """
    if not text:
        return []

    headers: list[tuple[int, int, str]] = []
    for m in _FILE_HEADER_PREFIXED.finditer(text):
        headers.append((m.start(), m.end(), m.group(1).strip()))
    for m in _FILE_HEADER_PATHLIKE.finditer(text):
        pos = m.start()
        if not any(abs(pos - h[0]) < 5 for h in headers):
            headers.append((m.start(), m.end(), m.group(1).strip()))
    headers.sort()

    files: list[FileSpec] = []
    for idx, (_, h_end, rel_path) in enumerate(headers):
        next_start = headers[idx + 1][0] if idx + 1 < len(headers) else len(text)
        segment = text[h_end:next_start]
        fm = _FENCE_RE.search(segment)
        if fm:
            files.append(FileSpec(rel_path, fm.group(1)))
    return files


def safe_target(root: Path, rel_path: str) -> Path | None:
    """Resolve rel_path under root. Returns None if unsafe (traversal,
    absolute path, or escape)."""
    if not rel_path:
        return None
    rel = rel_path.strip().strip("/").strip("\\")
    if not rel:
        return None
    parts = re.split(r"[\\/]", rel)
    if any(p == ".." for p in parts):
        return None
    if Path(rel).is_absolute():
        return None
    try:
        root_resolved = root.resolve()
        target = (root_resolved / rel).resolve()
        target.relative_to(root_resolved)   # ValueError if outside
        return target
    except (ValueError, OSError):
        return None


def write_files(files: list[FileSpec], root: Path,
                overwrite: bool = False) -> WriteResult:
    result = WriteResult(root)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        result.errors.append(("<root>", str(exc)))
        return result
    for spec in files:
        target = safe_target(root, spec.rel_path)
        if target is None:
            result.skipped.append((spec.rel_path, "gecersiz yol"))
            continue
        if target.exists() and not overwrite:
            result.skipped.append((spec.rel_path,
                                   "dosya zaten var (W ile zorla)"))
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(spec.content, encoding="utf-8")
            rel = str(target.relative_to(root.resolve()))
            result.written.append((rel, len(spec.content.encode("utf-8"))))
        except Exception as exc:
            result.errors.append((spec.rel_path, str(exc)))
    return result


# --- auto-detect output root ---------------------------------------------
_HINTS = [
    (("masaustu", "masaüstü", "desktop"), ["Masaüstü", "Desktop"]),
    (("indirilenler", "downloads", "download"),
     ["İndirilenler", "Downloads", "indirilenler"]),
    (("belgeler", "documents", "document"), ["Belgeler", "Documents"]),
    (("projeler", "projects", "project"), ["projeler", "Projects"]),
]


def _slugify(text: str, max_words: int = 4) -> str:
    if not text:
        return ""
    s = text.lower().strip()
    s = re.sub(r"[^\w\s\-]", " ", s, flags=re.UNICODE)
    words = re.sub(r"\s+", " ", s).strip().split()
    words = words[:max_words]
    return "-".join(words).strip("-")


def guess_output_root(task: str) -> Path:
    """Guess a target directory from the task text.

    Detects Turkish/English folder hints (masaüstü, indirilenler, belgeler,
    projeler). Falls back to ~/ollama-ai-hub-output/<slug>.
    """
    home = Path.home()
    base: Path | None = None
    low = (task or "").lower()
    for keywords, dirs in _HINTS:
        if any(k in low for k in keywords):
            for d in dirs:
                candidate = home / d
                if candidate.exists():
                    base = candidate
                    break
            if base is None:
                base = home / dirs[0]
            break
    if base is None:
        base = home / "ollama-ai-hub-output"
    slug = _slugify(task) or "proje"
    return base / slug