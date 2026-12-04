import io
import stat
import tarfile

import pytest

from renewz_worker.safe_extract import UnsafeArchive, safe_extract


def _tar(*members: tuple[tarfile.TarInfo, bytes | None]) -> io.BytesIO:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for info, data in members:
            if data is not None:
                info.size = len(data)
            tar.addfile(info, io.BytesIO(data) if data is not None else None)
    buf.seek(0)
    return buf


def _file(name: str, data: bytes = b"x", mode: int = 0o755) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.mode = mode
    return info, data


def _special(name: str, kind: bytes, linkname: str = "") -> tuple[tarfile.TarInfo, None]:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = linkname
    return info, None


def test_extracts_regular_files_non_executable_and_strips_top_dir(tmp_path):
    res = safe_extract(
        _tar(_file("repo-abc/README.md", b"hi"), _file("repo-abc/src/app.py", b"print(1)")),
        tmp_path,
        max_bytes=1000,
        max_files=10,
    )
    assert sorted(res.files) == ["README.md", "src/app.py"]
    mode = (tmp_path / "src/app.py").stat().st_mode
    assert not mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.mark.parametrize("name", ["repo/../../etc/passwd", "/etc/passwd", "repo/..\\..\\x"])
def test_rejects_traversal_and_absolute_paths(tmp_path, name):
    with pytest.raises(UnsafeArchive):
        safe_extract(_tar(_file(name)), tmp_path / "out", max_bytes=1000, max_files=10)


def test_symlinks_hardlinks_and_devices_are_never_materialised(tmp_path):
    res = safe_extract(
        _tar(
            _special("repo/link", tarfile.SYMTYPE, "/etc/passwd"),
            _special("repo/hard", tarfile.LNKTYPE, "repo/README.md"),
            _special("repo/dev", tarfile.CHRTYPE),
            _special("repo/fifo", tarfile.FIFOTYPE),
            _file("repo/README.md"),
        ),
        tmp_path,
        max_bytes=1000,
        max_files=10,
    )
    assert res.files == ["README.md"]
    assert len(res.rejected) == 4
    assert not (tmp_path / "link").exists() and not (tmp_path / "dev").exists()


def test_byte_and_file_limits_truncate(tmp_path):
    res = safe_extract(
        _tar(*[_file(f"r/f{i}.txt", b"a" * 10) for i in range(5)]),
        tmp_path / "a",
        max_bytes=1000,
        max_files=3,
    )
    assert res.truncated and len(res.files) == 3
    res = safe_extract(_tar(_file("r/big.bin", b"a" * 5000)), tmp_path / "b", max_bytes=1000, max_files=10)
    assert res.truncated and res.files == []


def test_skips_vendor_dirs_and_lockfiles(tmp_path):
    res = safe_extract(
        _tar(_file("r/node_modules/x/index.js"), _file("r/package-lock.json"), _file("r/src/a.ts")),
        tmp_path,
        max_bytes=1000,
        max_files=10,
    )
    assert res.files == ["src/a.ts"]
    assert sorted(res.skipped) == ["node_modules/x/index.js", "package-lock.json"]
