"""Safe shell execution with classification and confirmation levels.

Safety model:
    SAFE       → y onayı (ls, cat, grep, python3, head)
    NORMAL     → y onayı (git, pip, apt, curl, cp, mv)
    DANGER     → "yes" yazılı onay (sudo, rm -rf, kill -9, chmod 777)
    CRITICAL   → özel phrase onayı (shutdown, reboot, mkfs, dd, fdisk)

Model ```exec``` bloklarıyla komut önerir; UI onay alır; bu modül
komutu sınıflandırır, çalıştırır ve sonucu formatlar.
"""
from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass


LEVEL_SAFE = "SAFE"
LEVEL_NORMAL = "NORMAL"
LEVEL_DANGER = "DANGER"
LEVEL_CRITICAL = "CRITICAL"


_SAFE_COMMANDS = {
    "ls", "cat", "echo", "pwd", "date", "whoami", "hostname", "uname",
    "which", "whereis", "type", "id", "uptime", "printenv",
    "grep", "find", "wc", "head", "tail", "sort", "uniq", "cut", "tr",
    "df", "du", "free", "ps", "tree",
    "python3", "python", "node", "ruby", "perl", "go",
    "man", "info", "help",
}

_NORMAL_COMMANDS = {
    "git", "pip", "pip3", "npm", "yarn", "cargo", "apt", "apt-get",
    "pacman", "yay", "paru",
    "curl", "wget", "ssh", "scp", "rsync", "tar", "zip", "unzip", "gzip",
    "make", "cmake", "gcc", "g++", "clang", "rustc",
    "chmod", "chown", "chgrp", "ln", "cp", "mv", "mkdir", "touch",
    "sed", "awk", "jq", "diff", "patch", "tee",
    "systemctl", "journalctl", "loginctl",
    "docker", "podman",
}

_DANGER_PATTERNS = [
    r"\bsudo\b",
    r"\bsu\s",
    r"\brm\s+-[a-zA-Z]*r",
    r"\brm\s+-[a-zA-Z]*f",
    r"\brm\s+.*\*",
    r"\bkill\s+-9\b",
    r"\bkillall\b",
    r"\bsystemctl\s+(stop|disable|mask|kill)\b",
    r"\biptables\b", r"\bufw\b", r"\bnft\b",
    r">\s*/dev/(?!null)",
    r">\s*/etc/",
    r"\bchmod\s+(777|a\+rwx)",
    r"\bchown\s+-R",
    r"\btruncate\b", r"\bwipefs\b", r"\bshred\b", r"\bchattr\b",
    r"\bcrontab\s+-r\b",
]

_CRITICAL_PATTERNS = [
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bhalt\b",
    r"\bpoweroff\b",
    r"\binit\s+[06]\b",
    r"\bmkfs(\.\w+)?\b",
    r"\bdd\s+if=",
    r"\bfdisk\b", r"\bsfdisk\b", r"\bparted\b",
    r"\brm\s+-rf\s+/\s*$",
    r"\brm\s+-rf\s+/\*",
    r":\(\)\s*\{\s*:\|:&\s*\};:",
]

_CRITICAL_PHRASE = {
    "shutdown": "SHUTDOWN",
    "reboot": "REBOOT",
    "halt": "HALT",
    "poweroff": "SHUTDOWN",
    "init": "INIT",
    "mkfs": "FORMAT",
    "dd": "DD-WRITE",
    "fdisk": "FDISK",
    "sfdisk": "FDISK",
    "parted": "PARTED",
    "rm": "DELETE-ALL",
}


@dataclass
class ShellResult:
    command: str
    stdout: str = ""
    stderr: str = ""
    returncode: int = -1
    duration: float = 0.0
    timed_out: bool = False
    error: str = ""


@dataclass
class PendingTool:
    command: str
    level: str
    phrase: str = ""
    status: str = "pending"    # pending | approved | rejected
    reject_reason: str = ""


def classify(command: str) -> str:
    """Return one of SAFE / NORMAL / DANGER / CRITICAL."""
    cmd = (command or "").strip()
    if not cmd:
        return LEVEL_NORMAL
    low = cmd.lower()
    for pattern in _CRITICAL_PATTERNS:
        if re.search(pattern, low):
            return LEVEL_CRITICAL
    for pattern in _DANGER_PATTERNS:
        if re.search(pattern, low):
            return LEVEL_DANGER
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        tokens = cmd.split()
    if not tokens:
        return LEVEL_NORMAL
    # Skip leading VAR=value tokens
    while len(tokens) > 1 and "=" in tokens[0]:
        tokens = tokens[1:]
    first = tokens[0].lower().rsplit("/", 1)[-1]
    if first in _SAFE_COMMANDS:
        return LEVEL_SAFE
    if first in _NORMAL_COMMANDS:
        return LEVEL_NORMAL
    return LEVEL_NORMAL


def confirmation_phrase(command: str, level: str) -> str:
    """Typed phrase the user must enter for DANGER/CRITICAL commands."""
    if level == LEVEL_DANGER:
        return "yes"
    if level == LEVEL_CRITICAL:
        low = command.lower()
        for word, phrase in _CRITICAL_PHRASE.items():
            if re.search(rf"\b{re.escape(word)}\b", low):
                return phrase
        return "CONFIRM"
    return ""


def execute(command: str, timeout: float = 60.0) -> ShellResult:
    """Run command with shell=True, capture stdout/stderr/exit."""
    result = ShellResult(command=command)
    start = time.time()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        result.stdout = proc.stdout or ""
        result.stderr = proc.stderr or ""
        result.returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        result.timed_out = True
        result.error = f"Zaman aşımı ({timeout:.0f}s)"
        result.stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        result.stderr = exc.stderr if isinstance(exc.stderr, str) else ""
    except FileNotFoundError as exc:
        result.error = f"Komut bulunamadı: {exc}"
    except PermissionError as exc:
        result.error = f"İzin hatası: {exc}"
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"
    result.duration = time.time() - start
    return result


def format_for_model(results: list[ShellResult]) -> str:
    """Render tool results for feeding back to the model."""
    lines = ["[TOOL RESULTS]"]
    for i, r in enumerate(results, 1):
        lines.append(f"\n--- Command {i} ---")
        lines.append(f"$ {r.command}")
        lines.append(f"Exit: {r.returncode}   Duration: {r.duration:.2f}s")
        if r.timed_out:
            lines.append("STATUS: TIMEOUT")
        if r.error:
            lines.append(f"ERROR: {r.error}")
        if r.stdout:
            out = r.stdout if len(r.stdout) < 4000 \
                  else r.stdout[:4000] + "\n...[kısaltıldı]"
            lines.append(f"STDOUT:\n{out}")
        if r.stderr:
            err = r.stderr if len(r.stderr) < 2000 \
                  else r.stderr[:2000] + "\n...[kısaltıldı]"
            lines.append(f"STDERR:\n{err}")
    lines.append("\n[END TOOL RESULTS]")
    lines.append("Bir sonraki adımı ver ya da görev bittiyse özet ver.")
    return "\n".join(lines)


def format_for_user(result: ShellResult) -> str:
    """Render one result for display in the chat log."""
    parts = [f"$ {result.command}"]
    if result.error:
        parts.append(f"[HATA] {result.error}")
    if result.stdout:
        parts.append(result.stdout.rstrip())
    if result.stderr:
        parts.append(f"[stderr]\n{result.stderr.rstrip()}")
    if result.returncode != 0:
        parts.append(f"[çıkış: {result.returncode}]")
    return "\n".join(parts)


_EXEC_BLOCK_RE = re.compile(
    r"```exec\s*\n(.*?)\n```",
    re.DOTALL | re.IGNORECASE,
)


def extract_exec_blocks(text: str) -> list[str]:
    """Extract commands from ```exec ... ``` fences in model output."""
    return [m.group(1).strip() for m in _EXEC_BLOCK_RE.finditer(text or "")]

AGENT_SYSTEM_PROMPT = """You have SHELL ACCESS on this Linux machine.

To run a command, wrap it in an exec block:

```exec
ls -la
```

Rules:
- The user reviews each command BEFORE execution. Explain WHY briefly, then emit the block.
- After execution, you see stdout/stderr/exit code and can continue with another block or finish.
- SAFE commands (ls, cat, pwd, grep, python3 -c, head, df, ps) need one keypress.
- NORMAL commands (git, pip, apt, cp, mv, curl) also need one keypress.
- DANGER commands (sudo, rm -rf, chmod 777, kill -9, systemctl stop) need the user to type "yes".
- CRITICAL commands (shutdown, reboot, mkfs, dd, fdisk, fork bomb) need a special phrase.
- sudo may fail due to password prompts — if it does, tell the user to run it manually.
- Prefer small reversible steps. Inspect first (ls, cat, ps, df). Verify after fixing.
- Never chain many dangerous commands. One focused command per turn is best.
- Prefer `systemctl poweroff` over `shutdown` for user sessions (works via polkit).

When the user asks to fix something: diagnose → propose fix → verify → summarize.
When they say "kapat" / "shutdown" / "kapat bilgisayarı": propose `systemctl poweroff`.
"""