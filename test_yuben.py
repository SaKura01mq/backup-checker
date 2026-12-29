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


if __name__ == "__main__":
    unittest.main()
