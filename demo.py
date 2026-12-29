"""用临时样本演练原目录丢失和备份缺失。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from yuben import plan, recover


def contents(folder):
    return {p.relative_to(folder): p.read_bytes() if p.is_file() else None
            for p in folder.rglob("*")}


def demo(base):
    source = base / "project"
    (source / "empty").mkdir(parents=True)
    (source / "notes").mkdir()
    (source / "keep.txt").write_bytes(b"To be recovered from a ZIP under a new name.\r\n")
    (source / "notes" / "说明.txt").write_bytes("内容已更新。\r\n第二行。".encode("utf-8"))
    (source / "new.txt").write_bytes(b"version2")
    (source / "copy.txt").write_bytes(b"version2")
    (source / "zero.bin").touch()
    (source / "photo.bin").write_bytes(bytes(range(256)) * 4096)
    expected = contents(source)
    old = base / "old.zip"
    with ZipFile(old, "w") as z:
        z.write(source / "keep.txt", "other/renamed.dat")
        z.writestr("new.txt", b"version1")
        z.write(source / "photo.bin", "photo.bin")

    patch = base / "patch.zip"
    full = base / "full.zip"
    normal = plan(source, [old], output=patch)
    extra = plan(source, [old], tolerate=1, output=full)
    assert normal.payload_bytes == 40 and extra.payload_bytes == 1_048_662
    print(f"普通补包需补存 {normal.payload_bytes} 字节，独立包需补存 {extra.payload_bytes:,} 字节")

    source.rename(base / "offline")
    missing = recover(patch).missing
    assert set(missing) == {"keep.txt", "photo.bin"}
    print("单用普通补包还缺", "、".join(missing))
    for package, backups in [(patch, [old]), (full, [])]:
        restored = base / package.stem
        recover(package, backups, restored)
        assert contents(restored) == expected
        print(package.name, "还原成功，文件内容和目录结构一致")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        demo(Path(tmp))
