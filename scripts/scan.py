#!/usr/bin/env python3
"""Read-only codebase health metrics scanner for code-health-check skill."""

import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys

try:
    import tomllib
except ImportError:
    tomllib = None

ICLOUD_FORBIDDEN = os.path.normpath(
    os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
)

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".next",
    ".next-dev",
    ".nuxt",
    ".svelte-kit",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".cache",
    ".turbo",
    "dist",
    "build",
    "out",
    "coverage",
    "target",
    "vendor",
    "Pods",
    ".gradle",
}

ROOT_ONLY_SKIP_DIRS = {
    "data",
    "scratch",
    "archive",
    "资料",
    "public",
}

SKIP_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".d.ts",
    ".generated.ts",
    ".generated.tsx",
    ".generated.js",
    ".gen.ts",
    ".gen.go",
    "_pb2.py",
    "_pb2_grpc.py",
    ".pb.go",
    ".g.dart",
)

LOCK_FILES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "Cargo.lock",
    "poetry.lock",
    "uv.lock",
}

CSS_EXTS = {".css", ".scss", ".less"}
LOGIC_CODE_EXTS = {
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".py",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".swift",
    ".c",
    ".cc",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".rb",
    ".php",
    ".dart",
    ".vue",
    ".svelte",
    ".sql",
    ".sh",
}
CODE_EXTS = LOGIC_CODE_EXTS | CSS_EXTS

COMMON_CODE_ROOTS = (
    "src",
    "app",
    "api",
    "lib",
    "engine",
    "scripts",
    "packages",
    "services",
    "frontend",
    "backend",
    "web",
    "server",
    "client",
    "apps",
    "cmd",
    "internal",
    "components",
)

TAILWIND_PKG_NAMES = (
    "tailwindcss",
    "@tailwindcss/postcss",
    "@tailwindcss/vite",
    "@tailwindcss/cli",
)
TAILWIND_CSS_RE = re.compile(
    r"""@import\s+["']tailwindcss["']|@tailwind\s+(?:base|components|utilities)\b"""
)

TEST_SKIP_RE = re.compile(
    r"\bpytest\.skip\(|\.(?:skip|todo|fixme)\(|skip:\s*true|\b(?:xit|xtest|xdescribe)\(|"
    r"@pytest\.mark\.skip(?:if)?\b|@unittest\.skip(?:If|Unless)?\b|\bt\.Skip(?:f|Now)?\("
)
MOCK_RE = re.compile(
    r"\b(?:vi|jest)\.(?:mock|spyOn|fn)\b|\b(?:unittest\.mock|MagicMock|AsyncMock|monkeypatch)\b|"
    r"\b(?:mock|mocker)\.(?:patch|spy|MagicMock|AsyncMock|Mock|PropertyMock|create_autospec)\b|"
    r"@patch(?:\.object)?\(|\bsinon\.(?:stub|spy|mock)\b"
)
REAL_TMP_RE = re.compile(r"\b(?:mkdtemp|tmpdir|tmp_path|TemporaryDirectory)\b")
HEALTH_COMMIT_RE = re.compile(
    r"(?:^(?!feat\b)[a-z]+\(health\)!?\s*[:：]|^\(health\)(?:\s+|[:：])|(?:\[health\]|【health】))",
    re.IGNORECASE,
)
LEDGER_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
LEDGER_HEADING_RE = re.compile(r"^#{2,3}\s+(.+)$")
LEDGER_BULLET_RE = re.compile(r"^\s*[-*+]\s+")
LEDGER_EXEMPT_TITLE_RE = re.compile(
    r"豁免|暂不动|暂不拆|\b(?:exempt(?:ion)?s?|deferred|ignored)\b",
    re.IGNORECASE,
)
LEDGER_ENTRY_TITLE_RE = re.compile(
    r"历次|记录|历史|快照|\b(?:history|records?|entries|log|snapshots?)\b",
    re.IGNORECASE,
)
MAX_LEDGER_BYTES = 2 * 1024 * 1024
COOLDOWN_PROD_COMMITS = 5

TOKEN_PART_RE = re.compile(r"[A-Za-z0-9_-]+")
TOKEN_DOTTED_RE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")

ORPHAN_SKIP_TOP_DIRS = {"scripts", "bin", "cmd", "migrations", "alembic"}
ORPHAN_SKIP_EXTS = {".go", ".swift"}
TEST_SUFFIX_EXTS = {".swift", ".java", ".kt", ".cs"}
MAX_CODE_FILE_BYTES = 1024 * 1024
ENTRY_STEMS = {
    "index",
    "main",
    "app",
    "server",
    "cli",
    "page",
    "layout",
    "route",
    "loading",
    "error",
    "not-found",
    "global-error",
    "template",
    "default",
    "middleware",
    "proxy",
    "instrumentation",
    "robots",
    "sitemap",
    "manifest",
    "icon",
    "opengraph-image",
    "__init__",
    "__main__",
    "conftest",
    "wsgi",
    "asgi",
    "manage",
    "setup",
    "settings",
    "config",
    "constants",
    "types",
    "mod",
    "lib",
    "build",
    "entry",
}
BOILERPLATE_DUP_STEMS = {
    "index",
    "page",
    "layout",
    "route",
    "loading",
    "error",
    "not-found",
    "template",
    "default",
    "types",
    "type",
    "constants",
    "config",
    "__init__",
    "__main__",
    "mod",
    "lib",
    "main",
    "app",
    "server",
    "cli",
    "schema",
    "models",
}


def is_under_forbidden(path_str):
    norm = os.path.normpath(path_str)
    return norm == ICLOUD_FORBIDDEN or norm.startswith(ICLOUD_FORBIDDEN + os.sep)


def is_test_file(rel_path, filename):
    norm_low = ("/" + rel_path.replace(os.sep, "/")).lower()
    stem, ext = os.path.splitext(filename)
    ext_low = ext.lower()
    return (
        ".test." in filename
        or ".spec." in filename
        or "_test." in filename
        or "_spec." in filename
        or filename.startswith("test_")
        or (
            ext_low in TEST_SUFFIX_EXTS
            and len(stem) > 4
            and (stem.endswith("Test") or stem.endswith("Tests"))
        )
        or "/tests/" in norm_low
        or "/__tests__/" in norm_low
        or "/test/" in norm_low
        or "/spec/" in norm_low
    )


def is_tracked_code_rel(rel_path):
    norm = rel_path.replace(os.sep, "/")
    parts = norm.split("/")
    if len(parts) > 1 and parts[0] in ROOT_ONLY_SKIP_DIRS:
        return False
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return False
    fn = parts[-1]
    if fn in LOCK_FILES or fn.endswith(SKIP_SUFFIXES):
        return False
    ext = os.path.splitext(fn)[1].lower()
    return ext in CODE_EXTS


def extract_tokens(content):
    tokens = set(TOKEN_PART_RE.findall(content))
    for dotted in TOKEN_DOTTED_RE.findall(content):
        tokens.add(dotted)
        segs = dotted.split(".")
        if 2 < len(segs) <= 6:
            for start in range(len(segs)):
                for end in range(start + 2, len(segs) + 1):
                    tokens.add(".".join(segs[start:end]))
    return tokens


def is_health_commit(subject):
    return bool(subject and HEALTH_COMMIT_RE.search(subject.strip()))


def has_code_health_ledger(root):
    p = os.path.join(root, "CODE_HEALTH.md")
    return (
        not os.path.islink(p)
        and os.path.isfile(p)
        and not is_under_forbidden(os.path.realpath(p))
    )


def _extract_valid_date(line):
    m = LEDGER_DATE_RE.search(line)
    if not m:
        return None
    date_str = m.group(1)
    try:
        datetime.date.fromisoformat(date_str)
    except ValueError:
        return None
    return date_str


def read_latest_ledger_date(root):
    """Extract only the latest YYYY-MM-DD record date from CODE_HEALTH.md for cooldown math.

    Intentionally ignores status labels/summaries to preserve anti-anchoring.
    """
    if not has_code_health_ledger(root):
        return None
    p = os.path.join(root, "CODE_HEALTH.md")
    try:
        if os.path.getsize(p) > MAX_LEDGER_BYTES:
            return None
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return None

    section = "none"
    entry_dates = []
    fallback_dates = []
    for line in raw.splitlines():
        hm = LEDGER_HEADING_RE.match(line.strip())
        if hm:
            title = hm.group(1).strip()
            if LEDGER_EXEMPT_TITLE_RE.search(title):
                section = "exemptions"
            elif LEDGER_ENTRY_TITLE_RE.search(title):
                section = "entries"
            else:
                section = "none"
            continue
        if not LEDGER_BULLET_RE.match(line):
            continue
        dt = _extract_valid_date(line)
        if not dt:
            continue
        if section == "entries":
            entry_dates.append(dt)
        elif section != "exemptions":
            fallback_dates.append(dt)

    if entry_dates:
        return max(entry_dates)
    if fallback_dates:
        return max(fallback_dates)
    return None


def _parse_git_log_records(raw):
    records = []
    if not raw:
        return records
    for chunk in raw.split("\x1e"):
        if not chunk:
            continue
        lines = chunk.splitlines()
        if not lines:
            continue
        parts = lines[0].split("\x1f", 2)
        if len(parts) != 3:
            continue
        commit_hash, commit_date, subject = parts
        raw_files = [ln.strip() for ln in lines[1:] if ln.strip()]
        records.append((commit_hash.strip(), commit_date.strip(), subject.strip(), raw_files))
    return records


def run_git(repo, args):
    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-C", repo] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if res.returncode == 0:
            return res.stdout, None
        return None, "error"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except Exception:
        return None, "error"


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return None


def _extract_toml_array_strings(section_text, key):
    m = re.search(rf"(?m)^{re.escape(key)}\s*=\s*\[", section_text)
    if not m:
        return None
    items = []
    i = m.end()
    n = len(section_text)
    depth = 1
    while i < n and depth > 0:
        ch = section_text[i]
        if ch == "#":
            nl = section_text.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if ch in ('"', "'"):
            quote = ch
            triple = section_text[i : i + 3] == quote * 3
            delim = quote * 3 if triple else quote
            i += len(delim)
            start = i
            while i < n:
                if quote == '"' and section_text[i] == "\\":
                    i += 2
                    continue
                if section_text.startswith(delim, i):
                    if depth == 1:
                        items.append(section_text[start:i])
                    i += len(delim)
                    break
                i += 1
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        i += 1
    return items


def _parse_pyproject_deps(raw):
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except Exception:
            data = {}
        if not isinstance(data, dict):
            return 0, False
        proj = data.get("project")
        proj = proj if isinstance(proj, dict) else {}
        tool = data.get("tool")
        tool = tool if isinstance(tool, dict) else {}
        poetry = tool.get("poetry")
        poetry = poetry if isinstance(poetry, dict) else {}
        has_section = isinstance(proj.get("dependencies"), list) or isinstance(
            poetry.get("dependencies"), dict
        )
        count = 0
        if isinstance(proj.get("dependencies"), list):
            count += len(proj["dependencies"])
        if isinstance(poetry.get("dependencies"), dict):
            count += sum(1 for k in poetry["dependencies"] if str(k).lower() != "python")
        return count, has_section

    # Regex/scanner fallback for Python < 3.11
    has_section = False
    count = 0
    proj_m = re.search(r"(?ms)^\[project\]\s*(.*?)(?=^\[|\Z)", raw)
    if proj_m:
        deps_items = _extract_toml_array_strings(proj_m.group(1), "dependencies")
        if deps_items is not None:
            has_section = True
            count += len(deps_items)
    poetry_m = re.search(r"(?ms)^\[tool\.poetry\.dependencies\]\s*(.*?)(?=^\[|\Z)", raw)
    if poetry_m:
        has_section = True
        for line in poetry_m.group(1).splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            key = s.split("=", 1)[0].strip().strip("\"'")
            if key.lower() != "python":
                count += 1
    return count, has_section


def _parse_gomod_deps(raw):
    direct = 0
    indirect = 0
    has_require = False
    in_block = False
    for line in raw.splitlines():
        code_part, _, comment_part = line.partition("//")
        s = code_part.strip()
        if not s:
            continue
        is_indirect = bool(re.search(r"\bindirect\b", comment_part))
        if in_block:
            if s.startswith(")"):
                in_block = False
            else:
                if is_indirect:
                    indirect += 1
                else:
                    direct += 1
                if ")" in s:
                    in_block = False
            continue
        if s.startswith("require (") or s.startswith("require("):
            has_require = True
            if ")" not in s:
                in_block = True
            else:
                inner = s.split("(", 1)[1].split(")", 1)[0].strip()
                if inner:
                    if is_indirect:
                        indirect += 1
                    else:
                        direct += 1
        elif s.startswith("require "):
            has_require = True
            rest = s[len("require "):].strip()
            if rest and not rest.startswith("("):
                if is_indirect:
                    indirect += 1
                else:
                    direct += 1
    return direct, indirect, has_require


def _parse_cargo_deps(raw):
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except Exception:
            data = {}
        deps = data.get("dependencies")
        if isinstance(deps, dict):
            return len(deps), True
        return 0, False

    m = re.search(r"(?ms)^\[dependencies\]\s*(.*?)(?=^\[|\Z)", raw)
    if not m:
        return 0, False
    count = sum(
        1
        for line in m.group(1).splitlines()
        if line.strip() and not line.strip().startswith("#") and "=" in line
    )
    return count, True


def _candidate_manifest_dirs(root):
    dirs = [(root, "")]
    try:
        entries = sorted(os.listdir(root))
    except Exception:
        return dirs
    for d in entries:
        full_d = os.path.join(root, d)
        if (
            d.startswith(".")
            or d in SKIP_DIRS
            or d in ROOT_ONLY_SKIP_DIRS
            or os.path.islink(full_d)
            or not os.path.isdir(full_d)
        ):
            continue
        dirs.append((full_d, f"{d}/"))
        if d in ("apps", "packages"):
            try:
                sub_entries = sorted(os.listdir(full_d))
            except Exception:
                continue
            for sub in sub_entries:
                full_sub = os.path.join(full_d, sub)
                if (
                    sub.startswith(".")
                    or sub in SKIP_DIRS
                    or os.path.islink(full_sub)
                    or not os.path.isdir(full_sub)
                ):
                    continue
                dirs.append((full_sub, f"{d}/{sub}/"))
    return dirs


def scan_manifests(root):
    dep_parts = []
    has_tailwind_dep = False
    extra_token_sets = []
    seen_real_dirs = set()

    for mdir, prefix in _candidate_manifest_dirs(root):
        real_dir = os.path.realpath(mdir)
        if real_dir in seen_real_dirs or is_under_forbidden(real_dir):
            continue
        seen_real_dirs.add(real_dir)

        pkg_path = os.path.join(mdir, "package.json")
        if os.path.isfile(pkg_path) and not os.path.islink(pkg_path):
            raw = _read_text(pkg_path)
            if raw is not None:
                extra_token_sets.append(extract_tokens(raw))
                try:
                    pkg = json.loads(raw)
                    deps = pkg.get("dependencies") or {}
                    dev_deps = pkg.get("devDependencies") or {}
                    dep_parts.append(
                        f"{prefix}package.json: dependencies={len(deps)}, devDependencies={len(dev_deps)}"
                    )
                    if any(k in deps or k in dev_deps for k in TAILWIND_PKG_NAMES):
                        has_tailwind_dep = True
                except Exception:
                    pass

        req_path = os.path.join(mdir, "requirements.txt")
        if os.path.isfile(req_path) and not os.path.islink(req_path):
            raw = _read_text(req_path)
            if raw is not None:
                extra_token_sets.append(extract_tokens(raw))
                req_count = sum(
                    1
                    for line in raw.splitlines()
                    if line.strip()
                    and not line.strip().startswith("#")
                    and not line.strip().startswith("-")
                )
                dep_parts.append(f"{prefix}requirements.txt: {req_count} packages")

        pyproj_path = os.path.join(mdir, "pyproject.toml")
        if os.path.isfile(pyproj_path) and not os.path.islink(pyproj_path):
            raw = _read_text(pyproj_path)
            if raw is not None:
                extra_token_sets.append(extract_tokens(raw))
                cnt, has_sec = _parse_pyproject_deps(raw)
                if has_sec or cnt > 0:
                    dep_parts.append(f"{prefix}pyproject.toml: {cnt} dependencies")

        gomod_path = os.path.join(mdir, "go.mod")
        if os.path.isfile(gomod_path) and not os.path.islink(gomod_path):
            raw = _read_text(gomod_path)
            if raw is not None:
                extra_token_sets.append(extract_tokens(raw))
                direct, indirect, has_req = _parse_gomod_deps(raw)
                if has_req or direct > 0 or indirect > 0:
                    if indirect > 0:
                        dep_parts.append(
                            f"{prefix}go.mod: {direct} direct, {indirect} indirect"
                        )
                    else:
                        dep_parts.append(f"{prefix}go.mod: {direct} modules")

        cargo_path = os.path.join(mdir, "Cargo.toml")
        if os.path.isfile(cargo_path) and not os.path.islink(cargo_path):
            raw = _read_text(cargo_path)
            if raw is not None:
                extra_token_sets.append(extract_tokens(raw))
                cnt, has_sec = _parse_cargo_deps(raw)
                if has_sec or cnt > 0:
                    dep_parts.append(f"{prefix}Cargo.toml: {cnt} dependencies")

        for cfg_name in (
            "Makefile",
            "makefile",
            "Dockerfile",
            "docker-compose.yml",
            "docker-compose.yaml",
            "index.html",
            "vercel.json",
            "wrangler.toml",
            "Procfile",
        ):
            cfg_path = os.path.join(mdir, cfg_name)
            if os.path.isfile(cfg_path) and not os.path.islink(cfg_path):
                try:
                    if os.path.getsize(cfg_path) > 512 * 1024:
                        continue
                except OSError:
                    continue
                raw = _read_text(cfg_path)
                if raw is not None:
                    extra_token_sets.append(extract_tokens(raw))

    return dep_parts, has_tailwind_dep, extra_token_sets


def _collect_candidate_files(root):
    is_git_out, _ = run_git(root, ["rev-parse", "--is-inside-work-tree"])
    if is_git_out and is_git_out.strip() == "true":
        out, err = run_git(root, ["ls-files", "-z", "-co", "--exclude-standard"])
        if err is None and out is not None:
            entries = []
            skipped_root_dirs = set()
            seen = set()
            dir_ok_cache = {}
            for raw_rel in out.split("\0"):
                if not raw_rel:
                    continue
                rel = raw_rel.replace("\\", "/") if os.sep == "\\" else raw_rel
                if rel in seen:
                    continue
                seen.add(rel)

                parts = rel.split("/")
                if not parts or any(p in ("", ".", "..") for p in parts):
                    continue
                if len(parts) > 1 and parts[0] in ROOT_ONLY_SKIP_DIRS:
                    skipped_root_dirs.add(parts[0])
                    continue
                if any(p in SKIP_DIRS for p in parts[:-1]):
                    continue

                cur = root
                ancestors_ok = True
                for d in parts[:-1]:
                    cur = os.path.join(cur, d)
                    ok = dir_ok_cache.get(cur)
                    if ok is None:
                        ok = (
                            not os.path.islink(cur)
                            and os.path.isdir(cur)
                            and not is_under_forbidden(os.path.realpath(cur))
                        )
                        dir_ok_cache[cur] = ok
                    if not ok:
                        ancestors_ok = False
                        break
                if not ancestors_ok:
                    continue

                full_p = os.path.join(root, *parts)
                if (
                    os.path.islink(full_p)
                    or not os.path.isfile(full_p)
                    or is_under_forbidden(os.path.realpath(full_p))
                ):
                    continue

                fn = parts[-1]
                top = "." if len(parts) == 1 else parts[0]
                dir_key = "." if len(parts) == 1 else "/".join(parts[:-1])
                entries.append((full_p, rel, fn, top, dir_key))

            entries.sort(key=lambda x: x[1])
            return entries, sorted(skipped_root_dirs), True

    entries = []
    skipped_root_dirs = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        is_root = dirpath == root
        kept_dirs = []
        for d in dirnames:
            full_d = os.path.join(dirpath, d)
            if os.path.islink(full_d) or d in SKIP_DIRS:
                continue
            if is_root and d in ROOT_ONLY_SKIP_DIRS:
                skipped_root_dirs.append(d)
                continue
            if is_under_forbidden(os.path.realpath(full_d)):
                continue
            kept_dirs.append(d)
        dirnames[:] = sorted(kept_dirs)

        rel_dir = os.path.relpath(dirpath, root)
        top = "." if rel_dir == "." else rel_dir.split(os.sep)[0]
        dir_key = "." if rel_dir == "." else rel_dir.replace(os.sep, "/")

        for fn in sorted(filenames):
            full_p = os.path.join(dirpath, fn)
            if (
                os.path.islink(full_p)
                or not os.path.isfile(full_p)
                or is_under_forbidden(os.path.realpath(full_p))
            ):
                continue
            rel = os.path.relpath(full_p, root).replace(os.sep, "/")
            entries.append((full_p, rel, fn, top, dir_key))

    return entries, sorted(skipped_root_dirs), False


def walk_codebase(root):
    by_top = collections.defaultdict(lambda: {"pf": 0, "pl": 0, "tf": 0, "tl": 0})
    prod_files = []  # (lines, rel, ext)
    test_files = []  # (lines, rel, ext)
    css_files = []   # (lines, rel)
    oversized_files = []  # (size_bytes, rel)
    dir_code_counts = collections.Counter()
    tailwind_config_found = False

    debt_totals = collections.Counter()
    debt_file_counts = collections.Counter()
    debt_per_file = []

    prod_doc_freq = collections.Counter()
    test_doc_freq = collections.Counter()
    self_mentioned_stems = {}

    skip_test_files = 0
    skip_test_hits = 0
    mock_test_files = 0
    tmp_test_files = 0

    entries, skipped_root_dirs, used_git = _collect_candidate_files(root)

    for full_p, rel, fn, top, dir_key in entries:
        if fn.startswith("tailwind.config.") or fn == "tailwind.css":
            tailwind_config_found = True
        if fn in LOCK_FILES or fn.endswith(SKIP_SUFFIXES):
            continue
        ext = os.path.splitext(fn)[1].lower()
        if ext not in CODE_EXTS:
            continue

        try:
            file_size = os.path.getsize(full_p)
        except OSError:
            continue
        if file_size > MAX_CODE_FILE_BYTES:
            oversized_files.append((file_size, rel))
            continue

        content = _read_text(full_p)
        if content is None:
            continue

        line_count = len(content.splitlines())
        dir_code_counts[dir_key] += 1

        tokens = extract_tokens(content)

        if is_test_file(rel, fn):
            for t in tokens:
                test_doc_freq[t] += 1
            by_top[top]["tf"] += 1
            by_top[top]["tl"] += line_count
            test_files.append((line_count, rel, ext))

            sk = len(TEST_SKIP_RE.findall(content))
            if sk:
                skip_test_files += 1
                skip_test_hits += sk
            if MOCK_RE.search(content):
                mock_test_files += 1
            if REAL_TMP_RE.search(content):
                tmp_test_files += 1
        elif ext in CSS_EXTS:
            for t in tokens:
                prod_doc_freq[t] += 1
            css_files.append((line_count, rel))
            if TAILWIND_CSS_RE.search(content):
                tailwind_config_found = True
        else:
            for t in tokens:
                prod_doc_freq[t] += 1
            by_top[top]["pf"] += 1
            by_top[top]["pl"] += line_count
            prod_files.append((line_count, rel, ext))
            stem = os.path.splitext(fn)[0]
            self_mentioned_stems[rel] = stem in tokens

            c_leg = len(re.findall(r"legacy", content, re.IGNORECASE))
            c_dep = len(re.findall(r"deprecated", content, re.IGNORECASE))
            c_fix = len(re.findall(r"\bFIXME\b", content))
            c_hck = len(re.findall(r"\bHACK\b", content))
            c_tod = len(re.findall(r"\bTODO\b", content))

            for k, v in (
                ("legacy", c_leg),
                ("deprecated", c_dep),
                ("FIXME", c_fix),
                ("HACK", c_hck),
                ("TODO", c_tod),
            ):
                if v:
                    debt_totals[k] += v
                    debt_file_counts[k] += 1

            focus = c_leg + c_dep + c_fix + c_hck
            if focus:
                debt_per_file.append((focus, c_leg, c_dep, c_fix, c_hck, c_tod, rel))

    return {
        "by_top": by_top,
        "prod_files": prod_files,
        "test_files": test_files,
        "css_files": css_files,
        "oversized_files": oversized_files,
        "used_git_ls_files": used_git,
        "dir_code_counts": dir_code_counts,
        "skipped_root_dirs": skipped_root_dirs,
        "tailwind_config_found": tailwind_config_found,
        "debt_totals": debt_totals,
        "debt_file_counts": debt_file_counts,
        "debt_per_file": debt_per_file,
        "prod_doc_freq": prod_doc_freq,
        "test_doc_freq": test_doc_freq,
        "self_mentioned_stems": self_mentioned_stems,
        "skip_test_files": skip_test_files,
        "skip_test_hits": skip_test_hits,
        "mock_test_files": mock_test_files,
        "tmp_test_files": tmp_test_files,
    }


def print_size_section(root, metrics, dep_parts):
    prod_files = metrics["prod_files"]
    test_files = metrics["test_files"]
    css_files = metrics["css_files"]
    prod_total_files = len(prod_files)
    prod_total_lines = sum(x[0] for x in prod_files)
    test_total_files = len(test_files)
    test_total_lines = sum(x[0] for x in test_files)

    print(f"=== Code Health Scan: {root} ===")
    if has_code_health_ledger(root):
        print("体检台账: 根目录存在 CODE_HEALTH.md（防锚定：请先独立完成代码复核，最后一步再读取对照）")
    else:
        print("体检台账: 根目录暂无 CODE_HEALTH.md")
    print("\n[1] 体量与胖文件")
    ratio = (test_total_lines / prod_total_lines * 100.0) if prod_total_lines else 0.0
    print(f"业务代码 (不含样式): {prod_total_files} files / {prod_total_lines:,} lines")
    print(f"测试代码: {test_total_files} files / {test_total_lines:,} lines (测试/业务行数比: {ratio:.1f}%)")

    b_lt200 = sum(1 for n, _, _ in prod_files if n < 200)
    b_200 = sum(1 for n, _, _ in prod_files if 200 <= n < 500)
    b_500 = sum(1 for n, _, _ in prod_files if 500 <= n < 1000)
    b_1000 = sum(1 for n, _, _ in prod_files if n >= 1000)
    print(f"业务文件行数分布: <200={b_lt200}, 200-499={b_200}, 500-999={b_500}, >=1000={b_1000}")

    if css_files:
        css_total_lines = sum(x[0] for x in css_files)
        print(f"样式文件 (CSS/SCSS/LESS): {len(css_files)} files / {css_total_lines:,} lines")

    if dep_parts:
        shown = dep_parts[:6]
        extra = f" | ... (+{len(dep_parts) - 6} more)" if len(dep_parts) > 6 else ""
        print("依赖统计: " + " | ".join(shown) + extra)

    if metrics["skipped_root_dirs"]:
        print("已跳过根目录: " + ", ".join(sorted(metrics["skipped_root_dirs"])))

    oversized = metrics.get("oversized_files") or []
    if oversized:
        oversized_sorted = sorted(oversized, reverse=True)
        preview = ", ".join(
            f"{rel} ({size / (1024 * 1024):.1f}MB)"
            for size, rel in oversized_sorted[:5]
        )
        extra = f" (+{len(oversized_sorted) - 5} more)" if len(oversized_sorted) > 5 else ""
        limit_mb = MAX_CODE_FILE_BYTES / (1024 * 1024)
        print(
            f"已跳过超大代码文件 (>{limit_mb:g}MB, 疑似 dump/bundle): "
            f"{len(oversized_sorted)} 个 -> {preview}{extra}"
        )

    print("顶层目录分布 (按业务行数 Top 8):")
    top_sorted = sorted(
        metrics["by_top"].items(),
        key=lambda kv: (kv[1]["pl"], kv[1]["tl"]),
        reverse=True,
    )[:8]
    for k, v in top_sorted:
        print(
            f"  {k:15s}: prod={v['pf']:3d} files / {v['pl']:6d} lines | "
            f"test={v['tf']:3d} files / {v['tl']:6d} lines"
        )

    print("业务胖文件 Top 12:")
    for n, rel, _ in sorted(prod_files, reverse=True)[:12]:
        tag = " [>=1000]" if n >= 1000 else (" [>=500]" if n >= 500 else "")
        print(f"  {n:6d}  {rel}{tag}")


def _collect_git_stats(root, recent_n, prod_line_map):
    is_git_out, _ = run_git(root, ["rev-parse", "--is-inside-work-tree"])
    if not is_git_out or is_git_out.strip() != "true":
        return {"is_git": False}

    git_top, _ = run_git(root, ["rev-parse", "--show-toplevel"])
    git_prefix = ""
    if git_top:
        top_real = os.path.realpath(git_top.strip())
        if root != top_real and root.startswith(top_real + os.sep):
            git_prefix = os.path.relpath(root, top_real).replace(os.sep, "/") + "/"

    def to_target_rel(git_path):
        p = git_path.strip()
        if git_prefix:
            if not p.startswith(git_prefix):
                return None
            return p[len(git_prefix):]
        return p

    log_raw, e_log = run_git(
        root,
        [
            "log",
            "--no-merges",
            "--date=short",
            "--name-only",
            "--pretty=format:%x1e%h%x1f%ad%x1f%s",
            "--",
            ".",
        ],
    )
    truncated_by_timeout = False
    timeout_note = None
    if e_log == "timeout":
        fallback_n = max(recent_n, 200)
        log_raw, e_fallback = run_git(
            root,
            [
                "log",
                "--no-merges",
                "-n",
                str(fallback_n),
                "--date=short",
                "--name-only",
                "--pretty=format:%x1e%h%x1f%ad%x1f%s",
                "--",
                ".",
            ],
        )
        truncated_by_timeout = True
        if e_fallback == "timeout":
            timeout_note = "  (提示: git log 超时，以下部分统计可能不完整)"
        elif e_fallback is not None:
            timeout_note = "  (提示: git log 降级重试失败，以下部分统计可能不完整)"
        else:
            timeout_note = f"  (提示: 全历史 git log 超时，已退化为仅统计最近 {fallback_n} 次提交)"

    records = _parse_git_log_records(log_raw)
    if not records and not truncated_by_timeout:
        any_dates, e_any = run_git(
            root, ["log", "-n", "1", "--format=%ad", "--date=short", "--", "."]
        )
        if e_any == "timeout":
            empty_reason = "timeout"
        elif any_dates and any_dates.strip():
            empty_reason = "merges_only"
        else:
            empty_reason = "no_commits"
        return {"is_git": True, "empty_reason": empty_reason}

    live_prod_set = set(prod_line_map.keys())
    dates = [dt for _, dt, _, _ in records if dt]
    prefixes = collections.Counter()
    for _, _, s, _ in records:
        if ":" in s:
            p = s.split(":", 1)[0].split("(", 1)[0].strip().lower()
            prefixes[p if len(p) <= 12 and p.isalpha() else "other"] += 1
        elif s:
            prefixes["other"] += 1

    all_churn = collections.Counter()
    recent_prod_churn = collections.Counter()
    recent_health_churn = collections.Counter()
    recent_commits_with_prod = 0
    recent_commits_with_both = 0
    recent_health_commits = 0
    health_commit_count = 0
    latest_health = None
    commits_since_health_total = 0
    commits_since_health_prod = 0
    commit_flags = []
    seen_non_health_prod = False
    tail_health_streak = 0

    for idx, (h, dt, subj, raw_files) in enumerate(records):
        is_health = is_health_commit(subj)
        if is_health:
            health_commit_count += 1
            if latest_health is None:
                latest_health = (idx, h, dt, subj)

        unique_rels = set()
        for line in raw_files:
            rel = to_target_rel(line)
            if rel:
                unique_rels.add(rel)

        has_prod = False
        has_test = False
        for rf in unique_rels:
            if rf in live_prod_set:
                if is_health:
                    if idx < recent_n:
                        recent_health_churn[rf] += 1
                else:
                    all_churn[rf] += 1
                    if idx < recent_n:
                        recent_prod_churn[rf] += 1
            if is_tracked_code_rel(rf):
                if is_test_file(rf, os.path.basename(rf)):
                    has_test = True
                elif os.path.splitext(rf)[1].lower() not in CSS_EXTS:
                    has_prod = True

        commit_flags.append((dt, is_health, has_prod))

        if not seen_non_health_prod:
            if is_health:
                tail_health_streak += 1
            elif has_prod:
                seen_non_health_prod = True

        if latest_health is None and not is_health:
            commits_since_health_total += 1
            if has_prod:
                commits_since_health_prod += 1

        if idx < recent_n:
            if is_health:
                recent_health_commits += 1
            elif has_prod:
                recent_commits_with_prod += 1
                if has_test:
                    recent_commits_with_both += 1

    ledger_date = read_latest_ledger_date(root)
    use_ledger_anchor = bool(
        ledger_date and (latest_health is None or ledger_date > latest_health[2])
    )
    if use_ledger_anchor:
        upper_bound = latest_health[0] if latest_health is not None else len(commit_flags)
        commits_since_health_total = sum(
            1 for dt, is_h, _ in commit_flags[:upper_bound] if not is_h and dt > ledger_date
        )
        commits_since_health_prod = sum(
            1
            for dt, is_h, has_p in commit_flags[:upper_bound]
            if not is_h and has_p and dt > ledger_date
        )

    top10_all = all_churn.most_common(10)
    top10_recent = recent_prod_churn.most_common(10)
    top10_all_set = {f for f, _ in top10_all}
    hotspots = []
    for rel, lines in prod_line_map.items():
        if lines >= 500:
            ac = all_churn.get(rel, 0)
            rc = recent_prod_churn.get(rel, 0)
            if (rel in top10_all_set and ac >= 5) or rc >= 3:
                hotspots.append((lines, ac, rc, recent_health_churn.get(rel, 0), rel))
    hotspots.sort(key=lambda x: (x[2], x[1], x[0]), reverse=True)

    return {
        "is_git": True,
        "empty_reason": None,
        "truncated_by_timeout": truncated_by_timeout,
        "timeout_note": timeout_note,
        "records": records,
        "dates": dates,
        "prefixes": prefixes,
        "health_commit_count": health_commit_count,
        "latest_health": latest_health,
        "ledger_date": ledger_date,
        "use_ledger_anchor": use_ledger_anchor,
        "commits_since_health_total": commits_since_health_total,
        "commits_since_health_prod": commits_since_health_prod,
        "tail_health_streak": tail_health_streak,
        "top10_all": top10_all,
        "top10_recent": top10_recent,
        "hotspots": hotspots,
        "recent_commits_with_prod": recent_commits_with_prod,
        "recent_commits_with_both": recent_commits_with_both,
        "recent_health_commits": recent_health_commits,
    }


def _print_cooldown_notice(tail_health_streak, commits_since_health_prod):
    if tail_health_streak >= 2:
        print(
            f"[冷却期预警] 已连续 {tail_health_streak} 次体检/整改提交且期间无新增业务代码"
            f"（冷却阈值 >= {COOLDOWN_PROD_COMMITS} 次新增业务提交）；"
            "建议直接停手封口，禁止继续循环全仓体检。"
        )
    elif commits_since_health_prod < COOLDOWN_PROD_COMMITS:
        print(
            f"[冷却期提示] 距上次体检仅新增 {commits_since_health_prod} 次业务提交"
            f"（建议 >= {COOLDOWN_PROD_COMMITS} 次后再常规体检）；"
            "若非定点复核刚改高风险 diff，建议暂停全仓体检。"
        )


def _print_git_section(stats, recent_n):
    print("\n[2] Git 修改热点")
    if not stats["is_git"]:
        print("非 Git 仓库，跳过 Git 提交与热点统计。")
        return

    empty_reason = stats.get("empty_reason")
    if empty_reason == "timeout":
        print("  (提示: git log 超时，以下部分统计可能不完整)")
        return
    if empty_reason == "merges_only":
        print("Git 仓库仅有合并提交（无非 merge 提交记录）。")
        return
    if empty_reason == "no_commits":
        print("Git 仓库暂无提交记录。")
        return

    if stats["timeout_note"]:
        print(stats["timeout_note"])

    dates = stats["dates"]
    if dates:
        scope_note = " (受超时限制仅含近期)" if stats["truncated_by_timeout"] else ""
        print(
            f"提交总数 (不含 merge){scope_note}: {len(dates)} | "
            f"时间跨度: {min(dates)} .. {max(dates)}"
        )

    prefixes = stats["prefixes"]
    if prefixes:
        prefix_str = ", ".join(f"{k}={v}" for k, v in prefixes.most_common(8))
        print(f"提交类型分布 Top 8: {prefix_str}")

    use_ledger_anchor = stats["use_ledger_anchor"]
    latest_health = stats["latest_health"]
    ledger_date = stats["ledger_date"]
    commits_since_prod = stats["commits_since_health_prod"]
    commits_since_total = stats["commits_since_health_total"]
    health_commit_count = stats["health_commit_count"]

    if use_ledger_anchor:
        if latest_health is not None:
            _, lh_hash, lh_date, _ = latest_health
            print(
                f"上次体检记录 (台账 CODE_HEALTH.md): {ledger_date}"
                f"（晚于最近 health 提交 {lh_date} {lh_hash}） | "
                f"其后新增业务提交: {commits_since_prod} 次 (总提交 {commits_since_total} 次) | "
                f"历史 health 提交共 {health_commit_count} 次 (已从热点统计中剔除)"
            )
        else:
            print(
                f"上次体检记录 (台账 CODE_HEALTH.md): {ledger_date}（暂无 health 提交） | "
                f"其后新增业务提交: {commits_since_prod} 次 (总提交 {commits_since_total} 次)"
            )
    elif latest_health is not None:
        _, lh_hash, lh_date, lh_subj = latest_health
        subj_preview = lh_subj if len(lh_subj) <= 60 else lh_subj[:57] + "..."
        print(
            f'上次体检记录 (health): {lh_date} {lh_hash} "{subj_preview}" | '
            f"其后新增业务提交: {commits_since_prod} 次 (总提交 {commits_since_total} 次) | "
            f"历史 health 提交共 {health_commit_count} 次 (已从热点统计中剔除)"
        )
    else:
        print("上次体检记录 (health): 暂无带 (health)/[health] 标记的提交")

    if use_ledger_anchor or latest_health is not None:
        _print_cooldown_notice(stats["tail_health_streak"], commits_since_prod)

    excl_note = " (不含 health 提交)" if health_commit_count > 0 else ""
    print(f"全历史修改频次 Top 10 现存业务文件{excl_note}:")
    if stats["top10_all"]:
        for f, c in stats["top10_all"]:
            print(f"  {c:4d}x  {f}")
    else:
        print("  无非 health 业务修改记录。")

    print(f"最近 {recent_n} 次提交修改频次 Top 10 现存业务文件{excl_note}:")
    if stats["top10_recent"]:
        for f, c in stats["top10_recent"]:
            print(f"  {c:4d}x  {f}")
    else:
        print("  无非 health 业务修改记录。")

    hotspot_scope = "不含 health 提交; " if health_commit_count > 0 else ""
    print(f"交叉热点预警 ({hotspot_scope}行数>=500 且 进入全历史Top10且>=5次 或 近期修改>=3次):")
    if stats["hotspots"]:
        for lines, ac, rc, rhc, rel in stats["hotspots"]:
            h_note = f" (+近期体检重构 {rhc}x，不计入预警)" if rhc > 0 else ""
            print(f"  {rel}: {lines} lines | 全历史 {ac}x | 近期 {rc}x{h_note}")
    else:
        print("  无命中文件。")

    records = stats["records"]
    if records:
        print("最近 10 条提交:")
        for h, _, subj, _ in records[:10]:
            print(f"  {h} {subj}")


def analyze_git_section(root, recent_n, prod_line_map):
    stats = _collect_git_stats(root, recent_n, prod_line_map)
    _print_git_section(stats, recent_n)
    if not stats["is_git"] or stats.get("empty_reason") is not None:
        return stats["is_git"], 0, 0, 0
    return (
        True,
        stats["recent_commits_with_prod"],
        stats["recent_commits_with_both"],
        stats["recent_health_commits"],
    )


def _find_orphan_candidates(prod_files, prod_doc_freq, test_doc_freq, self_mentioned_stems):
    if len(prod_files) <= 3:
        return []
    orphans = []
    for lines, rel, ext in prod_files:
        if ext in ORPHAN_SKIP_EXTS:
            continue
        parts = rel.split("/")
        if parts[0] in ORPHAN_SKIP_TOP_DIRS or "/migrations/" in ("/" + rel):
            continue
        stem = os.path.splitext(parts[-1])[0]
        stem_low = stem.lower()
        if (
            len(stem) < 3
            or stem_low in ENTRY_STEMS
            or "[" in stem
            or "]" in stem
            or stem.startswith("+")
            or stem_low.endswith((".config", ".stories", ".story"))
        ):
            continue
        prod_refs = prod_doc_freq.get(stem, 0) - (
            1 if self_mentioned_stems.get(rel, False) else 0
        )
        if prod_refs <= 0:
            orphans.append((lines, rel, test_doc_freq.get(stem, 0)))
    orphans.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return orphans[:8]


def _find_duplicate_basenames(prod_files):
    groups = collections.defaultdict(list)
    for lines, rel, _ in prod_files:
        fn = os.path.basename(rel)
        stem_low = os.path.splitext(fn)[0].lower()
        if stem_low in BOILERPLATE_DUP_STEMS:
            continue
        groups[fn.lower()].append((lines, rel))

    dups = []
    for fn_low, items in groups.items():
        dirs = {os.path.dirname(rel) for _, rel in items}
        if len(dirs) >= 2:
            items_sorted = sorted(items, key=lambda x: (x[0], x[1]), reverse=True)
            dups.append((len(items), items_sorted[0][0], fn_low, items_sorted))
    dups.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return dups[:8]


def _find_empty_dirs(root, limit=20):
    empty_dirs = []
    for sub in COMMON_CODE_ROOTS:
        base = os.path.join(root, sub)
        if (
            not os.path.isdir(base)
            or os.path.islink(base)
            or is_under_forbidden(os.path.realpath(base))
        ):
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            raw_dirnames = list(dirnames)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in SKIP_DIRS
                and not os.path.islink(os.path.join(dirpath, d))
                and not is_under_forbidden(os.path.realpath(os.path.join(dirpath, d)))
            )
            real_files = [fn for fn in filenames if fn != ".DS_Store"]
            if not raw_dirnames and not real_files:
                empty_dirs.append(os.path.relpath(dirpath, root).replace(os.sep, "/"))
                if len(empty_dirs) >= limit:
                    return empty_dirs
    return empty_dirs


def print_debt_section(root, metrics, has_tailwind_dep):
    print("\n[3] 债务与退场痕迹")
    debt_totals = metrics["debt_totals"]
    debt_file_counts = metrics["debt_file_counts"]
    summary_parts = [
        f"{k}: {debt_totals[k]} hits ({debt_file_counts[k]} files)"
        for k in ("legacy", "deprecated", "FIXME", "HACK", "TODO")
    ]
    print(
        "业务代码兼容/债务词命中（仅作线索，需人工区分在役兼容与可删死代码）: "
        + " | ".join(summary_parts)
    )
    if metrics["debt_per_file"]:
        print("legacy/deprecated/FIXME/HACK 命中集中 Top 5 业务文件:")
        for focus, leg, dep, fix, hck, _, rel in sorted(
            metrics["debt_per_file"], reverse=True
        )[:5]:
            print(
                f"  {focus:3d} hits (legacy={leg}, deprecated={dep}, FIXME={fix}, HACK={hck})  {rel}"
            )

    orphans = _find_orphan_candidates(
        metrics["prod_files"],
        metrics["prod_doc_freq"],
        metrics["test_doc_freq"],
        metrics["self_mentioned_stems"],
    )
    has_skipped_orphan_ext = any(ext in ORPHAN_SKIP_EXTS for _, _, ext in metrics["prod_files"])
    print("疑似零引用孤岛文件 Top 8（仅作冷线索，需排除框架路由/动态加载/独立入口）:")
    if orphans:
        for lines, rel, test_refs in orphans:
            note = f" [仅被 {test_refs} 个测试文件引用]" if test_refs > 0 else ""
            print(f"  {lines:5d} lines  {rel}{note}")
        if has_skipped_orphan_ext:
            print("  (已跳过 Go 等按包导入语言的文件名孤岛初筛)")
    else:
        if has_skipped_orphan_ext:
            print("  无明显孤岛线索（已跳过 Go 等按包导入语言的文件名孤岛初筛）。")
        else:
            print("  无明显孤岛线索。")

    dups = _find_duplicate_basenames(metrics["prod_files"])
    print("跨目录同名业务文件 Top 8（重复实现/双轨线索）:")
    if dups:
        for cnt, _, fn_low, items in dups:
            preview = ", ".join(f"{rel} ({lines}L)" for lines, rel in items[:4])
            if len(items) > 4:
                preview += f" (+{len(items) - 4} more)"
            print(f"  {cnt:2d}x  {fn_low}: {preview}")
    else:
        print("  无跨目录同名业务文件。")

    empty_dirs = _find_empty_dirs(root, limit=20)

    print(f"代码根目录下空目录 ({len(empty_dirs)} 个, 上限20):")
    if empty_dirs:
        for ed in sorted(empty_dirs):
            print("  " + ed)
    else:
        print("  无空目录。")

    crowded = [(cnt, d) for d, cnt in metrics["dir_code_counts"].items() if cnt >= 80]
    print("扁平拥挤目录预警 (单目录直接平铺代码文件>=80):")
    if crowded:
        for cnt, d in sorted(crowded, reverse=True):
            print(f"  {cnt:4d} files  {d}/")
    else:
        print("  无平铺>=80个文件的目录。")

    large_hand_css = [
        (lines, rel)
        for lines, rel in metrics["css_files"]
        if lines >= 500 and os.path.basename(rel) != "tailwind.css"
    ]
    if large_hand_css:
        if has_tailwind_dep:
            print("样式双轨提示: 检测到 Tailwind 配置/依赖，同时存在 >=500 行的手写样式:")
        else:
            print("超大样式文件 (>=500 lines):")
        for lines, rel in sorted(large_hand_css, reverse=True):
            print(f"  {lines:5d} lines  {rel}")


def print_test_section(metrics, is_git, recent_n, recent_prod, recent_both, recent_health=0):
    print("\n[4] 测试真实度初筛")
    test_total_files = len(metrics["test_files"])
    test_total_lines = sum(x[0] for x in metrics["test_files"])
    print(f"测试文件: {test_total_files} files / {test_total_lines:,} lines")
    print(
        f"跳过测试 (.skip / @skip): {metrics['skip_test_hits']} 处 "
        f"(分布在 {metrics['skip_test_files']} 个测试文件)"
    )
    print(
        f"Mock/Stub 命中: {metrics['mock_test_files']}/{test_total_files} 个测试文件"
        f"（其中含真实 tmpdir IO: {metrics['tmp_test_files']} 个，纯逻辑/前端项目为 0 属正常）"
    )
    if is_git:
        excl = f"（已排除 {recent_health} 次 health 提交）" if recent_health > 0 else ""
        if recent_prod:
            pct = recent_both / recent_prod * 100.0
            print(
                f"最近 {recent_n} 次提交中改过业务代码的共 {recent_prod} 次{excl}，"
                f"其中同步改动测试 {recent_both} 次 ({pct:.1f}%)"
            )
        else:
            print(f"最近 {recent_n} 次提交中无非 health 业务代码改动{excl}。" if excl else f"最近 {recent_n} 次提交中无业务代码改动。")


def main():
    parser = argparse.ArgumentParser(description="Read-only codebase health metrics scanner")
    parser.add_argument("target_dir", nargs="?", default=".", help="Target project directory")
    parser.add_argument("--recent", type=int, default=30, help="Number of recent commits to analyze")
    args = parser.parse_args()

    raw_abs = os.path.abspath(os.path.expanduser(args.target_dir))
    if is_under_forbidden(raw_abs):
        print("Error: target path is inside a restricted directory.", file=sys.stderr)
        return 2

    if not os.path.isdir(raw_abs):
        print(f"Error: directory not found: {raw_abs}", file=sys.stderr)
        return 1

    root = os.path.realpath(raw_abs)
    if is_under_forbidden(root):
        print("Error: resolved target path is inside a restricted directory.", file=sys.stderr)
        return 2

    recent_n = max(1, args.recent)
    metrics = walk_codebase(root)
    dep_parts, has_tailwind_dep, extra_token_sets = scan_manifests(root)
    for tset in extra_token_sets:
        for t in tset:
            metrics["prod_doc_freq"][t] += 1
    has_tailwind_dep = has_tailwind_dep or metrics["tailwind_config_found"]

    print_size_section(root, metrics, dep_parts)
    prod_line_map = {rel: lines for lines, rel, _ in metrics["prod_files"]}
    is_git, recent_prod, recent_both, recent_health = analyze_git_section(
        root, recent_n, prod_line_map
    )
    print_debt_section(root, metrics, has_tailwind_dep)
    print_test_section(metrics, is_git, recent_n, recent_prod, recent_both, recent_health)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
