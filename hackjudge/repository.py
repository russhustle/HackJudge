"""Read bounded static evidence from a public Git repository."""

import os
import re
import signal
import subprocess
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from hackjudge.inputs import canonical_repo_url
from hackjudge.security import SECRET_CONTENT

CLONE_SECONDS = 30
MAX_REPO_BYTES = 48 * 1024 * 1024
MAX_TREE_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 48_000
MAX_CONTEXT_BYTES = 36_000
MAX_FILES = 22
MAX_BLOB_READS = 64
MAX_TREE_PATHS = 240
MAX_LINES = 140

EXCLUDED_DIRS = {
    ".aws", ".git", ".next", ".terraform", ".venv", "build", "coverage", "dist",
    "generated", "node_modules", "site-packages", "target", "vendor", "vendors", "venv",
    "third_party", "__pycache__", "bower_components",
}
SECRET_NAME = re.compile(
    r"(^|[._-])(?:secret|secrets|credentials|private[-_]?key|service[-_]?account|"
    r"terraform\.tfstate)([._-]|$)", re.I,
)
MANIFESTS = {
    "package.json", "pyproject.toml", "setup.py", "setup.cfg", "pipfile", "gemfile",
    "go.mod", "cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts", "dockerfile",
    "compose.yaml", "docker-compose.yml", "docker-compose.yaml", "cdk.json", "samconfig.toml",
}
INFRA_NAMES = {
    "template.yml", "template.yaml", "template.json", "serverless.yml", "serverless.yaml",
    "cloudformation.yml", "cloudformation.yaml", "cloudformation.json", "amplify.yml", "appspec.yml",
}
SOURCE_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".kts",
    ".rb", ".cs", ".fs", ".php", ".swift", ".dart", ".sh", ".html", ".vue", ".svelte", ".sql",
    ".ipynb", ".cpp", ".c", ".h", ".scala", ".r", ".ps1",
}
TEXT_SUFFIXES = SOURCE_SUFFIXES | {".md", ".mdx", ".rst", ".txt", ".toml", ".yml", ".yaml", ".json", ".tf", ".hcl", ".xml"}
ENTRY_NAMES = {"app", "main", "index", "handler", "lambda_function", "server", "api", "cli", "backend"}


class RepositoryError(Exception):
    """A sanitized error safe to show to an organizer."""


@dataclass(frozen=True)
class EvidenceFile:
    path: str
    kind: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Evidence:
    commit: str
    tree: tuple[str, ...]
    files: tuple[EvidenceFile, ...]

    def prompt_data(self) -> dict:
        return {
            "commit": self.commit,
            "sampled_file_tree": self.tree,
            "excerpts": [
                {"path": item.path, "kind": item.kind, "lines": item.lines}
                for item in self.files
            ],
        }


def _git_env(directory: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
    return env | {
        "HOME": str(directory), "XDG_CONFIG_HOME": str(directory),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_LFS_SKIP_SMUDGE": "1", "GIT_PROTOCOL_FROM_USER": "0",
    }


def _run_git(
    directory: Path, *args: str, seconds: int = 5, output_limit: int = 4096,
    monitor_repo: bool = False,
) -> bytes:
    command = [
        "git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
        "-c", "http.followRedirects=false", "-c", "credential.helper=",
        "-c", "fetch.unpackLimit=1", "-c", "core.hooksPath=disabled-hooks",
        "-c", "gc.auto=0", *args,
    ]
    start = time.monotonic()
    try:
        with open(directory / "git.stdout", "w+b") as output, subprocess.Popen(
            command, cwd=directory, env=_git_env(directory), stdout=output,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name == "posix",
        ) as process:
            try:
                while True:
                    code = process.poll()
                    if os.fstat(output.fileno()).st_size > output_limit:
                        raise RepositoryError("Git inspection exceeded its output limit.")
                    if monitor_repo and _repository_size(directory / "repo.git") > MAX_REPO_BYTES:
                        raise RepositoryError("Repository exceeded the 48 MiB clone limit.")
                    if code is not None:
                        break
                    if time.monotonic() - start >= seconds:
                        raise RepositoryError("Git clone or inspection timed out.")
                    time.sleep(0.04)
            finally:
                if process.poll() is None:
                    try:
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                    except ProcessLookupError:
                        pass
                    process.wait()
            if code:
                if monitor_repo:
                    raise RepositoryError("Git could not clone the repository. Check that it is public and reachable.")
                raise RepositoryError("Git could not read the requested repository evidence.")
            output.seek(0)
            return output.read(output_limit + 1)
    except FileNotFoundError:
        raise RepositoryError("Git is required and must be on PATH.") from None
    except OSError:
        raise RepositoryError("Git could not access temporary storage.") from None


def _repository_size(root: Path) -> int:
    total = 0
    for directory, _, filenames in os.walk(root):
        for filename in filenames:
            try:
                total += (Path(directory) / filename).stat().st_size
            except FileNotFoundError:
                continue
            if total > MAX_REPO_BYTES:
                return total
    return total


def _classify(path: PurePosixPath) -> str | None:
    name = path.name.lower()
    directories = set(part.lower() for part in path.parts[:-1])
    if (
        directories & EXCLUDED_DIRS or any(SECRET_NAME.search(part) for part in directories)
        or name.startswith((".env", "id_rsa", "id_ed25519"))
        or SECRET_NAME.search(name) or name.endswith((
            ".pem", ".key", ".p12", ".pfx", ".tfstate", ".tfstate.backup", ".tfvars", ".tfvars.json",
            ".lock", ".min.js", ".min.css", ".map", ".generated.ts", "_pb2.py",
        ))
        or name in {".npmrc", ".pypirc", ".netrc", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml"}
    ):
        return None
    if name == "readme" or name.startswith("readme."):
        return "readme"
    if name in INFRA_NAMES or path.suffix.lower() in {".tf", ".hcl"} or (
        directories & {"infra", "infrastructure", "cdk", "sam", "terraform", "cloudformation"}
        and path.suffix.lower() in TEXT_SUFFIXES
    ):
        return "infrastructure"
    if name in MANIFESTS or (name.startswith("requirements") and name.endswith(".txt")):
        return "manifest"
    if (
        directories & {"test", "tests", "__tests__", "spec"}
        or name.startswith(("test_", "test-"))
        or re.search(r"[._](test|spec)\.", name)
    ) and path.suffix.lower() in TEXT_SUFFIXES:
        return "test"
    if path.suffix.lower() in SOURCE_SUFFIXES:
        return "source"
    if path.suffix.lower() in TEXT_SUFFIXES:
        return "text"
    return None


def _tree_entries(tree: bytes) -> list[tuple[str, str, str, int]]:
    entries = []
    for record in tree.split(b"\x00"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, kind, oid, size = metadata.decode("ascii").split()
        if mode not in {"100644", "100755"} or kind != "blob":
            continue
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if (
            len(path) > 320 or path != path.strip() or any(ord(char) < 32 or ord(char) == 127 for char in path)
            or SECRET_CONTENT.search(path)
        ):
            continue
        category = _classify(PurePosixPath(path))
        if category:
            entries.append((path, category, oid, int(size)))
    return entries


def _sample(directory: Path, entries: list[tuple[str, str, str, int]]) -> tuple[EvidenceFile, ...]:
    groups = defaultdict(deque)
    for entry in sorted(entries, key=lambda item: (
        PurePosixPath(item[0]).stem.lower() not in ENTRY_NAMES,
        item[0].count("/"), item[0].casefold(), item[0],
    )):
        if 0 < entry[3] <= MAX_FILE_BYTES:
            groups[entry[1]].append(entry)
    remaining = MAX_CONTEXT_BYTES
    files = []
    categories = ("readme", "source", "infrastructure", "manifest", "test", "text")
    seen = set()
    while any(groups.values()) and len(files) < MAX_FILES and len(seen) < MAX_BLOB_READS and remaining > 250:
        for category in categories:
            group = groups[category]
            if not group or len(files) >= MAX_FILES or len(seen) >= MAX_BLOB_READS or remaining <= 250:
                continue
            path, _, oid, size = group.popleft()
            if oid in seen:
                continue
            seen.add(oid)
            blob = _run_git(directory, "--git-dir=repo.git", "cat-file", "blob", oid, output_limit=size)
            if b"\x00" in blob or blob.startswith(b"version https://git-lfs.github.com/spec/v1"):
                continue
            try:
                content = blob.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if SECRET_CONTENT.search(content):
                continue
            lines = []
            allowance = min(remaining, 6500 if category == "readme" and not files else 3600)
            allowance -= len(path.encode("utf-8"))
            for line in content.removesuffix("\n").split("\n")[:MAX_LINES]:
                line = line.removesuffix("\r")
                cost = len(line.encode("utf-8")) + 1
                if cost > allowance:
                    break
                lines.append(line)
                allowance -= cost
            if lines and any(line.strip() for line in lines):
                files.append(EvidenceFile(path, category, tuple(lines)))
                remaining -= sum(len(line.encode("utf-8")) + 1 for line in lines) + len(path.encode("utf-8"))
    return tuple(files)


def inspect_repository(url: str) -> Evidence:
    canonical = canonical_repo_url(url)
    with TemporaryDirectory(prefix="hackjudge-") as temp:
        directory = Path(temp)
        _run_git(
            directory, "clone", "--bare", "--depth=1", "--single-branch", "--no-tags",
            "--no-recurse-submodules", "--template=", "--", f"{canonical}.git", "repo.git",
            seconds=CLONE_SECONDS, monitor_repo=True,
        )
        commit = _run_git(directory, "--git-dir=repo.git", "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
        tree = _run_git(directory, "--git-dir=repo.git", "ls-tree", "-rlz", commit, output_limit=MAX_TREE_BYTES)
        entries = _tree_entries(tree)
        files = _sample(directory, entries)
        omitted = {path for path, _, _, size in entries if size > MAX_FILE_BYTES}
        paths = tuple(path for path, _, _, _ in entries if path not in omitted)[:MAX_TREE_PATHS]
        return Evidence(commit, paths, files)
