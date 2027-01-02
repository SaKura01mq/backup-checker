"""余本 · 以原目录缺失为前提，计算和验证恢复所需的数据。"""
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

FORMAT = "yuben/1"
MAX_INDEX = 32 * 1024 * 1024


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    open: object   # Function returning a readable binary context manager.


@dataclass(frozen=True)
class Source:
    label: str
    entries: object  # Function accepting an ExitStack and yielding Entry objects.


@dataclass(frozen=True)
class Row:
    path: str
    size: int
    digest: str
    copies: tuple
    same_name: bool
    packed: bool


@dataclass
class Report:
    rows: list
    folders: list
    tolerate: int

    @property
    def payload_bytes(self):
        return sum({r.digest: r.size for r in self.rows if r.packed}.values())

    @property
    def missing(self):
        return [r.path for r in self.rows if not r.packed and not r.copies]


def _check_name(name):
    if not isinstance(name, str):
        raise ValueError("无效文件名")
    for part in name.split("/"):
        if (not part or part.endswith((" ", ".")) or
                re.search(r'[\\:*?"<>|\x00-\x1f]', part) or
                re.fullmatch(r'(?i:CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³])',
                             part.split(".")[0].rstrip())):
            raise ValueError(f"不支持的路径 {name!r}")


def _walk(root, progress=None):
    pending = [(root, "")]
    while pending:
        parent, prefix = pending.pop()
        with os.scandir(parent) as it:
            entries = sorted(it, key=lambda e: e.name)
        children = []
        for entry in entries:
            if progress:
                progress()
            name = prefix + entry.name
            info = entry.stat(follow_symlinks=False)
            if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                    or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
                raise ValueError(f"请排除链接、重解析点或特殊文件 {entry.path}")
            if stat.S_ISDIR(info.st_mode):
                children.append((entry.path, name + "/"))
            yield name, entry.path, info
        pending.extend(reversed(children))


def _copy(file, size, output=None, progress=None):
    h = hashlib.sha256()
    count = 0
    while True:
        if progress:
            progress()
        chunk = file.read(min(size + 1, 1024 * 1024))
        if not chunk:
            break
        count += len(chunk)
        if count > size:
            raise ValueError("读取时内容大小改变")
        h.update(chunk)
        if output is not None:
            output.write(chunk)
    if count != size:
        raise ValueError("数据不完整，请重新扫描")
    return h.hexdigest()


def _snapshot(root, progress=None, phase="读取原件"):
    files, dirs = [], []
    def read(item):
        name, path, info = item
        with open(path, "rb") as f:
            return [name, info.st_size, _copy(f, info.st_size, progress=progress)]

    def items():
        for item in _walk(root, progress):
            name, _, info = item
            _check_name(name)
            if stat.S_ISDIR(info.st_mode):
                dirs.append(name)
            else:
                yield item

    if progress:
        progress(phase, 0)
    stream = items()
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            batch = list(islice(stream, 256))
            if not batch:
                break
            files.extend(pool.map(read, batch) if len(batch) >= 16 else map(read, batch))
            if progress:
                progress(phase, len(files))
    return files, dirs


def _local_entries(path, stack):
    if path.is_dir():
        for name, p, info in _walk(path):
            if stat.S_ISREG(info.st_mode):
                yield Entry(name, info.st_size, lambda p=p: open(p, "rb"))
    else:
        z = stack.enter_context(ZipFile(path))
        for item in z.infolist():
            if not item.is_dir():
                yield Entry(item.filename, item.file_size, lambda i=item: z.open(i))


def _separate(paths):
    for i, a in enumerate(paths):
        for b in paths[:i]:
            if a == b or a in b.parents or b in a.parents or (a.exists() and b.exists() and a.samefile(b)):
                raise ValueError(f"路径重复或互相包含，请分别选择\n{a}\n{b}")


def _sources(backups, reserved, allow_missing=False):
    result, paths = [], list(reserved)
    for b in backups:
        if isinstance(b, Source):
            source = b
        else:
            try:
                p = Path(b).resolve(strict=True)
            except FileNotFoundError:
                if allow_missing:
                    continue
                raise
            paths.append(p)
            source = Source(str(p), lambda stack, p=p: _local_entries(p, stack))
        if not source.label or any(s.label == source.label for s in result):
            raise ValueError("每个备份来源需要独立的名称")
        result.append(source)
    _separate(paths)
    return result


def _index(files, sources, stack, progress=None):
    sizes = {size for _, size, _ in files}
    hits = {h: {} for _, _, h in files}
    names = set()
    for source in sources:
        if progress:
            progress("匹配来源", 0)
        for i, entry in enumerate(source.entries(stack), 1):
            if progress:
                progress("匹配来源", i)
            names.add(os.path.basename(entry.name).casefold())
            if entry.size not in sizes:
                continue
            with entry.open() as f:
                digest = _copy(f, entry.size, progress=progress)
            if digest in hits:
                hits[digest].setdefault(source.label, entry)
    return hits, names


def _report(files, dirs, hits, names, packed, tolerate):
    return Report([Row(name, size, h, tuple(hits.get(h, ())), os.path.basename(name).casefold() in names,
                       h in packed) for name, size, h in files], dirs, tolerate)


def _fresh(path):
    path = Path(path).absolute()
    _check_name(path.name)
    if os.path.lexists(path):
        raise FileExistsError(f"目标已经存在，请换个名称\n{path}")
    return path.parent.resolve(strict=True) / path.name


def plan(original, backups=(), tolerate=0, output=None, *, progress=None):
    """If output is omitted, perform a read-only analysis."""
    if type(tolerate) is not int or tolerate < 0:
        raise ValueError("容许丢失数必须是非负整数")
    root = Path(original).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("请选择原目录")
    target = _fresh(output) if output is not None else None
    sources = _sources(backups, [root] + ([target] if target else []))
    files, dirs = _snapshot(root, progress)
    with ExitStack() as stack:
        hits, names = _index(files, sources, stack, progress)
    packed = {h for h, matches in hits.items() if len(matches) <= tolerate}
    report = _report(files, dirs, hits, names, packed, tolerate)
    if target:
        index = dict(format=FORMAT, files=files, folders=dirs, packed=sorted(packed), tolerate=tolerate)
        _validate(index)
        raw = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode("utf8")
        if len(raw) > MAX_INDEX:
            raise ValueError("清单超过 32 MiB，请分目录处理")
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            temp = Path(tmp) / "data.zip"
            pending = packed.copy()
            if progress:
                progress("写入补包", 0, len(packed))
            with ZipFile(temp, "x", ZIP_DEFLATED, compresslevel=5) as z:
                z.writestr("index.json", raw)
                for name, size, h in files:
                    if h in pending:
                        with (root / name).open("rb") as f, z.open("data/" + h, "w", force_zip64=True) as out:
                            if _copy(f, size, out, progress) != h:
                                raise ValueError(f"文件已变化，请重试 {name}")
                        pending.remove(h)
                        if progress:
                            progress("写入补包", len(packed)-len(pending), len(packed))
            if _snapshot(root, progress, "复核原件") != (files, dirs):
                raise ValueError("制作时原目录发生变化，请停止写入后重试")
            check = recover(temp, sources, progress=progress)
            if any(not row.packed and len(row.copies) <= tolerate for row in check.rows):
                raise ValueError("备份来源发生变化，请重试")
            if progress:
                progress()
            _publish(temp, target)
    return report


def _publish(temp, target):
    # On Windows rename never overwrites an existing destination.
    if os.path.lexists(target):
        raise FileExistsError(str(target))
    temp.rename(target)


def _validate(d):
    if (not isinstance(d, dict) or d.get("format") != FORMAT or
            any(not isinstance(d.get(k), list) for k in ("files", "folders", "packed")) or
            type(d.get("tolerate")) is not int or d["tolerate"] < 0):
        raise ValueError("无法识别余本清单")
    seen, folders, sizes = set(), set(d["folders"]), {}
    def add(name):
        _check_name(name)
        parent = name.rpartition("/")[0]
        if name.casefold() in seen or (parent and parent not in folders):
            raise ValueError(f"路径冲突或缺少父目录 {name}")
        seen.add(name.casefold())
    for name in d["folders"]:
        add(name)
    for name, n, h in d["files"]:
        add(name)
        if (type(n) is not int or n < 0 or not isinstance(h, str)
                or not re.fullmatch("[a-f0-9]{64}", h) or sizes.setdefault(h, n) != n):
            raise ValueError("无效的内容记录")
    if len(set(d["packed"])) != len(d["packed"]) or not set(d["packed"]).issubset(sizes):
        raise ValueError("补包内容索引无效")
    return sizes


def recover(package, backups=(), destination=None, *, progress=None):
    """With no destination, verify availability and list every missing file."""
    package = Path(package).resolve(strict=True)
    target = _fresh(destination) if destination is not None else None
    reserved = [package] + ([target] if target else [])
    _separate(reserved)
    with ExitStack() as stack:
        z = stack.enter_context(ZipFile(package))
        if len(z.namelist()) != len(set(z.namelist())) or "index.json" not in z.namelist():
            raise ValueError("补包缺少清单或存在重复条目")
        if z.getinfo("index.json").file_size > MAX_INDEX:
            raise ValueError("清单过大")
        index = json.loads(z.read("index.json"))
        sizes = _validate(index)
        files, dirs, packed = index["files"], index["folders"], set(index["packed"])
        blobs = {}
        for i, h in enumerate(packed):
            if progress:
                progress("检查包内数据", i, len(packed))
            key = "data/" + h
            if key not in z.NameToInfo or z.getinfo(key).file_size != sizes[h]:
                raise ValueError(f"补包内容缺失 {h[:12]}")
            if not target:
                with z.open(key) as f:
                    if _copy(f, sizes[h], progress=progress) != h:
                        raise ValueError("补包内容损坏")
            blobs[h] = Entry(key, sizes[h], lambda key=key: z.open(key))
        needed = [item for item in files if item[2] not in packed]
        sources = _sources(backups, reserved, allow_missing=True) if needed else []
        hits, names = _index(needed, sources, stack, progress)
        report = _report(files, dirs, hits, names, packed, index["tolerate"])
        if not target:
            return report
        missing = report.missing
        if missing:
            raise ValueError(f"缺少 {len(missing)} 个文件，请补充来源\n" + "\n".join(missing[:6]))
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            staging = Path(tmp) / "restore"
            staging.mkdir()
            for name in sorted(dirs, key=lambda s: s.count("/")):
                if progress:
                    progress()
                (staging / name).mkdir()
            for i, (name, n, h) in enumerate(files, 1):
                if progress:
                    progress("还原文件", i-1, len(files))
                entry = blobs.get(h) or next(iter(hits[h].values()))
                with entry.open() as f, (staging / name).open("xb") as out:
                    if _copy(f, n, out, progress) != h:
                        raise ValueError(f"恢复时内容发生变化 {name}")
            actual, actual_dirs = _snapshot(staging, progress, "复核还原结果")
            if sorted(actual) != sorted(files) or sorted(actual_dirs) != sorted(dirs):
                raise ValueError("还原后的文件或目录与清单不一致")
            if progress:
                progress()
            _publish(staging, target)
    return report
