# -*- coding: utf-8 -*-
"""Is there a newer Auto-Resume on GitHub, and installing it.

When its window opens, the program asks GitHub for the releases and tags of its repository.
The newest is the one with the highest number. The numbers read like decimals, as every tag
so far does: v0.213769 < v0.4 < v.0.42069 < v.0.7 < v.0.7.1. A copy made with git has the
newest when the newest tag's commit is in its history. A copy from a ZIP (or one whose git
can't run) goes by the higher of the number its last update wrote down and VERSION in the
code. VERSION alone can lag behind: a release made on GitHub left v.0.7.1 saying v.0.7.

No Tk in here: claude_auto_continue.App shows the dialog and calls check() and update().
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from decimal import Decimal

REPO = "MichalCholajczyk/claude_and_chatgpt-desktop-auto-resume"
API = "https://api.github.com/repos/" + REPO
MARKER = "installed_version.txt"      # beside Main.bat: what the last update from a ZIP installed
HEADERS = {"User-Agent": "Auto-Resume update check", "Accept": "application/vnd.github+json"}

_NUMBER = re.compile(r"v?\.?(\d+)(?:\.(\d+))?((?:\.\d+)*)", re.I)


def version_key(tag):
    """Sort key of a tag; None when the tag is no version number. The second number reads
    as decimals, 0.213769 < 0.4 < 0.42069 < 0.7, so 0.10 comes before 0.9."""
    match = _NUMBER.fullmatch(tag.strip())
    if not match:
        return None
    major, minor, rest = match.groups()
    return (int(major), Decimal("0." + (minor or "0")), *(int(n) for n in rest.split(".")[1:]))


def fetch_json(url, timeout=8):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as response:
        return json.load(response)


def latest(get=fetch_json):
    """The newest version on GitHub as dict(tag, sha, notes, url); None when there is none.
    Releases and bare tags both count, the tags of drafts and pre-releases don't. The notes
    are the release's description; a bare tag brings its commit's message instead."""
    releases = get(API + "/releases?per_page=100")
    hidden = {r["tag_name"] for r in releases if r.get("draft") or r.get("prerelease")}
    published = {r["tag_name"]: r for r in releases if r["tag_name"] not in hidden}
    found = []
    for tag in get(API + "/tags?per_page=100"):
        key = version_key(tag["name"])
        if key is not None and tag["name"] not in hidden:
            # On equal numbers (v0.7 and v.0.7) the one with a release wins: it has notes.
            found.append((key, tag["name"] in published, tag["name"], tag["commit"]["sha"]))
    if not found:
        return None
    _, released, name, sha = max(found)
    if released:
        notes, url = published[name].get("body") or "", published[name]["html_url"]
    else:
        notes = get(f"{API}/commits/{sha}")["commit"]["message"]
        url = f"https://github.com/{REPO}/releases/tag/{name}"
    return dict(tag=name, sha=sha, notes=notes.replace("\r\n", "\n").strip(), url=url)


def run_git(root, *args, timeout=60):
    """git in the program's folder: no console window, never a password prompt."""
    return subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def is_git_copy(root):
    return os.path.exists(os.path.join(root, ".git"))


def _usable_git(root, run):
    """A git copy whose git runs here. git that is missing, or that refuses the folder (one of
    another owner: "dubious ownership"), answers like an unknown commit, which would read as
    "behind" at every start."""
    if not is_git_copy(root):
        return False
    try:
        return run(root, "rev-parse", "HEAD").returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _numbered(root, version):
    """The version of a copy without usable git: the higher of what its last update wrote
    down and VERSION (a copy unpacked by hand over an older one may have the newer VERSION)."""
    names = [version]
    try:
        with open(os.path.join(root, MARKER), encoding="utf-8") as f:
            names.append(f.read().strip())
    except OSError:
        pass
    names = [name for name in names if version_key(name) is not None]
    return max(names, key=version_key) if names else version


def installed_version(root, version, run=run_git):
    """The version this copy has, as the dialog names it: in a git copy the highest tag in
    its history."""
    if _usable_git(root, run):
        names = [n for n in run(root, "tag", "--merged", "HEAD").stdout.split() if version_key(n) is not None]
        if names:
            return max(names, key=version_key)
    return _numbered(root, version)


def is_current(root, version, newest, run=run_git):
    if _usable_git(root, run):
        return run(root, "merge-base", "--is-ancestor", newest["sha"], "HEAD").returncode == 0
    have = version_key(_numbered(root, version))
    return have is not None and have >= version_key(newest["tag"])


def check(root, version, get=fetch_json, run=run_git):
    """(newest, installed) when GitHub has a newer Auto-Resume than this copy, else None.
    Not reaching GitHub raises (OSError, ValueError): the caller logs it."""
    newest = latest(get)
    if newest is None or is_current(root, version, newest, run):
        return None
    return newest, installed_version(root, version, run)


class UpdateError(Exception):
    """Why the new version could not be installed, as the dialog shows it."""


def fetch_bytes(url, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]}),
                                timeout=timeout) as response:
        return response.read()


def update(root, newest, run=run_git, download=fetch_bytes):
    """Install `newest` (from check()) over this copy; UpdateError says why when it can't.
    Settings and logs are never touched: git doesn't track them and the ZIP doesn't hold them."""
    if is_git_copy(root):
        _update_git(root, newest, run)
    else:
        _update_zip(root, newest, download)


def _update_git(root, newest, run):
    """Fetch the tag straight from GitHub and fast-forward to it. Where that would overwrite
    changes of yours, or your history went its own way, git refuses and changes nothing."""
    tag = f"refs/tags/{newest['tag']}"
    # "+": a tag moved on GitHub still replaces the older copy of it a clone may have.
    for args in (("fetch", "--no-tags", f"https://github.com/{REPO}.git", f"+{tag}:{tag}"),
                 ("merge", "--ff-only", newest["sha"])):
        try:
            done = run(root, *args)
        except FileNotFoundError as exc:
            raise UpdateError("git is not installed") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise UpdateError(f"git {args[0]}: {exc}") from exc
        if done.returncode:
            raise UpdateError((done.stderr or done.stdout).strip() or f"git {args[0]} failed ({done.returncode})")


def _update_zip(root, newest, download):
    """Download the tag's ZIP, make sure it is Auto-Resume, copy it over this copy and write
    down its version, which VERSION in the code may not have."""
    try:
        data = download(f"https://github.com/{REPO}/archive/refs/tags/{newest['tag']}.zip")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                archive.extractall(folder)      # drops ".." and absolute paths from the names
            entries = os.listdir(folder)
            source = os.path.join(folder, entries[0]) if len(entries) == 1 else folder
            if not os.path.isfile(os.path.join(source, "app", "claude_auto_continue.py")):
                raise UpdateError("the download is not Auto-Resume")
            _check_writable(source, root)
            shutil.copytree(source, root, dirs_exist_ok=True)
        with open(os.path.join(root, MARKER), "w", encoding="utf-8") as f:
            f.write(newest["tag"] + "\n")
    except shutil.Error as exc:                 # one (source, target, reason) per file it could not copy
        failed = exc.args[0] if exc.args and isinstance(exc.args[0], list) else []
        raise UpdateError(f"{failed[0][2]} ({len(failed)} files not copied)" if failed else str(exc)) from exc
    except (OSError, zipfile.BadZipFile) as exc:
        raise UpdateError(str(exc)) from exc


def can_start(module, app_dir, run=subprocess.run):
    """None when the installed version imports cleanly, else why not (its last error line),
    say a release needs a package Main.bat hasn't installed yet. Asked before the restart,
    so the program doesn't just vanish."""
    try:
        done = run([sys.executable, "-c", f"import {module}"], cwd=app_dir, capture_output=True,
                   encoding="utf-8", errors="replace", timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if done.returncode == 0:
        return None
    lines = (done.stderr or "").strip().splitlines()
    return lines[-1] if lines else f"exit code {done.returncode}"


def _check_writable(source, root):
    """Fail before anything is copied when a file can't be replaced (read-only, locked, a
    folder Windows protects): copytree would go on past it and leave old and new mixed."""
    with tempfile.TemporaryFile(dir=root):
        pass
    for folder, _, files in os.walk(source):
        for name in files:
            target = os.path.join(root, os.path.relpath(os.path.join(folder, name), source))
            if os.path.exists(target):
                open(target, "r+b").close()
