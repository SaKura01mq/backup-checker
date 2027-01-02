import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App


class Desktop(unittest.TestCase):
    def test_check_create_reopen_restore(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root)

        def finish():
            deadline = time.monotonic()+10
            while app.busy and time.monotonic()<deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)
            self.assertIsNotNone(app.report)

        with tempfile.TemporaryDirectory() as folder, patch("app.messagebox") as messages:
            base = Path(folder)
            source = base/"项目"
            source.mkdir()
            (source/"一.txt").write_bytes(b"ok")
            backup = base/"备份"
            backup.mkdir()
            (backup/"改名.txt").write_bytes(b"ok")
            (source/"二.txt").write_bytes(b"extra")
            package = base/"测试.zip"
            with patch("app.filedialog.askdirectory", side_effect=[str(source),str(backup)]):
                app.pick.invoke()
                app.add(False)
            app.scan.invoke()
            finish()
            self.assertEqual(app.report.payload_bytes,5)
            with patch("app.filedialog.asksaveasfilename",return_value=str(package)):
                app.write.invoke()
                finish()
            self.assertTrue(package.is_file())
            app.tabs[1].invoke()
            with patch("app.filedialog.askopenfilename",return_value=str(package)):
                app.pick.invoke()
            app.scan.invoke()
            finish()
            self.assertEqual(app.report.missing,[])
            with patch("app.filedialog.askdirectory",return_value=folder):
                app.write.invoke()
                finish()
            self.assertEqual((base/"测试_还原"/"二.txt").read_bytes(),b"extra")
            self.assertEqual((base/"测试_还原"/"一.txt").read_bytes(),b"ok")
            messages.showerror.assert_not_called()
            self.assertEqual(messages.showinfo.call_count,2)

    def test_pages_and_cancel_paused_scan(self):
        from yuben import Report, Row
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root)
        rows = [Row(str(i), 0, "a"*64, (), False, True) for i in range(251)]
        app.display(Report(rows, [], 0))
        self.assertEqual(len(app.tree.get_children()), 250)
        app.following.invoke()
        self.assertEqual(app.tree.get_children(), ("250",))
        app.previous.invoke()
        self.assertEqual(app.tree.get_children()[0], "0")
        with tempfile.TemporaryDirectory() as folder, patch("app.messagebox") as messages:
            app.item = folder
            for i in range(50):
                (Path(folder)/str(i)).touch()
            app.scan.invoke()
            app.pause.invoke()
            self.assertFalse(app.running.is_set())
            app.pause.invoke()
            self.assertTrue(app.running.is_set())
            app.pause.invoke()
            app.cancel.invoke()
            deadline = time.monotonic()+5
            while app.busy and time.monotonic()<deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)
            self.assertEqual(app.status["text"], "已取消")
            self.assertIsNone(app.report)
            messages.showerror.assert_not_called()
