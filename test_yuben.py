import io
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from yuben import plan, recover, Source, Entry


class Recovery(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p = Path(t.name)
        self.original = self.p / "原件"
        self.pack = self.p / "补包.zip"
        self.out = self.p / "还原"
        self.a = self.p / "A"
        self.b = self.p / "B.zip"
        self.a.mkdir()
        (self.original/"空目录").mkdir(parents=True)
        (self.original/"a.txt").write_bytes(b"new")
        (self.original/"same.txt").write_bytes(b"new")
        (self.original/"b").write_bytes(b"second")
        (self.original/"zero").touch()
        (self.a/"a.txt").write_bytes(b"old")
        (self.a/"renamed").write_bytes(b"second")
        (self.a/"another").write_bytes(b"second")
        with ZipFile(self.b,"w") as z:
            z.writestr("dir/copy", b"second")
            z.writestr("old/a.txt", b"old")

    def test_restore_without_original(self):
        r = plan(self.original, [self.a], output=self.pack)
        self.assertEqual(r.payload_bytes, 3)
        self.assertTrue(r.rows[0].same_name and r.rows[0].packed)
        with ZipFile(self.pack) as z:
            self.assertEqual(len(z.namelist()), 3)
            self.assertNotIn(str(self.original).encode(), z.read("index.json"))
        moved = self.p / "gone"
        self.original.rename(moved)
        recover(self.pack, [self.a], self.out)
        self.assertEqual(plan(moved).rows, plan(self.out).rows)
        self.assertTrue((self.out / "空目录").is_dir())

    def test_two_entries_in_one_store_are_one_vote(self):
        r = plan(self.original, [self.a], 1, self.pack)
        self.assertEqual(r.payload_bytes, 9)
        recover(self.pack, [], self.out)

    def test_loss_of_any_one_store(self):
        r = plan(self.original, [self.a,self.b], 1, self.pack)
        self.assertEqual(r.payload_bytes, 3)
        for i, store in enumerate([self.a,self.b]):
            out = self.p / str(i)
            recover(self.pack, [store], out)
            self.assertEqual(plan(self.original).rows, plan(out).rows)

    def test_missing_and_changed_are_not_silently_accepted(self):
        plan(self.original, [self.b], output=self.pack)
        self.assertEqual(recover(self.pack).missing, ["b"])
        with ZipFile(self.b, "w") as z:
            z.writestr("dir/copy", b"socond")
        with self.assertRaises(ValueError):
            recover(self.pack,[self.b],self.out)
        self.assertFalse(self.out.exists())

    def test_destination_is_exclusive(self):
        plan(self.original, [], output=self.pack)
        with self.assertRaises(FileExistsError):
            plan(self.original, [], output=self.pack)
        with self.assertRaises(FileExistsError):
            recover(self.pack, [], self.a)
        self.assertEqual((self.a/"a.txt").read_bytes(),b"old")

    def test_reject_overlaps(self):
        for paths in [[self.a,self.a], [self.p], [self.original/"空目录"]]:
            with self.assertRaises(ValueError):
                plan(self.original, paths)
        with self.assertRaises(ValueError):
            plan(self.original, [], output=self.original/"bad.zip")

    def test_reject_bad_paths(self):
        plan(self.original, [], output=self.pack)
        with ZipFile(self.pack) as z:
            data = json.loads(z.read("index.json"))
        for path in ["../x","x:y","a\\b","CON.txt","bad.","a/b","ZERO","/abs"]:
            data["files"][0][0] = path
            with ZipFile(self.b,"w") as z:
                z.writestr("index.json",json.dumps(data))
            with self.assertRaises(ValueError):
                recover(self.b, [], self.out)
            self.assertFalse(self.out.exists())

    def test_corrupt_blob(self):
        plan(self.original, [], output=self.pack)
        with ZipFile(self.pack) as src, ZipFile(self.b, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                dst.writestr(name,b"xxx" if data==b"new" else data)
        with self.assertRaises(ValueError):
            recover(self.b, [], self.out)
        self.assertFalse(self.out.exists())

    def test_custom_provider(self):
        remote = Source("memory",lambda stack:[Entry("custom",3,lambda:io.BytesIO(b"new"))])
        self.assertEqual(plan(self.original,[remote],0,self.pack).payload_bytes,6)
        recover(self.pack,[remote],self.out)
        self.assertEqual((self.out/"a.txt").read_bytes(),b"new")

    def test_changed_source_during_scan(self):
        def change(stack):
            (self.original/"a.txt").write_bytes(b"edited")
            return []
        with self.assertRaises(ValueError):
            plan(self.original,[Source("change",change)],0,self.pack)
        self.assertFalse(self.pack.exists())


    def test_full_package_never_opens_sources(self):
        plan(self.original, [self.a], 1, self.pack)
        unavailable = Source("offline", lambda stack: self.fail("opened unused source"))
        sources = [self.p/"removed", unavailable]
        self.assertFalse(recover(self.pack, sources).missing)
        recover(self.pack, sources, self.out)
        self.assertEqual(plan(self.original).rows, plan(self.out).rows)

    def test_partial_ignores_missing_source_and_packed_sizes(self):
        plan(self.original, [self.a], output=self.pack)
        self.a.rename(self.p/"moved")
        self.assertEqual(recover(self.pack, [self.a]).missing, ["b"])
        unused = Entry("old", 3, lambda: self.fail("read packed size"))
        source = Source("extra", lambda stack: [unused])
        recover(self.pack, [self.a, source, self.b], self.out)
        self.assertEqual((self.out/"b").read_bytes(), b"second")

    def test_cancel_cleans_staging(self):
        from concurrent.futures import CancelledError
        def cancel(phase=None, done=0, total=0):
            if phase in ("写入补包", "还原文件") and done == 1:
                raise CancelledError()
        before = set(self.p.iterdir())
        with self.assertRaises(CancelledError):
            plan(self.original, output=self.pack, progress=cancel)
        self.assertEqual(set(self.p.iterdir()), before)
        plan(self.original, output=self.pack)
        with self.assertRaises(CancelledError):
            recover(self.pack, destination=self.out, progress=cancel)
        self.assertEqual(set(self.p.iterdir()), before | {self.pack})

    def test_parallel_hash_and_same_size_edit(self):
        for i in range(300):
            (self.original/str(i)).write_bytes(str(i).encode())
        def change(stack):
            (self.original/"123").write_bytes(b"abc")
            return []
        with self.assertRaises(ValueError):
            plan(self.original, [Source("change", change)], output=self.pack)
        self.assertFalse(self.pack.exists())


if __name__ == "__main__":
    unittest.main()
