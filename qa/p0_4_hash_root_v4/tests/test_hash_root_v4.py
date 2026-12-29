"""P0-4 v4 hash-root hardening regression tests (isolated copy only)."""
import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "repro_p04v4", ROOT / "engines/reproducibility/reproducibility.py")
repro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repro)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("SDP_HASH_ROOT", raising=False)
    monkeypatch.delenv("PV_LOCAL_MODE", raising=False)


def local(monkeypatch, value):
    monkeypatch.setenv("PV_LOCAL_MODE", "1")
    monkeypatch.setenv("SDP_HASH_ROOT", value)


# Requirement 1: filesystem/drive roots rejected
@pytest.mark.parametrize("value", ["/", "C:\\", "C:/", "c:", "D:\\\\"])
def test_drive_and_filesystem_roots_rejected(monkeypatch, value):
    local(monkeypatch, value)
    with pytest.raises(ValueError):
        repro.approved_hash_root()


# Requirement 2: home and broader parents rejected
def test_home_rejected(monkeypatch):
    local(monkeypatch, str(Path.home()))
    with pytest.raises(ValueError):
        repro.approved_hash_root()


def test_home_parent_rejected(monkeypatch):
    local(monkeypatch, str(Path.home().resolve().parent))
    with pytest.raises(ValueError):
        repro.approved_hash_root()


# Requirement 3: absolute existing directory required
def test_nonexistent_rejected(monkeypatch, tmp_path):
    local(monkeypatch, str(tmp_path / "does-not-exist"))
    with pytest.raises(ValueError):
        repro.approved_hash_root()


def test_file_as_root_rejected(monkeypatch, tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("x")
    local(monkeypatch, str(f))
    with pytest.raises(ValueError):
        repro.approved_hash_root()


def test_valid_local_root_accepted(monkeypatch, tmp_path):
    local(monkeypatch, str(tmp_path))
    assert repro.approved_hash_root() == tmp_path.resolve()


# Requirement 4: relative / ambiguous paths rejected
@pytest.mark.parametrize("value", ["relative/path", ".", "..", "~/data",
                                   "C:foo", "C:relative\\path"])
def test_relative_paths_rejected(monkeypatch, value):
    local(monkeypatch, value)
    with pytest.raises(ValueError):
        repro.approved_hash_root()


def test_empty_env_uses_default_root(monkeypatch):
    monkeypatch.setenv("SDP_HASH_ROOT", "   ")
    assert repro.approved_hash_root() == repro.ROOT.resolve()


def test_unset_env_uses_default_root():
    assert repro.approved_hash_root() == repro.ROOT.resolve()


# Requirement 5: multi-user mode env cannot broaden root
@pytest.mark.parametrize("mode", [None, "0", "true", ""])
def test_multiuser_env_root_rejected(monkeypatch, tmp_path, mode):
    if mode is not None:
        monkeypatch.setenv("PV_LOCAL_MODE", mode)
    monkeypatch.setenv("SDP_HASH_ROOT", str(tmp_path))
    with pytest.raises(ValueError):
        repro.approved_hash_root()


def test_multiuser_file_entry_refused_not_hashed(monkeypatch, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    monkeypatch.setenv("SDP_HASH_ROOT", str(tmp_path))
    with pytest.raises(ValueError):
        repro.file_entry(str(secret))


# Requirement 6: symlink resolution + resolved containment preserved
def test_symlink_escape_not_followed(monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    link = root / "link.txt"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("symlink unavailable")
    local(monkeypatch, str(root))
    entry = repro.file_entry("link.txt")
    assert entry["sha256"] is None
    assert entry["exists"] is False


def test_file_inside_root_hashed(monkeypatch, tmp_path):
    f = tmp_path / "data.txt"
    f.write_bytes(b"hello")
    local(monkeypatch, str(tmp_path))
    entry = repro.file_entry("data.txt")
    assert entry["sha256"] == hashlib.sha256(b"hello").hexdigest()


def test_traversal_outside_root_not_hashed(monkeypatch, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside.txt").write_text("x")
    local(monkeypatch, str(root))
    entry = repro.file_entry("../outside.txt")
    assert entry["sha256"] is None


def test_symlinked_root_resolved(monkeypatch, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.txt").write_text("a")
    link = tmp_path / "linkroot"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlink unavailable")
    local(monkeypatch, str(link))
    assert repro.approved_hash_root() == real.resolve()
    assert repro.file_entry("a.txt")["sha256"] is not None
