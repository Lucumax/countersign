#!/usr/bin/env python3
"""secret_scan.py: refuse to commit anything that looks like a credential.

Usage
    python scripts/secret_scan.py --staged           # scan what is staged (pre-commit hook)
    python scripts/secret_scan.py --message FILE     # scan a commit message (commit-msg hook)
    python scripts/secret_scan.py --tree             # scan every tracked and untracked, non-ignored file
    python scripts/secret_scan.py --selftest

Exit 0 = clean, 1 = findings, 2 = usage error. Standard library only.

A line that ends with the marker "secret-scan: allow" is skipped. Use it only for
documented placeholders, never for a real value.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass

ALLOW_MARKER = "secret-scan: allow"
MAX_FILE_BYTES = 2_000_000  # a larger file is almost never source; a binary belongs outside the repo

# file names that must never be committed
BLOCKED_NAME_RE = re.compile(
    r"(^|/)(\.env(\..*)?|.*\.pem|.*\.key|.*\.p12|.*\.pfx|id_rsa|id_ed25519|credentials(\.json)?|"
    r".*\.ledger|.*\.checkpoint|.*\.sqlite3?|.*\.db)$",
    re.I,
)

# (rule id, regex)
CONTENT_RULES = [
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("openai-style-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("bearer-token", re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.=]{24,}")),
    # NAME = "value" where NAME names a secret and the value is long and not an obvious reference
    (
        "secret-assignment",
        re.compile(
            r"""(?ix)
            \b[A-Z0-9_]*(?:API_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|HMAC_?KEY|PRIVATE_?KEY)[A-Z0-9_]*
            ["']?\s*[:=]\s*
            ["']?
            (?!\$|\{|<|os\.environ|getenv|env\.|your|example|changeme|xxx|none|null|\.\.\.)
            (?=[A-Za-z0-9_\-\.\+/=]*\d)
            (?![A-Za-z0-9_\-\.\+/=]*\()
            ([A-Za-z0-9_\-\.\+/=]{20,})
            ["']?
            """
        ),
    ),
    # a bare 64-hex string next to the word key/secret/hmac (a pasted HMAC key). A JSON member named "hmac" holds the
    # authentication tag of a receipt record (published evidence), not a key, so that exact shape is not matched.
    ("hex-key", re.compile(r'(?i)(?:(?<!:")key(?!_mode")|secret|hmac(?!"\s*:\s*"[0-9a-f]{64}"))[^\n]{0,40}\b[0-9a-f]{64}\b')),
]


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    snippet: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.snippet}"


def _mask(s: str) -> str:
    s = s.strip()
    return (s[:6] + "..." + s[-2:]) if len(s) > 12 else "***"


def scan_text(text: str, path: str = "<text>") -> list[Finding]:
    out: list[Finding] = []
    for i, line in enumerate(text.splitlines(), 1):
        if ALLOW_MARKER in line:
            continue
        for rule, rx in CONTENT_RULES:
            m = rx.search(line)
            if m:
                out.append(Finding(path, i, rule, _mask(m.group(0))))
                break
    return out


def scan_path_name(path: str) -> list[Finding]:
    if BLOCKED_NAME_RE.search(path.replace("\\", "/")):
        return [Finding(path, 0, "blocked-file-name", "this file type is never committed")]
    return []


def scan_blob(path: str, data: bytes) -> list[Finding]:
    found = scan_path_name(path)
    if len(data) > MAX_FILE_BYTES:
        found.append(Finding(path, 0, "file-too-large", f"{len(data)} bytes"))
        return found
    text = _decode(data)
    if text is None:
        return found  # binary, already size-checked
    found.extend(scan_text(text, path))
    return found


def _decode(data: bytes):
    """Text of a file, or None for a real binary. UTF-16 files (BOM, or NUL in every other byte) are decoded."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    head = data[:8192]
    if b"\x00" in head:
        if len(head) >= 4 and head[1::2].count(0) > len(head[1::2]) * 0.8 and head[0::2].count(0) == 0:
            return data.decode("utf-16-le", errors="replace")
        if len(head) >= 4 and head[0::2].count(0) > len(head[0::2]) * 0.8 and head[1::2].count(0) == 0:
            return data.decode("utf-16-be", errors="replace")
        return None
    return data.decode("utf-8", errors="replace")


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def scan_staged() -> list[Finding]:
    names = _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split(b"\x00")
    out: list[Finding] = []
    for raw in names:
        if not raw:
            continue
        name = raw.decode("utf-8", errors="replace")
        data = _git("show", f":{name}")
        out.extend(scan_blob(name, data))
    return out


def scan_tree() -> list[Finding]:
    names = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\x00")
    out: list[Finding] = []
    for raw in names:
        if not raw:
            continue
        name = raw.decode("utf-8", errors="replace")
        try:
            with open(name, "rb") as fh:
                data = fh.read(MAX_FILE_BYTES + 1)
        except OSError:
            continue
        out.extend(scan_blob(name, data))
    return out


def selftest() -> int:
    bad = [
        'MODEL_API_KEY = "abcdefghijklmnopqrstuvwxyz0123456789"',  # secret-scan: allow
        "token: ghp_abcdefghijklmnopqrstuvwxyz0123456789",  # secret-scan: allow
        "key = sk-abcdefghijklmnopqrstuvwxyz",  # secret-scan: allow
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123",  # secret-scan: allow
        "COUNTERSIGN_HMAC_KEY=" + "a1" * 32,  # secret-scan: allow
        "-----BEGIN PRIVATE KEY-----",  # secret-scan: allow
        "the hmac key is " + "ab" * 32,  # secret-scan: allow
        "AKIAABCDEFGHIJKLMNOP",  # secret-scan: allow
    ]
    good = [
        'api_key=os.environ["MODEL_API_KEY"],',
        "export MODEL_API_KEY=<your key here>",
        "MODEL_API_KEY is read from the environment",
        "sha256 = " + "ab" * 32,
        'MODEL_API_KEY = "abcdefghijklmnopqrstuvwxyz0123456789"  # secret-scan: allow',
        "SECRET = None",
        "TOKEN = $TOKEN_FROM_ENV_VARIABLE_SOMEWHERE_LONG",
    ]
    ok = True
    for s in bad:
        if "secret-scan: allow" in s:
            s = s.replace("# secret-scan: allow", "").replace("secret-scan: allow", "")
        if not scan_text(s):
            print("MISSED:", s[:40])
            ok = False
    for s in good:
        if scan_text(s):
            print("FALSE POSITIVE:", s[:40])
            ok = False
    if not scan_path_name(".env") or not scan_path_name("a/b/x.pem") or scan_path_name("src/env.py"):
        print("path-name rules wrong")
        ok = False
    if not scan_blob("big.txt", b"x" * (MAX_FILE_BYTES + 1)):
        print("size rule wrong")
        ok = False
    print("selftest OK" if ok else "selftest FAILED")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--staged", action="store_true")
    g.add_argument("--tree", action="store_true")
    g.add_argument("--message", metavar="FILE")
    g.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    try:
        if a.staged:
            findings = scan_staged()
        elif a.tree:
            findings = scan_tree()
        else:
            with open(a.message, encoding="utf-8", errors="replace") as fh:
                findings = scan_text(fh.read(), "<commit message>")
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"secret_scan: cannot scan ({exc}); refusing", file=sys.stderr)
        return 2
    for f in findings:
        print(f, file=sys.stderr)
    if findings:
        print(f"secret_scan: {len(findings)} finding(s); commit refused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
