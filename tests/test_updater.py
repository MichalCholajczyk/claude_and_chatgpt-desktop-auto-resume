"""The update check: which version on GitHub is the newest, whether this copy has it, and
installing it. GitHub and git are stand-ins here; the data has the shape the API gave on 8.12."""
import copy
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest.mock import patch

import updater

PAGE = "https://github.com/MichalCholajczyk/claude_and_chatgpt-desktop-auto-resume/releases/tag/"
RELEASES = [
    dict(tag_name="v.0.7.1", draft=False, prerelease=False, html_url=PAGE + "v.0.7.1",
         body="Changelog:\r\n- Fixed: ChatGPT conversations are resumed after the usage limit again.\r\n\r\n"
              "Thanks for letting me know when you find some bugs."),
    dict(tag_name="v0.7", draft=False, prerelease=False, html_url=PAGE + "v0.7",
         body="Changelog:\r\n-fixed program not seeing main chat after making subagents to this chat"),
    dict(tag_name="v.0.42069", draft=False, prerelease=False, html_url=PAGE + "v.0.42069",
         body="- works with the new Claude UI (Desktop 2.37)"),
    dict(tag_name="v0.4", draft=False, prerelease=False, html_url=PAGE + "v0.4", body="-other bugfixes"),
]
# In the order the API lists them (not by date, not by number).
TAGS = [{"name": name, "commit": {"sha": sha}} for name, sha in (
    ("v0.213769", "ca816e695552d7a9df76d910a9a2eb742d49d142"),
    ("v.0.42069", "613fc62042aeaf794441d5fdce2ade90df818a4e"),
    ("v0.2137", "83405bb2892c9a0ff4da03289d49e35b1adde7cd"),
    ("v0.213", "ddbe30318dd21175feb332cee09e5bc21de7a56d"),
    ("v0.21", "a8c78c0ca546bbbe024996c79af6d06b4b87e5c9"),
    ("v.0.7.1", "d5bc0143496b8dbc9de9ce4476ad295adb01bd8b"),
    ("v0.7", "f51fa78d3cfe96ef3273fdd4350a0c76fcc30972"),
    ("v.0.7", "f51fa78d3cfe96ef3273fdd4350a0c76fcc30972"),
    ("v0.4", "895c21740f012b5179c8a2e1d9a0d339fc177d4c"),
    ("v0.2", "ebc39bb4a02534dad30ddf161e7f5b5dff6040fa"))]
NEWEST_SHA = "d5bc0143496b8dbc9de9ce4476ad295adb01bd8b"
# `git tag --merged HEAD` in a copy at v.0.7: git sorts the names, "." before digits.
MERGED_AT_0_7 = "v.0.42069\nv.0.7\nv0.2\nv0.21\nv0.213\nv0.2137\nv0.213769\nv0.4\nv0.7\n"


def api(releases=RELEASES, tags=TAGS, commits=None):
    """GitHub's API as updater.latest() asks it."""
    def get(url):
        path = url[len(updater.API):]
        if path == "/releases?per_page=100":
            return copy.deepcopy(releases)
        if path == "/tags?per_page=100":
            return copy.deepcopy(tags)
        if path.startswith("/commits/"):
            return {"commit": {"message": commits[path[len("/commits/"):]]}}
        raise AssertionError("unexpected request: " + url)
    return get


class FakeGit:
    """git in a copy of the program: `contains` is the exit code of `merge-base --is-ancestor`
    (0: the commit is in the history, 1: it isn't, 128: git doesn't know it)."""

    def __init__(self, contains=1, merged=MERGED_AT_0_7, missing=False, fail=None):
        self.contains, self.merged, self.missing, self.fail = contains, merged, missing, fail or {}
        self.calls = []

    def __call__(self, root, *args, timeout=60):
        self.calls.append(args)
        if self.missing:
            raise FileNotFoundError(2, "The system cannot find the file specified", "git")
        if args[0] in self.fail:
            return subprocess.CompletedProcess(args, 1, "", self.fail[args[0]])
        if args[0] == "merge-base":
            return subprocess.CompletedProcess(args, self.contains, "", "")
        if args[0] == "tag":
            return subprocess.CompletedProcess(args, 0, self.merged, "")
        return subprocess.CompletedProcess(args, 0, "", "")


def zip_of(files, top="claude_and_chatgpt-desktop-auto-resume-v.0.7.1/"):
    """A ZIP the way GitHub serves a tag: everything inside one folder."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, text in files.items():
            archive.writestr(top + path, text)
    return buffer.getvalue()


class Folder(unittest.TestCase):
    def folder(self, git=False):
        """An empty copy of the program, with a .git folder when `git`."""
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        if git:
            os.mkdir(os.path.join(root, ".git"))
        return root

    def write(self, root, path, text):
        full = os.path.join(root, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, root, path):
        with open(os.path.join(root, *path.split("/")), encoding="utf-8") as f:
            return f.read()


class VersionTests(unittest.TestCase):
    def test_versions_order_like_the_tag_history(self):
        history = ["v0.2", "v0.21", "v0.213", "v0.2137", "v0.213769", "v0.4", "v.0.42069", "v.0.7", "v.0.7.1"]
        as_listed = [t["name"] for t in TAGS if t["name"] != "v0.7"]
        self.assertEqual(sorted(as_listed, key=updater.version_key), history)
        self.assertEqual(updater.version_key("v0.7"), updater.version_key("v.0.7"))
        self.assertIsNone(updater.version_key("latest"))
        self.assertIsNone(updater.version_key("v1.0-beta"))


class LatestTests(unittest.TestCase):
    def test_latest_is_the_newest_release_with_its_notes(self):
        self.assertEqual(updater.latest(api()), dict(
            tag="v.0.7.1", sha=NEWEST_SHA, url=PAGE + "v.0.7.1",
            notes="Changelog:\n- Fixed: ChatGPT conversations are resumed after the usage limit again.\n\n"
                  "Thanks for letting me know when you find some bugs."))

    def test_a_tag_without_a_release_brings_its_commit_message(self):
        tags = TAGS + [{"name": "v.0.8", "commit": {"sha": "8" * 40}}]
        newest = updater.latest(api(tags=tags, commits={"8" * 40: "Faster scans (v.0.8)\r\n\r\nDetails.\r\n"}))
        self.assertEqual(newest, dict(tag="v.0.8", sha="8" * 40, url=PAGE + "v.0.8",
                                      notes="Faster scans (v.0.8)\n\nDetails."))

    def test_drafts_and_prereleases_do_not_count(self):
        releases = RELEASES + [dict(tag_name="v.0.9", draft=False, prerelease=True, html_url=PAGE + "v.0.9",
                                    body="beta")]
        tags = TAGS + [{"name": "v.0.9", "commit": {"sha": "9" * 40}}]
        self.assertEqual(updater.latest(api(releases, tags))["tag"], "v.0.7.1")


class CheckTests(Folder):
    def test_git_copy_is_current_when_the_release_commit_is_in_its_history(self):
        root = self.folder(git=True)
        # v.0.7.1 still says v.0.7 in its code; git knows better.
        self.assertIsNone(updater.check(root, "v.0.7", get=api(), run=FakeGit(contains=0)))
        for code in (1, 128):
            newest, have = updater.check(root, "v.0.7", get=api(), run=FakeGit(contains=code))
            self.assertEqual((newest["tag"], newest["sha"], have), ("v.0.7.1", NEWEST_SHA, "v.0.7"))

    def test_copy_without_git_compares_numbers(self):
        root = self.folder()
        git = FakeGit()
        newest, have = updater.check(root, "v.0.7", get=api(), run=git)
        self.assertEqual((newest["tag"], have), ("v.0.7.1", "v.0.7"))
        with open(os.path.join(root, updater.MARKER), "w", encoding="utf-8") as f:
            f.write("v.0.7.1\n")
        self.assertIsNone(updater.check(root, "v.0.7", get=api(), run=git))
        os.remove(os.path.join(root, updater.MARKER))
        self.assertIsNone(updater.check(root, "v.0.8", get=api(), run=git))     # a copy ahead of GitHub
        self.assertEqual(git.calls, [])

    def test_git_missing_falls_back_to_numbers(self):
        root = self.folder(git=True)
        newest, have = updater.check(root, "v.0.7", get=api(), run=FakeGit(missing=True))
        self.assertEqual((newest["tag"], have), ("v.0.7.1", "v.0.7"))
        self.assertIsNone(updater.check(root, "v.0.7.1", get=api(), run=FakeGit(missing=True)))

    def test_git_that_will_not_work_here_goes_by_the_numbers(self):
        """git refuses a folder of another owner ("dubious ownership") with the same code as an
        unknown commit: that must not read as "behind" at every start."""
        root = self.folder(git=True)
        git = FakeGit(fail={"rev-parse": "fatal: detected dubious ownership in repository"})
        self.assertIsNone(updater.check(root, "v.0.7.1", get=api(), run=git))
        newest, have = updater.check(root, "v.0.7", get=api(), run=git)
        self.assertEqual((newest["tag"], have), ("v.0.7.1", "v.0.7"))
        self.assertNotIn("merge-base", [args[0] for args in git.calls])


class UpdateTests(Folder):
    NEWEST = dict(tag="v.0.7.1", sha=NEWEST_SHA, notes="", url=PAGE + "v.0.7.1")

    def test_git_update_fetches_the_tag_and_fast_forwards(self):
        git = FakeGit()
        updater.update(self.folder(git=True), self.NEWEST, run=git, download=self.fail)
        # Forced (+), so a tag moved on GitHub still arrives where an older copy of it is.
        self.assertEqual(git.calls, [
            ("fetch", "--no-tags", "https://github.com/MichalCholajczyk/claude_and_chatgpt-desktop-auto-resume.git",
             "+refs/tags/v.0.7.1:refs/tags/v.0.7.1"),
            ("merge", "--ff-only", NEWEST_SHA)])

    def test_git_refusal_is_reported_with_gits_reason(self):
        refusal = ("error: Your local changes to the following files would be overwritten by merge:\n"
                   "\tapp/chatgpt_automation.py\n"
                   "Please commit your changes or stash them before you merge.\nAborting\n")
        with self.assertRaises(updater.UpdateError) as caught:
            updater.update(self.folder(git=True), self.NEWEST, run=FakeGit(fail={"merge": refusal}),
                           download=self.fail)
        self.assertIn("would be overwritten by merge", str(caught.exception))
        self.assertIn("app/chatgpt_automation.py", str(caught.exception))

    def test_git_missing_on_update_is_an_update_error(self):
        with self.assertRaises(updater.UpdateError) as caught:
            updater.update(self.folder(git=True), self.NEWEST, run=FakeGit(missing=True), download=self.fail)
        self.assertEqual(str(caught.exception), "git is not installed")

    def test_a_file_that_cannot_be_replaced_stops_the_update_before_it_starts(self):
        """A read-only or locked file: copying would go on past it and leave old and new
        files mixed. Nothing may change instead."""
        root = self.folder()
        self.write(root, "app/claude_auto_continue.py", "old")
        self.write(root, "Main.bat", "@echo old")
        locked = os.path.join(root, "Main.bat")
        os.chmod(locked, stat.S_IREAD)
        self.addCleanup(os.chmod, locked, stat.S_IWRITE | stat.S_IREAD)
        with self.assertRaises(updater.UpdateError):
            updater.update(root, self.NEWEST, run=self.fail,
                           download=lambda url: zip_of({"app/claude_auto_continue.py": "new", "Main.bat": "@echo new"}))
        self.assertEqual(self.read(root, "app/claude_auto_continue.py"), "old")
        self.assertEqual(self.read(root, "Main.bat"), "@echo old")
        self.assertFalse(os.path.exists(os.path.join(root, updater.MARKER)))

    def test_a_new_version_that_cannot_start_says_why(self):
        """Before the restart: does the new version import? A release that needs a package
        Main.bat hasn't installed yet must not just vanish."""
        calls = []

        def run(command, **kw):
            calls.append((command, kw["cwd"]))
            return subprocess.CompletedProcess(command, self.code, "", self.stderr)
        self.code, self.stderr = 1, "Traceback (most recent call last):\n  ...\nModuleNotFoundError: No module named 'foo'\n"
        self.assertEqual(updater.can_start("claude_auto_continue", "C:\\AR\\app", run=run),
                         "ModuleNotFoundError: No module named 'foo'")
        self.assertEqual(calls, [([sys.executable, "-c", "import claude_auto_continue"], "C:\\AR\\app")])
        self.code, self.stderr = 0, ""
        self.assertIsNone(updater.can_start("claude_auto_continue", "C:\\AR\\app", run=run))

        def hangs(command, **kw):
            raise subprocess.TimeoutExpired(command, 120)
        self.assertIn("timed out", updater.can_start("claude_auto_continue", "C:\\AR\\app", run=hangs))

    def test_many_failed_files_make_one_short_reason(self):
        failures = [(f"src{i}", f"dst{i}", f"[Errno 13] Permission denied: 'dst{i}'") for i in range(57)]
        with patch.object(updater.shutil, "copytree", side_effect=shutil.Error(failures)), \
                self.assertRaises(updater.UpdateError) as caught:
            updater.update(self.folder(), self.NEWEST, run=self.fail,
                           download=lambda url: zip_of({"app/claude_auto_continue.py": "new"}))
        self.assertLess(len(str(caught.exception)), 200)
        self.assertIn("Permission denied: 'dst0'", str(caught.exception))
        self.assertIn("57", str(caught.exception))

    def test_zip_update_replaces_program_files_and_keeps_settings(self):
        root = self.folder()
        self.write(root, "app/claude_auto_continue.py", "old")
        self.write(root, "auto_continue_config.json", '{"language": "pl"}')
        urls = []

        def download(url):
            urls.append(url)
            return zip_of({"app/claude_auto_continue.py": "new", "Main.bat": "@echo new"})
        updater.update(root, self.NEWEST, run=self.fail, download=download)
        self.assertEqual(urls, ["https://github.com/MichalCholajczyk/claude_and_chatgpt-desktop-auto-resume"
                                "/archive/refs/tags/v.0.7.1.zip"])
        self.assertEqual(self.read(root, "app/claude_auto_continue.py"), "new")
        self.assertEqual(self.read(root, "Main.bat"), "@echo new")
        self.assertEqual(self.read(root, "auto_continue_config.json"), '{"language": "pl"}')
        self.assertEqual(self.read(root, updater.MARKER).strip(), "v.0.7.1")

    def test_zip_that_is_not_auto_resume_changes_nothing(self):
        root = self.folder()
        self.write(root, "app/claude_auto_continue.py", "old")
        with self.assertRaises(updater.UpdateError):
            updater.update(root, self.NEWEST, run=self.fail,
                           download=lambda url: zip_of({"README.md": "something else"}))
        self.assertEqual(os.listdir(root), ["app"])
        self.assertEqual(self.read(root, "app/claude_auto_continue.py"), "old")

    def test_broken_download_changes_nothing(self):
        root = self.folder()
        self.write(root, "app/claude_auto_continue.py", "old")

        def offline(url):
            raise urllib.error.URLError("[Errno 11001] getaddrinfo failed")
        for download in (lambda url: b"<html>rate limited</html>", offline):
            with self.assertRaises(updater.UpdateError):
                updater.update(root, self.NEWEST, run=self.fail, download=download)
        self.assertEqual(os.listdir(root), ["app"])
        self.assertEqual(self.read(root, "app/claude_auto_continue.py"), "old")


if __name__ == "__main__":
    unittest.main()
