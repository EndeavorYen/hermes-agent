"""Tests for hermes backup and import commands."""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import warnings
import zipfile
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _advance_backup_clock(seconds: float = 1.1) -> None:
    """Skew hermes_cli.backup's datetime forward instead of sleeping.

    Snapshot ids have 1-second resolution; tests that need two distinct
    timestamps previously slept >1s. This installs (once) a datetime shim in
    the backup module whose now() adds a cumulative offset, then bumps it.
    """
    import datetime as _dt

    import hermes_cli.backup as _backup

    shim = getattr(_backup.datetime, "_hermes_test_shim", None)
    if shim is None:
        class _ShimDatetime(_dt.datetime):
            _hermes_test_shim = True
            _offset = _dt.timedelta(0)

            @classmethod
            def now(cls, tz=None):  # noqa: D102
                return _dt.datetime.now(tz) + cls._offset

        _backup.datetime = _ShimDatetime
        shim = _ShimDatetime
    else:
        shim = _backup.datetime
    shim._offset += _dt.timedelta(seconds=seconds)


def _make_hermes_tree(root: Path) -> None:
    """Create a realistic ~/.hermes directory structure for testing."""
    (root / "config.yaml").write_text("model:\n  provider: openrouter\n")
    (root / ".env").write_text("OPENROUTER_API_KEY=sk-test-123\n")
    for db_name in ("memory_store.db", "hermes_state.db"):
        with sqlite3.connect(root / db_name) as conn:
            conn.execute("CREATE TABLE sample (value TEXT)")
            conn.execute("INSERT INTO sample VALUES ('test')")

    # Sessions
    (root / "sessions").mkdir(exist_ok=True)
    (root / "sessions" / "abc123.json").write_text("{}")

    # Skills
    (root / "skills").mkdir(exist_ok=True)
    (root / "skills" / "my-skill").mkdir()
    (root / "skills" / "my-skill" / "SKILL.md").write_text("# My Skill\n")

    # Skins
    (root / "skins").mkdir(exist_ok=True)
    (root / "skins" / "cyber.yaml").write_text("name: cyber\n")

    # Cron
    (root / "cron").mkdir(exist_ok=True)
    (root / "cron" / "jobs.json").write_text("[]")

    # Memories
    (root / "memories").mkdir(exist_ok=True)
    (root / "memories" / "notes.json").write_text("{}")

    # Profiles
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles" / "coder").mkdir()
    (root / "profiles" / "coder" / "config.yaml").write_text("model:\n  provider: anthropic\n")
    (root / "profiles" / "coder" / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-123\n")

    # hermes-agent repo (should be EXCLUDED)
    (root / "hermes-agent").mkdir(exist_ok=True)
    (root / "hermes-agent" / "run_agent.py").write_text("# big file\n")
    (root / "hermes-agent" / ".git").mkdir()
    (root / "hermes-agent" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")

    # __pycache__ (should be EXCLUDED)
    (root / "plugins").mkdir(exist_ok=True)
    (root / "plugins" / "__pycache__").mkdir()
    (root / "plugins" / "__pycache__" / "mod.cpython-312.pyc").write_bytes(b"\x00")

    # PID files (should be EXCLUDED)
    (root / "gateway.pid").write_text("12345")

    # Logs (should be included)
    (root / "logs").mkdir(exist_ok=True)
    (root / "logs" / "agent.log").write_text("log line\n")


def _symlink_file_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable in test environment: {exc}")


# ---------------------------------------------------------------------------
# _should_exclude tests
# ---------------------------------------------------------------------------

class TestShouldExclude:
    def test_excludes_hermes_agent(self):
        from hermes_cli.backup import _should_exclude
        assert _should_exclude(Path("hermes-agent/run_agent.py"))
        assert _should_exclude(Path("hermes-agent/.git/HEAD"))


    def test_excludes_backups_dir(self):
        """backups/ is excluded so pre-update backups don't nest exponentially."""
        from hermes_cli.backup import _should_exclude
        assert _should_exclude(Path("backups/pre-update-2026-04-27-063400.zip"))

    def test_excludes_sqlite_sidecars(self):
        """SQLite WAL/SHM/journal sidecars must not ship alongside the
        safe-copied .db — pairing a fresh snapshot with stale sidecar state
        produces a torn restore."""
        from hermes_cli.backup import _should_exclude
        assert _should_exclude(Path("state.db-wal"))
        assert _should_exclude(Path("state.db-shm"))
        assert _should_exclude(Path("state.db-journal"))
        assert _should_exclude(Path("memory_store.db-wal"))
        # The .db itself is still included (and safe-copied separately)
        assert not _should_exclude(Path("state.db"))


# ---------------------------------------------------------------------------
# Backup tests
# ---------------------------------------------------------------------------

class TestBackup:


    def test_db_snapshots_staged_beside_output_zip(self, tmp_path, monkeypatch):
        """SQLite staging temp files must be created on the output zip's
        filesystem (dir=out_path.parent), NOT the system /tmp default — a
        small tmpfs there silently drops large DBs from the backup (#35376)."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        _make_hermes_tree(hermes_home)

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        out_dir = tmp_path / "external-drive"
        out_dir.mkdir()
        out_zip = out_dir / "backup.zip"
        args = Namespace(output=str(out_zip))

        import hermes_cli.backup as backup_mod
        staged_dirs = []
        real_ntf = backup_mod.tempfile.NamedTemporaryFile

        def _spy(*a, **kw):
            staged_dirs.append(kw.get("dir"))
            return real_ntf(*a, **kw)

        monkeypatch.setattr(backup_mod.tempfile, "NamedTemporaryFile", _spy)
        backup_mod.run_backup(args)

        # At least one .db was staged, and every staging call targeted the
        # output zip's directory rather than the system temp default.
        assert staged_dirs, "no SQLite snapshot was staged"
        assert all(d == str(out_dir) for d in staged_dirs), staged_dirs

    def test_pre_update_db_snapshots_staged_beside_output_zip(self, tmp_path, monkeypatch):
        """The pre-update/pre-migration zip path (_write_full_zip_backup) must
        also stage SQLite snapshots beside its output zip, not in /tmp."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        _make_hermes_tree(hermes_home)

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        out_zip = hermes_home / "backups" / "pre-update-test.zip"
        out_zip.parent.mkdir(parents=True, exist_ok=True)

        import hermes_cli.backup as backup_mod
        staged_dirs = []
        real_ntf = backup_mod.tempfile.NamedTemporaryFile

        def _spy(*a, **kw):
            staged_dirs.append(kw.get("dir"))
            return real_ntf(*a, **kw)

        monkeypatch.setattr(backup_mod.tempfile, "NamedTemporaryFile", _spy)
        result = backup_mod._write_full_zip_backup(out_zip, hermes_home)

        assert result is not None
        assert staged_dirs, "no SQLite snapshot was staged"
        assert all(d == str(out_zip.parent) for d in staged_dirs), staged_dirs






    def test_skips_symlinked_files(self, tmp_path, monkeypatch):
        """Backup must not dereference symlinks and leak files outside HERMES_HOME."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        _make_hermes_tree(hermes_home)
        outside = tmp_path / "outside-secret.txt"
        outside.write_text("outside secret\n")
        _symlink_file_or_skip(hermes_home / "skills" / "outside-link.txt", outside)

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        out_zip = tmp_path / "backup.zip"
        args = Namespace(output=str(out_zip))

        from hermes_cli.backup import run_backup
        run_backup(args)

        with zipfile.ZipFile(out_zip, "r") as zf:
            names = zf.namelist()
            assert "skills/outside-link.txt" not in names
            assert all(zf.read(name) != b"outside secret\n" for name in names)


# ---------------------------------------------------------------------------
# _validate_backup_zip tests
# ---------------------------------------------------------------------------

class TestValidateBackupZip:
    def _make_zip(self, zip_path: Path, filenames: list[str]) -> None:
        with zipfile.ZipFile(zip_path, "w") as zf:
            for name in filenames:
                zf.writestr(name, "dummy")

    def test_state_db_passes(self, tmp_path):
        """A zip containing state.db is accepted as a valid Hermes backup."""
        from hermes_cli.backup import _validate_backup_zip
        zip_path = tmp_path / "backup.zip"
        self._make_zip(zip_path, ["state.db", "sessions/abc.json"])
        with zipfile.ZipFile(zip_path, "r") as zf:
            ok, reason = _validate_backup_zip(zf)
        assert ok, reason


# ---------------------------------------------------------------------------
# Import tests
# ---------------------------------------------------------------------------

class TestImport:
    def _make_backup_zip(self, zip_path: Path, files: dict[str, str | bytes]) -> None:
        """Create a test zip with given files."""
        with zipfile.ZipFile(zip_path, "w") as zf:
            for name, content in files.items():
                if isinstance(content, bytes):
                    zf.writestr(name, content)
                else:
                    zf.writestr(name, content)







    def test_preserves_per_profile_gateway_state(self, tmp_path, monkeypatch):
        """The skip is matched by basename, so a named profile's
        gateway_state.json (profiles/<name>/gateway_state.json) is preserved
        the same way the root profile's is."""
        hermes_home = tmp_path / ".hermes"
        (hermes_home / "profiles" / "coder").mkdir(parents=True)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        live_state = '{"gateway_state": "running"}'
        (hermes_home / "profiles" / "coder" / "gateway_state.json").write_text(live_state)

        zip_path = tmp_path / "backup.zip"
        self._make_backup_zip(zip_path, {
            "config.yaml": "model: test\n",
            "profiles/coder/config.yaml": "model: anthropic\n",
            "profiles/coder/gateway_state.json": '{"gateway_state": "stopped"}',
        })

        args = Namespace(zipfile=str(zip_path), force=True)

        from hermes_cli.backup import run_import
        run_import(args)

        # Profile config is restored, but its live gateway state is preserved.
        assert (hermes_home / "profiles" / "coder" / "config.yaml").read_text() == "model: anthropic\n"
        assert (
            hermes_home / "profiles" / "coder" / "gateway_state.json"
        ).read_text() == live_state

    def test_preserves_runtime_pid_and_process_files(self, tmp_path, monkeypatch):
        """gateway.pid / cron.pid / gateway.lock / processes.json from a backup
        reference the source machine's process namespace and must never be
        written over the target's."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        # Live runtime files belonging to the target's own processes.
        (hermes_home / "gateway.pid").write_text("4242")
        (hermes_home / "processes.json").write_text('{"live": true}')

        zip_path = tmp_path / "backup.zip"
        self._make_backup_zip(zip_path, {
            "config.yaml": "model: test\n",
            "gateway.pid": "9999",
            "cron.pid": "8888",
            "gateway.lock": "7777",
            "processes.json": '{"stale": true}',
        })

        args = Namespace(zipfile=str(zip_path), force=True)

        from hermes_cli.backup import run_import
        run_import(args)

        # Live runtime files are untouched; the backup's foreign ones never land.
        assert (hermes_home / "gateway.pid").read_text() == "4242"
        assert (hermes_home / "processes.json").read_text() == '{"live": true}'
        # cron.pid / gateway.lock had no live copy and were not seeded.
        assert not (hermes_home / "cron.pid").exists()
        assert not (hermes_home / "gateway.lock").exists()



    @pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions only")
    def test_restores_secret_files_with_0600_perms(self, tmp_path, monkeypatch):
        """Secret files must end up at 0600 after restore (zipfile drops mode bits)."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        zip_path = tmp_path / "backup.zip"
        self._make_backup_zip(zip_path, {
            "config.yaml": "model: openrouter\n",
            ".env": "OPENROUTER_API_KEY=sk-secret\n",
            "auth.json": '{"providers": {"nous": "token"}}',
            "state.db": b"SQLite format 3\x00",
            "profiles/coder/.env": "ANTHROPIC_API_KEY=sk-ant-secret\n",
        })

        args = Namespace(zipfile=str(zip_path), force=True)

        from hermes_cli.backup import run_import
        run_import(args)

        for rel in (".env", "auth.json", "state.db", "profiles/coder/.env"):
            mode = (hermes_home / rel).stat().st_mode & 0o777
            assert mode == 0o600, f"{rel} restored with mode {oct(mode)}, expected 0o600"

    def test_strips_single_snapshot_directory_prefix(self, tmp_path, monkeypatch):
        """A quick-snapshot directory archive restores into HERMES_HOME itself."""
        hermes_home = tmp_path / "destination"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        prefix = "20260809-110451-pre-v2026.8.3"
        zip_path = tmp_path / "snapshot.zip"
        self._make_backup_zip(
            zip_path,
            {
                f"{prefix}/config.yaml": "model:\n  provider: openrouter\n",
                f"{prefix}/.env": "HERMES_SAFE_MODE=1\n",
                f"{prefix}/state.db": b"SQLite format 3\x00",
            },
        )

        from hermes_cli.backup import run_import

        run_import(Namespace(zipfile=str(zip_path), force=True))

        assert (hermes_home / "config.yaml").read_text() == (
            "model:\n  provider: openrouter\n"
        )
        assert not (hermes_home / prefix).exists()


class TestImportArchiveValidation:
    @staticmethod
    def _snapshot_tree(root: Path) -> list[tuple[str, str, bytes | str | None]]:
        snapshot = []
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                snapshot.append((relative, "symlink", os.readlink(path)))
            elif path.is_file():
                snapshot.append((relative, "file", path.read_bytes()))
            else:
                snapshot.append((relative, "directory", None))
        return snapshot

    @staticmethod
    def _write_members(
        zip_path: Path,
        members: list[tuple[str, str | bytes, int | None]],
    ) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(zip_path, "w") as zf:
                for name, content, file_type in members:
                    if file_type is None:
                        zf.writestr(name, content)
                        continue
                    info = zipfile.ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = (file_type | 0o600) << 16
                    zf.writestr(info, content)

    def _assert_rejected_without_writes(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        members: list[tuple[str, str | bytes, int | None]],
    ) -> None:
        zip_path = tmp_path / "archive.zip"
        self._write_members(zip_path, members)
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from hermes_cli.backup import run_import

        before = self._snapshot_tree(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))

        assert exc_info.value.code == 1
        assert self._snapshot_tree(tmp_path) == before

    @pytest.mark.parametrize(
        "members",
        [
            [("wrapper/../config.yaml", "model: {}\n", None)],
            [("C:/config.yaml", "model: {}\n", None)],
            [(r"C:\config.yaml", "model: {}\n", None)],
            [(r"\\server\share\config.yaml", "model: {}\n", None)],
            [("/config.yaml", "model: {}\n", None)],
            [("./config.yaml", "model: {}\n", None)],
            [("wrapper//config.yaml", "model: {}\n", None)],
        ],
        ids=[
            "dotdot",
            "windows-drive-posix",
            "windows-drive-backslash",
            "unc",
            "leading-slash",
            "dot-segment",
            "empty-segment",
        ],
    )
    def test_rejects_noncanonical_member_names_without_writes(
        self, tmp_path, monkeypatch, members
    ):
        self._assert_rejected_without_writes(tmp_path, monkeypatch, members)

    def test_rejects_nul_member_name_without_writes(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        self._write_members(
            zip_path,
            [("wrapper/xconfig.yaml", "model: {}\n", None)],
        )
        safe_name = b"wrapper/xconfig.yaml"
        unsafe_name = b"wrapper/\0config.yaml"
        archive = zip_path.read_bytes()
        assert archive.count(safe_name) == 2
        zip_path.write_bytes(archive.replace(safe_name, unsafe_name))

        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from hermes_cli.backup import run_import

        before = self._snapshot_tree(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot_tree(tmp_path) == before

    @pytest.mark.parametrize(
        "members",
        [
            [
                ("wrapper/config.yaml", "first\n", None),
                ("wrapper/config.yaml", "second\n", None),
            ],
            [
                ("wrapper/config.yaml", "first\n", None),
                ("wrapper/./config.yaml", "second\n", None),
            ],
            [
                ("wrapper/config.yaml", "first\n", None),
                ("wrapper/CONFIG.YAML", "second\n", None),
            ],
            [
                ("wrapper/config.yaml", "model: {}\n", None),
                ("wrapper/caf\N{LATIN SMALL LETTER E WITH ACUTE}.txt", "one\n", None),
                ("wrapper/cafe\N{COMBINING ACUTE ACCENT}.txt", "two\n", None),
            ],
            [
                ("config.yaml", "model: {}\n", None),
                ("a", "file\n", None),
                ("a/b", "child\n", None),
            ],
            [
                ("config.yaml", "model: {}\n", None),
                ("a/", "", stat.S_IFDIR),
                ("a", "file\n", None),
            ],
            [
                ("config.yaml", "model: {}\n", None),
                ("Folder", "file\n", None),
                ("folder/child", "child\n", None),
            ],
        ],
        ids=[
            "duplicate-header",
            "post-strip-dot",
            "casefold",
            "unicode",
            "file-ancestor",
            "directory-file",
            "normalized-ancestor",
        ],
    )
    def test_rejects_duplicate_or_colliding_destinations_without_writes(
        self, tmp_path, monkeypatch, members
    ):
        self._assert_rejected_without_writes(tmp_path, monkeypatch, members)

    @pytest.mark.parametrize(
        "members",
        [
            [("wrapper/config.yaml", "target", stat.S_IFLNK)],
            [
                ("config.yaml", "model: {}\n", None),
                ("skills/link", "target", stat.S_IFLNK),
            ],
            [
                ("config.yaml", "model: {}\n", None),
                ("state-device", b"", stat.S_IFCHR),
            ],
        ],
        ids=["symlink-marker", "symlink-entry", "special-device"],
    )
    def test_rejects_non_regular_members_without_writes(
        self, tmp_path, monkeypatch, members
    ):
        self._assert_rejected_without_writes(tmp_path, monkeypatch, members)

    @pytest.mark.parametrize(
        "members",
        [
            [("profiles/coder/config.yaml", "model: {}\n", None)],
            [("wrapper/nested/config.yaml", "model: {}\n", None)],
            [
                ("one/config.yaml", "model: {}\n", None),
                ("two/state.db", b"SQLite format 3\0", None),
            ],
            [],
            [
                ("wrapper/", "", stat.S_IFDIR),
                ("wrapper/skills/", "", stat.S_IFDIR),
            ],
            [("config.yaml/", "", stat.S_IFDIR)],
        ],
        ids=[
            "profile-only",
            "nested-marker",
            "mixed-roots",
            "empty",
            "directory-only",
            "directory-marker",
        ],
    )
    def test_rejects_invalid_layouts_without_writes(
        self, tmp_path, monkeypatch, members
    ):
        self._assert_rejected_without_writes(tmp_path, monkeypatch, members)

    def test_rejects_existing_parent_symlink_before_any_write(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        self._write_members(
            zip_path,
            [
                ("config.yaml", "model: safe\n", None),
                ("skills/example/SKILL.md", "# Example\n", None),
            ],
        )
        hermes_home = tmp_path / "destination"
        outside = tmp_path / "outside"
        hermes_home.mkdir()
        outside.mkdir()
        (hermes_home / "skills").symlink_to(outside, target_is_directory=True)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from hermes_cli.backup import run_import

        before = self._snapshot_tree(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot_tree(tmp_path) == before

    @pytest.mark.parametrize(
        "prefix",
        ["", ".hermes/", "hermes/", "20260809-110451-pre-v2026.8.3/"],
        ids=["root", "dot-hermes", "hermes", "task1-wrapper"],
    )
    def test_accepts_supported_backup_layouts(self, tmp_path, monkeypatch, prefix):
        zip_path = tmp_path / "archive.zip"
        self._write_members(
            zip_path,
            [
                (f"{prefix}config.yaml", "model: safe\n", None),
                (f"{prefix}skills/example/SKILL.md", "# Example\n", None),
            ],
        )
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from hermes_cli.backup import _detect_prefix, _validate_backup_zip, run_import

        with zipfile.ZipFile(zip_path) as zf:
            assert _validate_backup_zip(zf) == (True, "")
            assert _detect_prefix(zf) == prefix

        run_import(Namespace(zipfile=str(zip_path), force=True))
        assert (hermes_home / "config.yaml").read_text() == "model: safe\n"
        assert (hermes_home / "skills" / "example" / "SKILL.md").exists()


class TestImportIsolationAndBounds:
    @staticmethod
    def _write_external_archive(zip_path: Path) -> None:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("config.yaml", "model: safe\n")
            zf.writestr("_external/.honcho/config.json", '{"fixture":true}')

    @staticmethod
    def _snapshot(root: Path):
        return TestImportArchiveValidation._snapshot_tree(root)

    @staticmethod
    def _snapshot_root(root: Path):
        """Capture root metadata plus every descendant for no-write checks."""
        root_stat = root.lstat()
        return (
            (
                stat.S_IMODE(root_stat.st_mode),
                root_stat.st_uid,
                root_stat.st_gid,
                root_stat.st_size,
                root_stat.st_mtime_ns,
            ),
            TestImportArchiveValidation._snapshot_tree(root),
        )

    @staticmethod
    def _write_wrapped_external_archive(
        zip_path: Path,
        *,
        collide_only_when_restored: bool = False,
    ) -> None:
        """Write a sanitized wrapper plus two external namespace shapes."""
        with zipfile.ZipFile(
            zip_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as zf:
            zf.writestr("snapshot/config.yaml", "model: safe\n")
            zf.writestr("snapshot/sessions/current.json", '{"fixture":true}')
            zf.writestr("_external/provider/state.json", '{"fixture":true}')
            zf.writestr("sidecar/snapshot/metadata.bin", b"metadata")
            if collide_only_when_restored:
                zf.writestr("sidecar/snapshot/A.bin", b"one")
                zf.writestr("sidecar/snapshot/a.bin", b"two")

    @staticmethod
    def _run_import_cli(
        zip_path: Path,
        hermes_home: Path,
        operator_home: Path,
        *extra_args: str,
    ) -> subprocess.CompletedProcess[str]:
        """Run the real CLI startup/dispatch path in an isolated process."""
        return TestImportIsolationAndBounds._run_cli(
            hermes_home,
            operator_home,
            "import",
            str(zip_path),
            "--force",
            *extra_args,
        )

    @staticmethod
    def _run_cli(
        hermes_home: Path,
        operator_home: Path,
        *args: str,
    ) -> subprocess.CompletedProcess[str]:
        """Run one isolated Hermes console-script command."""
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(operator_home),
                "HERMES_HOME": str(hermes_home),
                "HERMES_DEV": "1",
                "HERMES_TUI": "0",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        for key in (
            "HERMES_CONTAINER",
            "HERMES_MANAGED",
            "HERMES_S6_SUPERVISED_CHILD",
            "SUDO_USER",
        ):
            env.pop(key, None)

        console_script = Path(sys.executable).with_name("hermes")
        if console_script.is_file():
            command = [str(console_script)]
        else:
            command = [sys.executable, "-m", "hermes_cli.main"]
        command.extend(args)
        return subprocess.run(
            command,
            cwd=Path(__file__).resolve().parents[2],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_startup_maintenance_gate_preserves_non_import_behavior(
        self, tmp_path, monkeypatch
    ):
        """Only import bypasses cleanup, bytecode, and recovery maintenance."""
        hermes_home = tmp_path / "home"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        from hermes_cli import main as cli_main

        calls = []
        monkeypatch.setattr(
            cli_main, "_cleanup_quarantined_exes", lambda: calls.append("cleanup")
        )
        monkeypatch.setattr(
            cli_main,
            "_sweep_stale_bytecode_if_checkout_changed",
            lambda: calls.append("sweep"),
        )
        monkeypatch.setattr(
            cli_main,
            "_recover_from_interrupted_install",
            lambda: calls.append("recovery"),
        )
        monkeypatch.setattr(cli_main.sys, "argv", ["hermes", "status"])

        cli_main._run_standard_startup_maintenance(skip_initialization=False)
        assert calls == ["cleanup", "sweep", "recovery"]

        calls.clear()
        cli_main._run_standard_startup_maintenance(skip_initialization=True)
        assert calls == []

    def test_actual_cli_non_import_keeps_standard_home_bootstrap(self, tmp_path):
        """The import safety gate must not change other command startup."""
        operator_home = tmp_path / "operator"
        hermes_home = tmp_path / "command-home"
        operator_home.mkdir()
        hermes_home.mkdir()
        (operator_home / "sentinel.txt").write_text("keep\n")
        before_operator = self._snapshot_root(operator_home)

        result = self._run_cli(
            hermes_home,
            operator_home,
            "config",
            "get",
            "missing.fixture.key",
        )

        assert result.returncode == 1, (result.stdout, result.stderr)
        assert {
            "SOUL.md",
            "audio_cache",
            "cron",
            "hooks",
            "image_cache",
            "logs",
            "memories",
            "pairing",
            "sessions",
            "skills",
        }.issubset({path.name for path in hermes_home.iterdir()})
        assert (hermes_home / "logs" / "agent.log").is_file()
        assert (hermes_home / "logs" / "errors.log").is_file()
        assert self._snapshot_root(operator_home) == before_operator

    def test_skip_external_selects_unique_direct_marker_wrapper(
        self, tmp_path, monkeypatch, capsys
    ):
        """Skipped side namespaces cannot distort home layout or collisions."""
        zip_path = tmp_path / "archive.zip"
        self._write_wrapped_external_archive(
            zip_path, collide_only_when_restored=True
        )
        operator_home = tmp_path / "operator"
        hermes_home = tmp_path / "rehearsal" / "home"
        operator_home.mkdir()
        hermes_home.mkdir(parents=True)
        (operator_home / "sentinel.txt").write_text("keep\n")
        monkeypatch.setattr(Path, "home", lambda: operator_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        before_operator = self._snapshot_root(operator_home)

        from hermes_cli.backup import run_import

        run_import(
            Namespace(
                zipfile=str(zip_path),
                force=True,
                skip_external=True,
                external_root=None,
            )
        )

        assert (hermes_home / "config.yaml").read_text() == "model: safe\n"
        assert (hermes_home / "sessions" / "current.json").exists()
        assert not (hermes_home / "snapshot").exists()
        assert not (hermes_home / "_external").exists()
        assert not (hermes_home / "sidecar").exists()
        assert self._snapshot_root(operator_home) == before_operator
        output = capsys.readouterr().out
        assert "provider/state.json" not in output
        assert "metadata.bin" not in output

    def test_wrapped_external_archive_without_policy_fails_before_writes(
        self, tmp_path, monkeypatch, capsys
    ):
        """A non-default target must select an external restore policy."""
        zip_path = tmp_path / "archive.zip"
        self._write_wrapped_external_archive(zip_path)
        operator_home = tmp_path / "operator"
        hermes_home = tmp_path / "rehearsal" / "home"
        operator_home.mkdir()
        hermes_home.mkdir(parents=True)
        monkeypatch.setattr(Path, "home", lambda: operator_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        before_home = self._snapshot_root(hermes_home)
        before_operator = self._snapshot_root(operator_home)

        from hermes_cli.backup import run_import

        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))

        assert exc_info.value.code == 1
        assert "--skip-external or --external-root" in capsys.readouterr().out
        assert self._snapshot_root(hermes_home) == before_home
        assert self._snapshot_root(operator_home) == before_operator

    def test_wrapped_external_archive_uses_explicit_contained_root(
        self, tmp_path, monkeypatch
    ):
        """Explicit policy restores both external namespace shapes safely."""
        zip_path = tmp_path / "archive.zip"
        self._write_wrapped_external_archive(zip_path)
        operator_home = tmp_path / "operator"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        external_root = rehearsal_root / "external"
        operator_home.mkdir()
        hermes_home.mkdir(parents=True)
        external_root.mkdir()
        (operator_home / "sentinel.txt").write_text("keep\n")
        monkeypatch.setattr(Path, "home", lambda: operator_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        before_operator = self._snapshot_root(operator_home)

        from hermes_cli.backup import run_import

        run_import(
            Namespace(
                zipfile=str(zip_path),
                force=True,
                skip_external=False,
                external_root=str(external_root),
            )
        )

        assert (hermes_home / "config.yaml").read_text() == "model: safe\n"
        assert (external_root / "provider" / "state.json").exists()
        assert (
            external_root / "sidecar" / "snapshot" / "metadata.bin"
        ).exists()
        assert self._snapshot_root(operator_home) == before_operator

    @pytest.mark.parametrize(
        "members",
        [
            [
                ("one/config.yaml", "model: one\n", None),
                ("two/state.db", b"SQLite format 3\0", None),
            ],
            [("wrapper/nested/config.yaml", "model: nested\n", None)],
        ],
        ids=["mixed-direct-markers", "nested-marker"],
    )
    def test_actual_cli_invalid_layout_leaves_empty_target_and_operator_unchanged(
        self, tmp_path, members
    ):
        """CLI bootstrap must not write before immutable import preflight."""
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(zip_path, members)
        operator_home = tmp_path / "operator"
        hermes_home = tmp_path / "rehearsal" / "home"
        operator_home.mkdir()
        hermes_home.mkdir(parents=True)
        (operator_home / "sentinel.txt").write_text("keep\n")
        assert hermes_home.resolve() == hermes_home
        assert list(hermes_home.iterdir()) == []
        before_home = self._snapshot_root(hermes_home)
        before_operator = self._snapshot_root(operator_home)

        result = self._run_import_cli(
            zip_path,
            hermes_home,
            operator_home,
            "--skip-external",
        )

        assert result.returncode == 1, (result.stdout, result.stderr)
        assert self._snapshot_root(hermes_home) == before_home
        assert self._snapshot_root(operator_home) == before_operator

    def test_actual_cli_skip_external_restores_only_selected_home_layout(
        self, tmp_path
    ):
        """The safe CLI path starts writing only after full archive preflight."""
        zip_path = tmp_path / "archive.zip"
        self._write_wrapped_external_archive(zip_path)
        operator_home = tmp_path / "operator"
        hermes_home = tmp_path / "rehearsal" / "home"
        operator_home.mkdir()
        hermes_home.mkdir(parents=True)
        (operator_home / "sentinel.txt").write_text("keep\n")
        assert hermes_home.resolve() == hermes_home
        assert list(hermes_home.iterdir()) == []
        before_operator = self._snapshot_root(operator_home)

        result = self._run_import_cli(
            zip_path,
            hermes_home,
            operator_home,
            "--skip-external",
        )

        assert result.returncode == 0, (result.stdout, result.stderr)
        assert sorted(path.name for path in hermes_home.iterdir()) == [
            "config.yaml",
            "sessions",
        ]
        assert (hermes_home / "config.yaml").read_text() == "model: safe\n"
        assert self._snapshot_root(operator_home) == before_operator

    @pytest.mark.parametrize(
        ("member_name", "file_type"),
        [
            ("sidecar/../escape", None),
            ("sidecar/link", stat.S_IFLNK),
        ],
        ids=["non-canonical-path", "symlink"],
    )
    def test_skip_external_still_rejects_unsafe_side_namespace_member(
        self, tmp_path, monkeypatch, member_name, file_type
    ):
        """Skipping a namespace never bypasses canonical syntax or type checks."""
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path,
            [
                ("snapshot/config.yaml", "model: safe\n", None),
                (member_name, "unsafe", file_type),
            ],
        )
        hermes_home = tmp_path / "rehearsal" / "home"
        hermes_home.mkdir(parents=True)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "operator")
        before_home = self._snapshot_root(hermes_home)

        from hermes_cli.backup import run_import

        with pytest.raises(SystemExit) as exc_info:
            run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=True,
                    external_root=None,
                )
            )

        assert exc_info.value.code == 1
        assert self._snapshot_root(hermes_home) == before_home

    def test_skip_external_still_applies_side_namespace_resource_limits(
        self, tmp_path, monkeypatch
    ):
        """Skipped side data remains subject to expanded-size bounds."""
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path,
            [
                ("snapshot/config.yaml", "x", None),
                ("sidecar/large.bin", b"12345", None),
            ],
        )
        hermes_home = tmp_path / "rehearsal" / "home"
        hermes_home.mkdir(parents=True)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "operator")
        before_home = self._snapshot_root(hermes_home)

        import hermes_cli.backup as backup_mod

        monkeypatch.setattr(backup_mod, "_IMPORT_MAX_MEMBER_BYTES", 4)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=True,
                    external_root=None,
                )
            )

        assert exc_info.value.code == 1
        assert self._snapshot_root(hermes_home) == before_home

    def test_skip_external_still_preflights_side_namespace_crc(
        self, tmp_path, monkeypatch
    ):
        """Skipped side payloads are fully streamed before destination writes."""
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("snapshot/config.yaml", "model: safe\n")
            zf.writestr("sidecar/payload.bin", b"integrity")
        self._corrupt_stored_member_payload(zip_path, "sidecar/payload.bin")
        hermes_home = tmp_path / "rehearsal" / "home"
        hermes_home.mkdir(parents=True)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "operator")
        before_home = self._snapshot_root(hermes_home)

        from hermes_cli.backup import run_import

        with pytest.raises(SystemExit) as exc_info:
            run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=True,
                    external_root=None,
                )
            )

        assert exc_info.value.code == 1
        assert self._snapshot_root(hermes_home) == before_home

    @staticmethod
    def _corrupt_stored_member_payload(zip_path: Path, member_name: str) -> None:
        """Flip payload bytes without updating the member CRC."""
        with zipfile.ZipFile(zip_path) as zf:
            info = zf.getinfo(member_name)
        assert info.compress_type == zipfile.ZIP_STORED
        archive = bytearray(zip_path.read_bytes())
        header = info.header_offset
        assert archive[header : header + 4] == b"PK\x03\x04"
        name_length = int.from_bytes(archive[header + 26 : header + 28], "little")
        extra_length = int.from_bytes(archive[header + 28 : header + 30], "little")
        payload = header + 30 + name_length + extra_length
        assert info.compress_size > 0
        archive[payload] ^= 0x01
        zip_path.write_bytes(archive)

    @staticmethod
    def _increase_central_declared_size(zip_path: Path, member_name: str) -> None:
        """Make central metadata claim one extra expanded byte."""
        archive = bytearray(zip_path.read_bytes())
        wanted = member_name.encode()
        cursor = 0
        while True:
            header = archive.find(b"PK\x01\x02", cursor)
            assert header >= 0, f"central directory entry missing for {member_name}"
            name_length = int.from_bytes(
                archive[header + 28 : header + 30], "little"
            )
            extra_length = int.from_bytes(
                archive[header + 30 : header + 32], "little"
            )
            comment_length = int.from_bytes(
                archive[header + 32 : header + 34], "little"
            )
            name_start = header + 46
            name_end = name_start + name_length
            if bytes(archive[name_start:name_end]) == wanted:
                size_offset = header + 24
                declared = int.from_bytes(
                    archive[size_offset : size_offset + 4], "little"
                )
                archive[size_offset : size_offset + 4] = (declared + 1).to_bytes(
                    4, "little"
                )
                zip_path.write_bytes(archive)
                return
            cursor = name_end + extra_length + comment_length

    def test_late_crc_failure_leaves_all_destination_roots_unchanged(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("config.yaml", "model: replacement\n")
            zf.writestr("_external/provider/state.json", '{"replacement":true}')
        self._corrupt_stored_member_payload(
            zip_path, "_external/provider/state.json"
        )

        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        external_root = rehearsal_root / "external"
        hermes_home.mkdir(parents=True)
        external_root.mkdir()
        (hermes_home / "config.yaml").write_text("model: existing\n")
        (hermes_home / "sentinel.txt").write_text("keep\n")
        (external_root / "sentinel.json").write_text('{"keep":true}')
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "operator-home")

        import hermes_cli.backup as backup_mod

        before_hermes = self._snapshot(hermes_home)
        before_external = self._snapshot(external_root)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=False,
                    external_root=str(external_root),
                )
            )
        assert exc_info.value.code == 1
        assert self._snapshot(hermes_home) == before_hermes
        assert self._snapshot(external_root) == before_external

    def test_late_actual_size_mismatch_leaves_existing_target_unchanged(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("config.yaml", "model: replacement\n")
            zf.writestr("sessions/late.json", '{"valid":true}')
        self._increase_central_declared_size(zip_path, "sessions/late.json")

        hermes_home = tmp_path / "destination"
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text("model: existing\n")
        (hermes_home / "sentinel.txt").write_text("keep\n")
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        before = self._snapshot(hermes_home)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(hermes_home) == before

    @pytest.mark.parametrize("source_change", ["mutate", "replace"])
    def test_source_change_after_integrity_pass_cannot_change_extraction(
        self, tmp_path, monkeypatch, source_change
    ):
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("config.yaml", "model: selected\n")
            zf.writestr("sessions/late.json", '{"selected":true}')
        replacement_path = tmp_path / "replacement.zip"
        with zipfile.ZipFile(
            replacement_path, "w", compression=zipfile.ZIP_STORED
        ) as zf:
            zf.writestr("config.yaml", "model: replaced-source\n")
            zf.writestr("sessions/late.json", '{"selected":false}')

        hermes_home = tmp_path / "destination"
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text("model: existing\n")
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        before = self._snapshot(hermes_home)
        original_read = zipfile.ZipExtFile.read
        source_changed = False
        destination_unchanged_at_change = False

        def changing_read(stream, size=-1):
            nonlocal source_changed, destination_unchanged_at_change
            data = original_read(stream, size)
            if (
                not source_changed
                and getattr(stream, "name", None) == "sessions/late.json"
                and data == b""
            ):
                destination_unchanged_at_change = self._snapshot(hermes_home) == before
                if source_change == "mutate":
                    self._corrupt_stored_member_payload(
                        zip_path, "sessions/late.json"
                    )
                else:
                    os.replace(replacement_path, zip_path)
                source_changed = True
            return data

        monkeypatch.setattr(zipfile.ZipExtFile, "read", changing_read)
        backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))

        assert source_changed
        assert destination_unchanged_at_change
        assert (hermes_home / "config.yaml").read_text() == "model: selected\n"
        assert (hermes_home / "sessions" / "late.json").read_text() == (
            '{"selected":true}'
        )

    def test_large_member_is_bounded_and_fully_streamed_twice(
        self, tmp_path, monkeypatch
    ):
        payload = b"model: safe\n" + (b"x" * (64 * 1024))
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("config.yaml", payload)
        hermes_home = tmp_path / "destination"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        original_read = zipfile.ZipExtFile.read
        expanded_bytes = 0

        def guarded_read(stream, size=-1):
            nonlocal expanded_bytes
            assert 0 < size <= 1024
            data = original_read(stream, size)
            if getattr(stream, "name", None) == "config.yaml":
                expanded_bytes += len(data)
            return data

        monkeypatch.setattr(
            backup_mod, "_IMPORT_STREAM_CHUNK_BYTES", 1024, raising=False
        )
        monkeypatch.setattr(zipfile.ZipExtFile, "read", guarded_read)
        backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))

        assert expanded_bytes == len(payload) * 2
        assert (hermes_home / "config.yaml").read_bytes() == payload

    def test_archive_size_cap_fails_before_destination_writes(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path, [("config.yaml", "model: safe\n", None)]
        )
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        monkeypatch.setattr(
            backup_mod,
            "_IMPORT_MAX_ARCHIVE_BYTES",
            zip_path.stat().st_size - 1,
            raising=False,
        )
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert not hermes_home.exists()

    def test_symlink_archive_source_fails_before_destination_writes(
        self, tmp_path, monkeypatch
    ):
        real_archive = tmp_path / "real-archive.zip"
        TestImportArchiveValidation._write_members(
            real_archive, [("config.yaml", "model: safe\n", None)]
        )
        zip_path = tmp_path / "archive-link.zip"
        try:
            zip_path.symlink_to(real_archive)
        except OSError as exc:
            pytest.skip(f"symlinks unavailable in test environment: {exc}")
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert not hermes_home.exists()

    def test_snapshot_cleanup_is_attempted_for_invalid_archive(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "invalid.zip"
        zip_path.write_bytes(b"not a zip")
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        real_temporary_file = backup_mod.tempfile.TemporaryFile
        close_calls = 0

        class TrackingTemporaryFile:
            def __init__(self, *args, **kwargs):
                self._file = real_temporary_file(*args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._file, name)

            def close(self):
                nonlocal close_calls
                close_calls += 1
                self._file.close()

        monkeypatch.setattr(
            backup_mod.tempfile, "TemporaryFile", TrackingTemporaryFile
        )
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert close_calls == 1
        assert not hermes_home.exists()

    def test_snapshot_cleanup_error_does_not_reclassify_successful_import(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path, [("config.yaml", "model: safe\n", None)]
        )
        hermes_home = tmp_path / "destination"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        real_temporary_file = backup_mod.tempfile.TemporaryFile
        close_calls = 0

        class CloseErrorTemporaryFile:
            def __init__(self, *args, **kwargs):
                self._file = real_temporary_file(*args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._file, name)

            def close(self):
                nonlocal close_calls
                close_calls += 1
                self._file.close()
                raise OSError("fixture cleanup failure")

        monkeypatch.setattr(
            backup_mod.tempfile, "TemporaryFile", CloseErrorTemporaryFile
        )
        backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))

        assert close_calls == 1
        assert (hermes_home / "config.yaml").read_text() == "model: safe\n"

    def test_nondefault_home_requires_external_policy_before_writes(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        self._write_external_archive(zip_path)
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        real_home.mkdir()
        rehearsal_root.mkdir()
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        from hermes_cli.backup import run_import

        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_skip_external_keeps_real_home_untouched(
        self, tmp_path, monkeypatch, capsys
    ):
        zip_path = tmp_path / "archive.zip"
        self._write_external_archive(zip_path)
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        real_home.mkdir()
        rehearsal_root.mkdir()
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        before_real_home = self._snapshot(real_home)

        from hermes_cli.backup import run_import

        run_import(
            Namespace(
                zipfile=str(zip_path),
                force=True,
                skip_external=True,
                external_root=None,
            )
        )

        assert (hermes_home / "config.yaml").read_text() == "model: safe\n"
        assert self._snapshot(real_home) == before_real_home
        output = capsys.readouterr().out
        assert "_external/" in output
        assert ".honcho" not in output
        assert "config.json" not in output

    def test_nondefault_import_does_not_install_profile_aliases_in_real_home(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path,
            [
                ("config.yaml", "model: safe\n", None),
                ("profiles/coder/config.yaml", "model: safe\n", None),
            ],
        )
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        real_home.mkdir()
        rehearsal_root.mkdir()
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        before_real_home = self._snapshot(real_home)

        from hermes_cli.backup import run_import

        run_import(
            Namespace(
                zipfile=str(zip_path),
                force=True,
                skip_external=True,
                external_root=None,
            )
        )

        assert (hermes_home / "profiles" / "coder" / "config.yaml").exists()
        assert self._snapshot(real_home) == before_real_home

    def test_explicit_external_root_stays_in_disposable_boundary(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        self._write_external_archive(zip_path)
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        external_root = rehearsal_root / "external"
        real_home.mkdir()
        rehearsal_root.mkdir()
        external_root.mkdir()
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        before_real_home = self._snapshot(real_home)

        from hermes_cli.backup import run_import

        run_import(
            Namespace(
                zipfile=str(zip_path),
                force=True,
                skip_external=False,
                external_root=str(external_root),
            )
        )

        assert (hermes_home / "config.yaml").exists()
        assert (external_root / ".honcho" / "config.json").exists()
        assert self._snapshot(real_home) == before_real_home

    def test_external_root_outside_import_boundary_fails_before_writes(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        self._write_external_archive(zip_path)
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        external_root = tmp_path / "outside"
        real_home.mkdir()
        rehearsal_root.mkdir()
        external_root.mkdir()
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        from hermes_cli.backup import run_import

        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=False,
                    external_root=str(external_root),
                )
            )
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_external_root_symlink_fails_before_writes(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        self._write_external_archive(zip_path)
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        actual_external = rehearsal_root / "actual-external"
        external_root = rehearsal_root / "external-link"
        real_home.mkdir()
        rehearsal_root.mkdir()
        actual_external.mkdir()
        try:
            external_root.symlink_to(actual_external, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"symlinks unavailable in test environment: {exc}")
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        from hermes_cli.backup import run_import

        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=False,
                    external_root=str(external_root),
                )
            )
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_external_root_parent_symlink_fails_before_writes(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        self._write_external_archive(zip_path)
        real_home = tmp_path / "real-home"
        rehearsal_root = tmp_path / "rehearsal"
        hermes_home = rehearsal_root / "home"
        actual_parent = rehearsal_root / "actual-parent"
        external_root = rehearsal_root / "parent-link" / "external"
        real_home.mkdir()
        rehearsal_root.mkdir()
        (actual_parent / "external").mkdir(parents=True)
        try:
            (rehearsal_root / "parent-link").symlink_to(
                actual_parent, target_is_directory=True
            )
        except OSError as exc:
            pytest.skip(f"symlinks unavailable in test environment: {exc}")
        monkeypatch.setattr(Path, "home", lambda: real_home)
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))

        from hermes_cli.backup import run_import

        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(
                Namespace(
                    zipfile=str(zip_path),
                    force=True,
                    skip_external=False,
                    external_root=str(external_root),
                )
            )
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_unsupported_safe_primitives_fail_before_writes(
        self, tmp_path, monkeypatch
    ):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path, [("config.yaml", "model: safe\n", None)]
        )
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        monkeypatch.setattr(backup_mod.os, "supports_dir_fd", set())
        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    @pytest.mark.parametrize(
        ("limit_name", "limit", "members"),
        [
            (
                "_IMPORT_MAX_MEMBERS",
                1,
                [("config.yaml", "model: safe\n", None), ("extra.txt", "x", None)],
            ),
            (
                "_IMPORT_MAX_MEMBER_BYTES",
                4,
                [("config.yaml", "model: safe\n", None)],
            ),
            (
                "_IMPORT_MAX_TOTAL_BYTES",
                8,
                [("config.yaml", "12345", None), ("extra.txt", "12345", None)],
            ),
        ],
        ids=["member-count", "member-size", "expanded-total"],
    )
    def test_resource_limits_fail_before_writes(
        self, tmp_path, monkeypatch, limit_name, limit, members
    ):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(zip_path, members)
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        monkeypatch.setattr(backup_mod, limit_name, limit, raising=False)
        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_compression_ratio_limit_fails_before_writes(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("config.yaml", "A" * 4096)
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        monkeypatch.setattr(
            backup_mod, "_IMPORT_MAX_COMPRESSION_RATIO", 2.0, raising=False
        )
        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_encrypted_member_fails_before_writes(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path, [("config.yaml", "model: safe\n", None)]
        )
        archive = bytearray(zip_path.read_bytes())
        for signature, flag_offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            position = archive.find(signature)
            assert position >= 0
            offset = position + flag_offset
            flags = int.from_bytes(archive[offset : offset + 2], "little") | 1
            archive[offset : offset + 2] = flags.to_bytes(2, "little")
        zip_path.write_bytes(archive)
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from hermes_cli.backup import run_import

        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_unsupported_compression_fails_before_writes(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_BZIP2) as zf:
            zf.writestr("config.yaml", "model: safe\n")
        hermes_home = tmp_path / "destination"
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        from hermes_cli.backup import run_import

        before = self._snapshot(tmp_path)
        with pytest.raises(SystemExit) as exc_info:
            run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert self._snapshot(tmp_path) == before

    def test_streaming_reader_never_uses_unbounded_read(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path, [("config.yaml", "model: safe and bounded\n", None)]
        )
        hermes_home = tmp_path / "destination"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        original_read = zipfile.ZipExtFile.read
        read_sizes = []

        def guarded_read(stream, size=-1):
            assert 0 < size <= 3
            read_sizes.append(size)
            return original_read(stream, size)

        monkeypatch.setattr(backup_mod, "_IMPORT_STREAM_CHUNK_BYTES", 3, raising=False)
        monkeypatch.setattr(zipfile.ZipExtFile, "read", guarded_read)
        backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))

        assert read_sizes
        assert (hermes_home / "config.yaml").read_text() == (
            "model: safe and bounded\n"
        )

    def test_parent_symlink_swap_cannot_escape_open_root(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path,
            [
                ("config.yaml", "model: safe\n", None),
                ("skills/example/SKILL.md", "# Example\n", None),
            ],
        )
        hermes_home = tmp_path / "destination"
        outside = tmp_path / "outside"
        hermes_home.mkdir()
        (hermes_home / "skills").mkdir()
        outside.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        original_write = getattr(backup_mod, "_write_import_member", None)
        assert original_write is not None
        swapped = False

        def racing_write(*args, **kwargs):
            nonlocal swapped
            member = args[1]
            if member.destination_parts[-1] == "SKILL.md" and not swapped:
                (hermes_home / "skills").rename(hermes_home / "skills-original")
                (hermes_home / "skills").symlink_to(outside, target_is_directory=True)
                swapped = True
            return original_write(*args, **kwargs)

        monkeypatch.setattr(backup_mod, "_write_import_member", racing_write)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert not any(outside.iterdir())

    def test_target_symlink_swap_is_not_followed(self, tmp_path, monkeypatch):
        zip_path = tmp_path / "archive.zip"
        TestImportArchiveValidation._write_members(
            zip_path, [("config.yaml", "model: replacement\n", None)]
        )
        hermes_home = tmp_path / "destination"
        outside = tmp_path / "outside.txt"
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text("model: old\n")
        outside.write_text("outside unchanged\n")
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod

        original_write = getattr(backup_mod, "_write_import_member", None)
        assert original_write is not None
        swapped = False

        def racing_write(*args, **kwargs):
            nonlocal swapped
            if not swapped:
                (hermes_home / "config.yaml").unlink()
                (hermes_home / "config.yaml").symlink_to(outside)
                swapped = True
            return original_write(*args, **kwargs)

        monkeypatch.setattr(backup_mod, "_write_import_member", racing_write)
        with pytest.raises(SystemExit) as exc_info:
            backup_mod.run_import(Namespace(zipfile=str(zip_path), force=True))
        assert exc_info.value.code == 1
        assert outside.read_text() == "outside unchanged\n"


def test_import_parser_exposes_mutually_exclusive_external_policy():
    import argparse

    from hermes_cli.subcommands.import_cmd import build_import_cmd_parser

    parser = argparse.ArgumentParser(prog="hermes")
    subparsers = parser.add_subparsers(dest="command")

    def handler(_args):
        return None

    build_import_cmd_parser(subparsers, cmd_import=handler)

    skipped = parser.parse_args(["import", "backup.zip", "--skip-external"])
    assert skipped.skip_external is True
    assert skipped.external_root is None
    explicit = parser.parse_args(
        ["import", "backup.zip", "--external-root", "/safe/external"]
    )
    assert explicit.skip_external is False
    assert explicit.external_root == "/safe/external"
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "import",
                "backup.zip",
                "--skip-external",
                "--external-root",
                "/safe/external",
            ]
        )


# ---------------------------------------------------------------------------
# Round-trip test
# ---------------------------------------------------------------------------

class TestRoundTrip:
    def test_backup_then_import(self, tmp_path, monkeypatch):
        """Full round-trip: backup -> import to a new location -> verify."""
        # Source
        src_home = tmp_path / "source" / ".hermes"
        src_home.mkdir(parents=True)
        _make_hermes_tree(src_home)

        monkeypatch.setenv("HERMES_HOME", str(src_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "source")

        # Backup
        out_zip = tmp_path / "roundtrip.zip"
        from hermes_cli.backup import run_backup, run_import

        run_backup(Namespace(output=str(out_zip)))
        assert out_zip.exists()

        # Import into a different location
        dst_home = tmp_path / "dest" / ".hermes"
        dst_home.mkdir(parents=True)
        monkeypatch.setenv("HERMES_HOME", str(dst_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "dest")

        run_import(Namespace(zipfile=str(out_zip), force=True))

        # Verify key files
        assert (dst_home / "config.yaml").read_text() == "model:\n  provider: openrouter\n"
        assert (dst_home / ".env").read_text() == "OPENROUTER_API_KEY=sk-test-123\n"
        assert (dst_home / "skills" / "my-skill" / "SKILL.md").exists()
        assert (dst_home / "profiles" / "coder" / "config.yaml").exists()
        assert (dst_home / "sessions" / "abc123.json").exists()
        assert (dst_home / "logs" / "agent.log").exists()

        # hermes-agent should NOT be present
        assert not (dst_home / "hermes-agent").exists()
        # __pycache__ should NOT be present
        assert not (dst_home / "plugins" / "__pycache__").exists()
        # PID files should NOT be present
        assert not (dst_home / "gateway.pid").exists()


# ---------------------------------------------------------------------------
# Validate / detect-prefix unit tests
# ---------------------------------------------------------------------------

class TestFormatSize:
    def test_bytes(self):
        from hermes_cli.backup import _format_size
        assert _format_size(512) == "512 B"

    def test_kilobytes(self):
        from hermes_cli.backup import _format_size
        assert "KB" in _format_size(2048)


    def test_terabytes(self):
        from hermes_cli.backup import _format_size
        assert "TB" in _format_size(2 * 1024 ** 4)


class TestValidation:
    def test_validate_with_config(self):
        """Zip with config.yaml passes validation."""
        import io
        from hermes_cli.backup import _validate_backup_zip

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("config.yaml", "test")
        buf.seek(0)
        with zipfile.ZipFile(buf, "r") as zf:
            ok, reason = _validate_backup_zip(zf)
        assert ok



    def test_detect_prefix_only_dirs(self):
        """Prefix detection returns empty for zip with only directory entries."""
        import io
        from hermes_cli.backup import _detect_prefix

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            # Only directory entries (trailing slash)
            zf.writestr(".hermes/", "")
            zf.writestr(".hermes/skills/", "")
        buf.seek(0)
        with zipfile.ZipFile(buf, "r") as zf:
            assert _detect_prefix(zf) == ""

    def test_detect_prefix_rejects_absolute_archive_path(self):
        """An absolute archive path is never treated as a safe wrapper."""
        import io
        from hermes_cli.backup import _detect_prefix

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("/config.yaml", "model: {}\n")
        buf.seek(0)
        with zipfile.ZipFile(buf, "r") as zf:
            assert _detect_prefix(zf) == ""


# ---------------------------------------------------------------------------
# Edge case tests for uncovered paths
# ---------------------------------------------------------------------------

class TestBackupEdgeCases:


    def test_empty_hermes_home(self, tmp_path, monkeypatch):
        """Backup handles empty hermes home (no files to back up)."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        # Only excluded dirs, no actual files
        (hermes_home / "__pycache__").mkdir()
        (hermes_home / "__pycache__" / "foo.pyc").write_bytes(b"\x00")

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        args = Namespace(output=str(tmp_path / "out.zip"))

        from hermes_cli.backup import run_backup
        run_backup(args)

        # No zip should be created
        assert not (tmp_path / "out.zip").exists()


    def test_pre1980_timestamp_skipped(self, tmp_path, monkeypatch):
        """Backup skips files with pre-1980 timestamps (ZIP limitation)."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text("model: test\n")

        # Create a file with epoch timestamp (1970-01-01)
        old_file = hermes_home / "ancient.txt"
        old_file.write_text("old data")
        os.utime(old_file, (0, 0))

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        out_zip = tmp_path / "out.zip"
        args = Namespace(output=str(out_zip))

        from hermes_cli.backup import run_backup
        run_backup(args)

        # Zip should still be created with the valid files
        assert out_zip.exists()
        with zipfile.ZipFile(out_zip, "r") as zf:
            names = zf.namelist()
            assert "config.yaml" in names
            # The pre-1980 file should be skipped, not crash the backup
            assert "ancient.txt" not in names



class TestImportEdgeCases:
    def _make_backup_zip(self, zip_path: Path, files: dict[str, str | bytes]) -> None:
        with zipfile.ZipFile(zip_path, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)


    def test_eof_during_confirmation(self, tmp_path, monkeypatch):
        """Import handles EOFError during confirmation prompt."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text("existing\n")
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        zip_path = tmp_path / "backup.zip"
        self._make_backup_zip(zip_path, {"config.yaml": "new\n"})

        args = Namespace(zipfile=str(zip_path), force=False)

        from hermes_cli.backup import run_import
        with patch("builtins.input", side_effect=EOFError):
            with pytest.raises(SystemExit):
                run_import(args)



    def test_progress_with_many_files(self, tmp_path, monkeypatch):
        """Import shows progress with 500+ files."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        zip_path = tmp_path / "big.zip"
        files = {"config.yaml": "model: test\n"}
        for i in range(600):
            files[f"sessions/s{i:04d}.json"] = "{}"

        self._make_backup_zip(zip_path, files)

        args = Namespace(zipfile=str(zip_path), force=True)

        from hermes_cli.backup import run_import
        run_import(args)

        assert (hermes_home / "config.yaml").exists()
        assert (hermes_home / "sessions" / "s0599.json").exists()


# ---------------------------------------------------------------------------
# Profile restoration tests
# ---------------------------------------------------------------------------

class TestProfileRestoration:
    def _make_backup_zip(self, zip_path: Path, files: dict[str, str | bytes]) -> None:
        with zipfile.ZipFile(zip_path, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)


    def test_import_skips_profile_dirs_without_config(self, tmp_path, monkeypatch):
        """Import doesn't create wrappers for profile dirs without config."""
        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        wrapper_dir = tmp_path / ".local" / "bin"
        wrapper_dir.mkdir(parents=True)

        zip_path = tmp_path / "backup.zip"
        self._make_backup_zip(zip_path, {
            "config.yaml": "model: test\n",
            "profiles/valid/config.yaml": "model: test\n",
            "profiles/empty/readme.txt": "nothing here\n",
        })

        args = Namespace(zipfile=str(zip_path), force=True)

        from hermes_cli.backup import run_import
        run_import(args)

        # Only valid profile should get a wrapper
        assert (wrapper_dir / "valid").exists()
        assert not (wrapper_dir / "empty").exists()


# ---------------------------------------------------------------------------
# SQLite safe copy tests
# ---------------------------------------------------------------------------

class TestSafeCopyDb:
    def test_copies_valid_database(self, tmp_path):
        from hermes_cli.backup import _safe_copy_db
        src = tmp_path / "test.db"
        dst = tmp_path / "copy.db"

        conn = sqlite3.connect(str(src))
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.execute("INSERT INTO t VALUES (42)")
        conn.commit()
        conn.close()

        result = _safe_copy_db(src, dst)
        assert result is True

        conn = sqlite3.connect(str(dst))
        rows = conn.execute("SELECT x FROM t").fetchall()
        conn.close()
        assert rows == [(42,)]


    def test_is_zeroed_sqlite_file_detects_nul_header(self, tmp_path):
        from hermes_cli.backup import is_zeroed_sqlite_file
        p = tmp_path / "state.db"
        p.write_bytes(bytes(4096))  # all NULs
        assert is_zeroed_sqlite_file(p) is True


# ---------------------------------------------------------------------------
# Quick state snapshot tests
# ---------------------------------------------------------------------------

class TestQuickSnapshot:
    @pytest.fixture
    def hermes_home(self, tmp_path):
        """Create a fake HERMES_HOME with critical state files."""
        home = tmp_path / ".hermes"
        home.mkdir()
        (home / "config.yaml").write_text("model:\n  provider: openrouter\n")
        (home / ".env").write_text("OPENROUTER_API_KEY=test-key-123\n")
        (home / "auth.json").write_text('{"providers": {}}\n')
        (home / "channel_aliases.json").write_text(
            '{"whatsapp": {"120363408391911677@g.us": "general"}}\n'
        )
        (home / "cron").mkdir()
        (home / "cron" / "jobs.json").write_text('{"jobs": []}\n')

        # Real SQLite database
        db_path = home / "state.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO sessions VALUES ('s1', 'hello world')")
        conn.commit()
        conn.close()
        return home



    def test_state_db_safely_copied(self, hermes_home):
        from hermes_cli.backup import create_quick_snapshot
        snap_id = create_quick_snapshot(hermes_home=hermes_home)
        db_copy = hermes_home / "state-snapshots" / snap_id / "state.db"
        assert db_copy.exists()
        conn = sqlite3.connect(str(db_copy))
        rows = conn.execute("SELECT * FROM sessions").fetchall()
        conn.close()
        assert len(rows) == 1
        assert rows[0] == ("s1", "hello world")

    def test_failed_state_db_copy_is_loud(self, hermes_home, monkeypatch, capsys):
        """#68474: unreadable state.db must not look like a silent success."""
        from hermes_cli import backup as backup_mod

        def boom(src, dst):
            return False

        monkeypatch.setattr(backup_mod, "_safe_copy_db", boom)
        snap_id = backup_mod.create_quick_snapshot(hermes_home=hermes_home)
        err = capsys.readouterr().out
        assert "SQLite safe copy FAILED" in err or "CRITICAL" in err
        assert "state.db" in err
        # Other small files may still snapshot
        if snap_id:
            manifest = (hermes_home / "state-snapshots" / snap_id / "manifest.json")
            assert manifest.exists()
            data = json.loads(manifest.read_text(encoding="utf-8"))
            assert "state.db" not in data.get("files", {})
            assert "state.db" in data.get("failed_dbs", [])














    def test_snapshot_includes_pairing_directories(self, hermes_home):
        """Pairing JSONs live outside state.db — snapshot must capture them
        recursively (generic + per-platform) so approved-user lists survive
        disasters like #15733."""
        from hermes_cli.backup import create_quick_snapshot

        # Generic pairing store (new location)
        (hermes_home / "platforms" / "pairing").mkdir(parents=True)
        (hermes_home / "platforms" / "pairing" / "telegram-approved.json").write_text(
            '{"12345": {"user_name": "alice"}}'
        )
        (hermes_home / "platforms" / "pairing" / "discord-approved.json").write_text(
            '{"67890": {"user_name": "bob"}}'
        )
        # Legacy pairing store (old location)
        (hermes_home / "pairing").mkdir()
        (hermes_home / "pairing" / "matrix-approved.json").write_text(
            '{"@charlie:server": {"user_name": "charlie"}}'
        )
        # Feishu's separate JSON
        (hermes_home / "feishu_comment_pairing.json").write_text(
            '{"doc_abc": {"allow_from": ["user_xyz"]}}'
        )

        snap_id = create_quick_snapshot(hermes_home=hermes_home)
        assert snap_id is not None

        snap_dir = hermes_home / "state-snapshots" / snap_id
        assert (snap_dir / "platforms" / "pairing" / "telegram-approved.json").exists()
        assert (snap_dir / "platforms" / "pairing" / "discord-approved.json").exists()
        assert (snap_dir / "pairing" / "matrix-approved.json").exists()
        assert (snap_dir / "feishu_comment_pairing.json").exists()

        with open(snap_dir / "manifest.json") as f:
            meta = json.load(f)
        files = meta["files"]
        assert "platforms/pairing/telegram-approved.json" in files
        assert "platforms/pairing/discord-approved.json" in files
        assert "pairing/matrix-approved.json" in files
        assert "feishu_comment_pairing.json" in files



# ---------------------------------------------------------------------------
# Pre-update backup (hermes update safety net)
# ---------------------------------------------------------------------------

    # -- security: path traversal regression coverage -----------------------
    # Per @egilewski audit on PR #9217: restore_quick_snapshot must reject
    # malicious snapshot_id values (the directory selector) AND malicious
    # rel paths inside the manifest (the per-file selector). Both surfaces
    # need explicit regression tests because they validate independent
    # traversal vectors.



    def test_oversized_db_suppresses_pruning(self, hermes_home, capsys):
        """#68805: an oversized state.db skipped for size must suppress
        pruning so the older complete snapshot (containing the only
        recoverable database) is preserved.

        Reproduces the reviewer's scenario: keep=1 + a state.db exceeding
        the size cap → the new snapshot omits state.db, failed_dbs stays
        empty (the file wasn't unreadable, just too large), and without
        tracking oversized_skipped the older complete snapshot would be
        pruned — losing the only recovery copy.
        """
        import json
        from hermes_cli.backup import create_quick_snapshot, list_quick_snapshots

        # First snapshot: complete (state.db is small, under any cap)
        first_id = create_quick_snapshot(label="complete", hermes_home=hermes_home)
        assert first_id is not None
        first_dir = hermes_home / "state-snapshots" / first_id
        assert (first_dir / "state.db").exists()

        _advance_backup_clock()

        # Second snapshot: state.db exceeds the 1024-byte cap → skipped for
        # size, but small config files (32-54 bytes) still land in the manifest.
        second_id = create_quick_snapshot(
            label="oversized", hermes_home=hermes_home, max_file_size=1024, keep=1
        )
        assert second_id is not None
        second_dir = hermes_home / "state-snapshots" / second_id
        assert not (second_dir / "state.db").exists()

        # Manifest must record the oversized skip
        with open(second_dir / "manifest.json") as f:
            meta = json.load(f)
        assert "state.db" in meta.get("oversized_skipped", [])

        # CRITICAL: the first (complete) snapshot must survive pruning
        # because the second snapshot is incomplete (oversized state.db).
        all_snaps = list_quick_snapshots(limit=100, hermes_home=hermes_home)
        snap_ids = {s["id"] for s in all_snaps}
        assert first_id in snap_ids, (
            f"Complete snapshot {first_id} was pruned by an incomplete "
            f"(oversized) snapshot — the recovery copy was lost!"
        )
        assert second_id in snap_ids

        out = capsys.readouterr().out
        assert "skipping state.db" in out.lower() or "skipping snapshot prune" in out.lower()


class TestQuickSnapshotProjectsKanban:
    """Regression for #52889: projects.db / kanban.db must survive an upgrade.

    Both are per-profile user-created stores outside the git checkout. If they
    are not in the pre-update snapshot, the post-update ``CREATE TABLE IF NOT
    EXISTS`` runs against a missing file and every project / board row is lost.
    """

    @pytest.fixture
    def hermes_home(self, tmp_path):
        home = tmp_path / ".hermes"
        home.mkdir()
        # Minimal critical file so the snapshot is non-empty.
        (home / "config.yaml").write_text("model:\n  provider: openrouter\n")

        for name, table, row in (
            ("projects.db", "projects", ("p1", "demo")),
            ("kanban.db", "tasks", ("t1", "todo")),
        ):
            conn = sqlite3.connect(str(home / name))
            conn.execute(f"CREATE TABLE {table} (id TEXT PRIMARY KEY, data TEXT)")
            conn.execute(f"INSERT INTO {table} VALUES (?, ?)", row)
            conn.commit()
            conn.close()
        return home



    def test_non_default_kanban_board_snapshotted(self, hermes_home):
        """#52889 completeness: non-default boards live at
        <root>/kanban/boards/<slug>/kanban.db, not <root>/kanban.db. The
        ``kanban/boards`` dir entry must capture them too, or multi-board
        users still lose every board except ``default`` on upgrade."""
        from hermes_cli.backup import create_quick_snapshot, restore_quick_snapshot

        board_dir = hermes_home / "kanban" / "boards" / "work"
        board_dir.mkdir(parents=True)
        conn = sqlite3.connect(str(board_dir / "kanban.db"))
        conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO tasks VALUES (?, ?)", ("w1", "ship"))
        conn.commit()
        conn.close()

        snap_id = create_quick_snapshot(hermes_home=hermes_home)
        copy = (
            hermes_home / "state-snapshots" / snap_id
            / "kanban" / "boards" / "work" / "kanban.db"
        )
        assert copy.exists(), "non-default board kanban.db was not snapshotted"

        # Simulate the upgrade wiping the board, then restore it.
        conn = sqlite3.connect(str(board_dir / "kanban.db"))
        conn.execute("DELETE FROM tasks")
        conn.commit()
        conn.close()

        assert restore_quick_snapshot(snap_id, hermes_home=hermes_home) is True
        conn = sqlite3.connect(str(board_dir / "kanban.db"))
        rows = conn.execute("SELECT * FROM tasks").fetchall()
        conn.close()
        assert rows == [("w1", "ship")]



    def test_board_db_copied_wal_safely(self, hermes_home, monkeypatch):
        """#52889 W2: a non-default board's .db (dir-branch) must go through the
        WAL-safe _safe_copy_db, not a raw shutil.copy2, so an open WAL doesn't
        produce an inconsistent copy."""
        import hermes_cli.backup as bk
        from hermes_cli.backup import create_quick_snapshot

        board = hermes_home / "kanban" / "boards" / "work"
        board.mkdir(parents=True)
        conn = sqlite3.connect(str(board / "kanban.db"))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO tasks VALUES ('w1', 'ship')")
        conn.commit()
        conn.close()

        called = {"db": []}
        real = bk._safe_copy_db

        def _spy(src, dst):
            called["db"].append(str(src))
            return real(src, dst)

        monkeypatch.setattr(bk, "_safe_copy_db", _spy)
        snap_id = create_quick_snapshot(hermes_home=hermes_home)
        # The board db was copied via _safe_copy_db (not raw copy).
        assert any(s.endswith("boards/work/kanban.db") for s in called["db"]), called["db"]
        copy = hermes_home / "state-snapshots" / snap_id / "kanban" / "boards" / "work" / "kanban.db"
        rows = sqlite3.connect(str(copy)).execute("SELECT * FROM tasks").fetchall()
        assert rows == [("w1", "ship")]


class TestPreUpdateBackup:
    """Tests for create_pre_update_backup — the auto-backup ``hermes update``
    runs before touching anything."""


    @pytest.fixture
    def hermes_home(self, tmp_path):
        root = tmp_path / ".hermes"
        root.mkdir()
        _make_hermes_tree(root)
        return root


    def test_backup_contents_match_full_backup(self, hermes_home):
        """Pre-update backup should include the same user data that
        ``hermes backup`` would, and should exclude the same directories."""
        from hermes_cli.backup import create_pre_update_backup
        out = create_pre_update_backup(hermes_home=hermes_home)
        assert out is not None
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
        # User data present
        assert "config.yaml" in names
        assert ".env" in names
        assert "sessions/abc123.json" in names
        assert "skills/my-skill/SKILL.md" in names
        assert "profiles/coder/config.yaml" in names
        # hermes-agent repo excluded
        assert not any(n.startswith("hermes-agent/") for n in names)
        # __pycache__ excluded
        assert not any("__pycache__" in n for n in names)
        # pid files excluded
        assert "gateway.pid" not in names


    def test_rotation_keeps_only_n(self, hermes_home):
        """After more than ``keep`` backups are created, older ones are
        pruned automatically."""
        from hermes_cli.backup import create_pre_update_backup

        created = []
        for _ in range(5):
            out = create_pre_update_backup(hermes_home=hermes_home, keep=3)
            created.append(out)
            _advance_backup_clock()

        remaining = sorted(
            p.name for p in (hermes_home / "backups").iterdir()
            if p.name.startswith("pre-update-")
        )
        assert len(remaining) == 3
        # Oldest two should have been pruned
        assert created[0].name not in remaining
        assert created[1].name not in remaining
        # Newest three should remain
        assert created[4].name in remaining






    def test_skips_symlinked_files(self, hermes_home, tmp_path):
        """Pre-update backups must not dereference symlinks outside HERMES_HOME."""
        from hermes_cli.backup import create_pre_update_backup

        outside = tmp_path / "outside-secret.txt"
        outside.write_text("outside secret\n")
        _symlink_file_or_skip(hermes_home / "skills" / "outside-link.txt", outside)

        out = create_pre_update_backup(hermes_home=hermes_home)
        assert out is not None
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            assert "skills/outside-link.txt" not in names
            assert all(zf.read(name) != b"outside secret\n" for name in names)


class TestRunPreUpdateBackup:
    """Tests for the ``_run_pre_update_backup`` wrapper in main.py —
    covers the consolidated off/quick/full mode gate, CLI flags, and
    user-facing output."""

    @pytest.fixture
    def hermes_home(self, tmp_path, monkeypatch):
        root = tmp_path / ".hermes"
        root.mkdir()
        _make_hermes_tree(root)
        # Point HERMES_HOME at the temp dir so config + backup paths resolve here
        monkeypatch.setenv("HERMES_HOME", str(root))
        # Make Path.home() point at tmp_path for anything that uses it
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        # Config reads resolve HERMES_HOME dynamically and their caches are
        # keyed by config path. Do not remove shared modules from sys.modules:
        # other test modules may retain imports from the existing module object.
        return root

    @staticmethod
    def _set_mode(hermes_home, value):
        import yaml
        (hermes_home / "config.yaml").write_text(yaml.safe_dump({
            "_config_version": 22,
            "updates": {"pre_update_backup": value},
        }))

    @staticmethod
    def _zips(hermes_home):
        d = hermes_home / "backups"
        return list(d.glob("pre-update-*.zip")) if d.exists() else []

    @staticmethod
    def _snaps(hermes_home):
        d = hermes_home / "state-snapshots"
        return [p for p in d.iterdir() if p.is_dir()] if d.exists() else []




    def test_config_off_disables_everything_silently(self, hermes_home, capsys):
        """pre_update_backup: off — an explicit opt-out disables the quick
        snapshot too (it previously ran unconditionally), with no output."""
        self._set_mode(hermes_home, "off")
        from hermes_cli.main import _run_pre_update_backup
        snap_id = _run_pre_update_backup(Namespace(no_backup=False, backup=False))
        out = capsys.readouterr().out
        assert snap_id is None
        assert out == ""
        assert not self._snaps(hermes_home)
        assert not self._zips(hermes_home)



    def test_config_full_mode(self, hermes_home, capsys):
        self._set_mode(hermes_home, "full")
        from hermes_cli.main import _run_pre_update_backup
        snap_id = _run_pre_update_backup(Namespace(no_backup=False, backup=False))
        out = capsys.readouterr().out
        assert snap_id is not None
        assert "Pre-update snapshot" in out
        assert "Creating pre-update backup" in out
        assert len(self._zips(hermes_home)) == 1




# ---------------------------------------------------------------------------
# Pre-migration backup (hermes claw migrate safety net)
# ---------------------------------------------------------------------------

class TestPreMigrationBackup:
    """Tests for create_pre_migration_backup — the auto-backup
    ``hermes claw migrate`` runs before mutating ~/.hermes/."""

    @pytest.fixture
    def hermes_home(self, tmp_path):
        root = tmp_path / ".hermes"
        root.mkdir()
        _make_hermes_tree(root)
        return root


    def test_restorable_with_hermes_import(self, hermes_home, tmp_path):
        """The zip produced by pre-migration backup must be a valid Hermes
        backup — `hermes import` should accept it."""
        from hermes_cli.backup import create_pre_migration_backup, _validate_backup_zip
        out = create_pre_migration_backup(hermes_home=hermes_home)
        assert out is not None
        with zipfile.ZipFile(out) as zf:
            valid, _reason = _validate_backup_zip(zf)
        assert valid, "pre-migration zip failed _validate_backup_zip"




    def test_does_not_touch_pre_update_backups(self, hermes_home):
        """Pre-migration rotation must only prune pre-migration-*.zip files,
        leaving pre-update-*.zip backups untouched."""
        from hermes_cli.backup import create_pre_update_backup, create_pre_migration_backup
        update_backup = create_pre_update_backup(hermes_home=hermes_home, keep=5)
        assert update_backup is not None and update_backup.exists()
        # Spin up a lot of migration backups with keep=1
        for _ in range(3):
            out = create_pre_migration_backup(hermes_home=hermes_home, keep=1)
            assert out is not None
            _advance_backup_clock()
        # Update backup must still be there
        assert update_backup.exists(), "pre-migration rotation wrongly pruned the pre-update backup"


# ---------------------------------------------------------------------------
# Cron jobs auto-restore after silent migration loss (issue #34600)
# ---------------------------------------------------------------------------

class TestRestoreCronJobsIfEmptied:
    """`hermes update` config migration can leave cron/jobs.json valid-but-empty,
    silently dropping every scheduled job. `restore_cron_jobs_if_emptied` is the
    post-migration safety net that restores from the pre-update snapshot."""

    @staticmethod
    def _seed_jobs(path: Path, jobs):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"jobs": jobs}))

    def _make_snapshot(self, hermes_home: Path, label="pre-update"):
        from hermes_cli.backup import create_quick_snapshot
        return create_quick_snapshot(label=label, hermes_home=hermes_home, keep=5)

    def test_restores_when_emptied_after_migration(self, tmp_path):
        from hermes_cli.backup import restore_cron_jobs_if_emptied
        hermes_home = tmp_path / ".hermes"
        jobs_path = hermes_home / "cron" / "jobs.json"
        # Pre-update: 3 real jobs.
        self._seed_jobs(jobs_path, [{"id": "a"}, {"id": "b"}, {"id": "c"}])
        snap_id = self._make_snapshot(hermes_home)
        assert snap_id

        # Migration silently empties the file (valid JSON, zero jobs).
        jobs_path.write_text(json.dumps({"jobs": []}))

        result = restore_cron_jobs_if_emptied(snap_id, hermes_home=hermes_home)
        assert result is not None
        assert result["restored"] is True
        assert result["job_count"] == 3
        assert result["snapshot_id"] == snap_id

        # The live file now has the jobs back.
        restored = json.loads(jobs_path.read_text())
        assert len(restored["jobs"]) == 3


    def test_restores_when_partial_job_loss(self, tmp_path):
        """Desktop scheduler overwrites jobs.json with its own small set,
        losing tool-created crons while keeping desktop-tracked ones."""
        from hermes_cli.backup import restore_cron_jobs_if_emptied
        hermes_home = tmp_path / ".hermes"
        jobs_path = hermes_home / "cron" / "jobs.json"
        # Pre-update: 19 jobs (18 tool-created + 1 desktop watchdog).
        self._seed_jobs(
            jobs_path,
            [{"id": f"job-{i}"} for i in range(19)],
        )
        snap_id = self._make_snapshot(hermes_home)
        assert snap_id

        # Desktop scheduler overwrites with only its own 1 job.
        jobs_path.write_text(json.dumps({"jobs": [{"id": "desktop-watchdog"}]}))

        result = restore_cron_jobs_if_emptied(snap_id, hermes_home=hermes_home)
        assert result is not None
        assert result["restored"] is True
        assert result["job_count"] == 19

        # The live file now has all 19 jobs back.
        restored = json.loads(jobs_path.read_text())
        assert len(restored["jobs"]) == 19






# ---------------------------------------------------------------------------
# Memory-provider external paths (~/.honcho, ~/.hindsight, ...) — captured via
# MemoryProvider.backup_paths() and restored to their original home-relative
# location, NOT under HERMES_HOME. (backup/import cycle data-loss fix)
# ---------------------------------------------------------------------------

class TestMemoryProviderExternalPaths:
    def _make_min_tree(self, hermes_home: Path) -> None:
        hermes_home.mkdir(parents=True, exist_ok=True)
        (hermes_home / "config.yaml").write_text("model:\n  provider: openrouter\n")
        (hermes_home / ".env").write_text("OPENROUTER_API_KEY=sk-test\n")
        (hermes_home / "state.db").write_bytes(b"x")


    def test_backup_skips_external_paths_outside_home(self, tmp_path, monkeypatch):
        """A declared path outside the home dir is not portable and must be
        skipped, never archived."""
        hermes_home = tmp_path / ".hermes"
        self._make_min_tree(hermes_home)
        outside = tmp_path.parent / "outside-home-secret"
        outside.mkdir(exist_ok=True)
        (outside / "leak.json").write_text('{"secret":1}')

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        import hermes_cli.backup as backup_mod
        monkeypatch.setattr(
            backup_mod, "_collect_memory_provider_external_paths", lambda: [outside]
        )

        out_zip = tmp_path / "backup.zip"
        backup_mod.run_backup(Namespace(output=str(out_zip)))

        with zipfile.ZipFile(out_zip) as zf:
            names = set(zf.namelist())
        assert not any(n.startswith("_external/") for n in names)
        assert not any("leak.json" in n for n in names)
        (outside / "leak.json").unlink()
        outside.rmdir()

    def test_import_restores_external_to_home_relative_location(self, tmp_path, monkeypatch):
        """_external/ members restore to ~/<relpath>, not under HERMES_HOME,
        and credential-shaped files get 0600."""
        dst_home = tmp_path / "dst"
        dst_home.mkdir()
        hermes_home = dst_home / ".hermes"
        hermes_home.mkdir()

        zip_path = tmp_path / "backup.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("config.yaml", "model: {}\n")
            zf.writestr(".env", "X=1\n")
            zf.writestr("state.db", "")
            zf.writestr("_external/.honcho/config.json", '{"peer":"bob"}')

        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        monkeypatch.setattr(Path, "home", lambda: dst_home)

        from hermes_cli.backup import run_import
        run_import(Namespace(zipfile=str(zip_path), force=True))

        restored = dst_home / ".honcho" / "config.json"
        assert restored.exists()
        assert restored.read_text() == '{"peer":"bob"}'
        # Credential-shaped file tightened.
        assert (restored.stat().st_mode & 0o777) == 0o600
        # External state did NOT leak into HERMES_HOME.
        assert not (hermes_home / "_external").exists()
