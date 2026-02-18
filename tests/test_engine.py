"""Tests for cloud_scythe.engine module."""

import subprocess
from unittest.mock import MagicMock, patch

from cloud_scythe.engine import pCloudEngine


class TestCheckRcloneVersion:
    @patch("subprocess.run")
    def test_valid_version(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="rclone v1.65.0\n- os/version: ...\n",
        )
        ok, msg = pCloudEngine.check_rclone_version()
        assert ok is True
        assert "1.65.0" in msg

    @patch("subprocess.run")
    def test_old_version(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="rclone v1.40.0\n",
        )
        ok, msg = pCloudEngine.check_rclone_version()
        assert ok is False
        assert "minimum" in msg.lower()

    @patch("subprocess.run", side_effect=FileNotFoundError)
    def test_not_installed(self, mock_run: MagicMock) -> None:
        ok, msg = pCloudEngine.check_rclone_version()
        assert ok is False
        assert "not installed" in msg

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired("rclone", 10))
    def test_timeout(self, mock_run: MagicMock) -> None:
        ok, msg = pCloudEngine.check_rclone_version()
        assert ok is False
        assert "timed out" in msg

    @patch("subprocess.run")
    def test_unparseable_version(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="some unexpected output\n",
        )
        ok, msg = pCloudEngine.check_rclone_version()
        assert ok is False
        assert "parse" in msg.lower()


class TestValidatePath:
    def test_normal_path(self) -> None:
        assert pCloudEngine.validate_path("/photos/vacation") is True

    def test_protected_backup(self) -> None:
        assert pCloudEngine.validate_path("/Backup/important") is False

    def test_protected_config(self) -> None:
        assert pCloudEngine.validate_path("/.config/app") is False

    def test_protected_ssh(self) -> None:
        assert pCloudEngine.validate_path("/.ssh/keys") is False

    def test_protected_donotdelete(self) -> None:
        assert pCloudEngine.validate_path("/DoNotDelete/stuff") is False

    def test_protected_system(self) -> None:
        assert pCloudEngine.validate_path("/System/files") is False

    def test_root(self) -> None:
        assert pCloudEngine.validate_path("/") is True

    def test_nested_normal(self) -> None:
        assert pCloudEngine.validate_path("/music/rock/album") is True


class TestGetRemotes:
    @patch("subprocess.run")
    def test_returns_remotes(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout="pcloud:\ngdrive:\n",
        )
        engine = pCloudEngine("test")
        remotes = engine.get_remotes()
        assert len(remotes) == 2
        assert "pcloud:" in remotes

    @patch("subprocess.run", side_effect=FileNotFoundError)
    def test_rclone_missing(self, mock_run: MagicMock) -> None:
        engine = pCloudEngine("test")
        remotes = engine.get_remotes()
        assert remotes == []

    @patch("subprocess.run")
    def test_empty_output(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stdout="\n")
        engine = pCloudEngine("test")
        remotes = engine.get_remotes()
        assert remotes == []


class TestDeletePaths:
    @patch("subprocess.run")
    def test_dry_run_does_not_call_rclone(self, mock_run: MagicMock) -> None:
        engine = pCloudEngine("test", dry_run=True)
        with patch.object(engine, "_write_audit_log"):
            succeeded, failed = engine.delete_paths(["/photos/old.jpg"])
        assert len(succeeded) == 1
        assert len(failed) == 0
        mock_run.assert_not_called()

    @patch("subprocess.run")
    def test_protected_path_rejected(self, mock_run: MagicMock) -> None:
        engine = pCloudEngine("test", dry_run=False)
        succeeded, failed = engine.delete_paths(["/Backup/file.txt"])
        assert len(succeeded) == 0
        assert len(failed) == 1
        mock_run.assert_not_called()

    @patch("subprocess.run")
    def test_successful_delete(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stderr="")
        engine = pCloudEngine("test", dry_run=False)
        with patch.object(engine, "_write_audit_log"):
            succeeded, failed = engine.delete_paths(["/photos/old.jpg"])
        assert len(succeeded) == 1
        assert len(failed) == 0

    @patch("subprocess.run")
    def test_failed_delete(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=1, stderr="not found")
        engine = pCloudEngine("test", dry_run=False)
        succeeded, failed = engine.delete_paths(["/photos/missing.jpg"])
        assert len(succeeded) == 0
        assert len(failed) == 1

    @patch("subprocess.run")
    def test_purge_mode(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stderr="")
        engine = pCloudEngine("test", dry_run=False)
        with patch.object(engine, "_write_audit_log"):
            engine.delete_paths(["/photos/dir"], purge=True)
        call_args = mock_run.call_args[0][0]
        assert "purge" in call_args

    @patch("subprocess.run")
    def test_uses_double_dash_separator(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stderr="")
        engine = pCloudEngine("test", dry_run=False)
        with patch.object(engine, "_write_audit_log"):
            engine.delete_paths(["/photos/file.jpg"])
        call_args = mock_run.call_args[0][0]
        assert "--" in call_args


class TestEngineInit:
    def test_remote_formatting(self) -> None:
        engine = pCloudEngine("pcloud")
        assert engine.remote == "pcloud:"

    def test_remote_with_colon(self) -> None:
        engine = pCloudEngine("pcloud:")
        assert engine.remote == "pcloud:"

    def test_empty_remote(self) -> None:
        engine = pCloudEngine("")
        assert engine.remote == ""

    def test_dry_run_flag(self) -> None:
        engine = pCloudEngine("test", dry_run=True)
        assert engine.dry_run is True
