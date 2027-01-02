"""余本 Windows 客户端。"""
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from queue import Queue, Empty
from threading import Thread, Event
from concurrent.futures import CancelledError
from tkinter import filedialog, ttk, messagebox

from yuben import plan, recover

NAVY, GREEN, INK, SOFT = "#13293b", "#007969", "#172e40", "#eaf0f3"


def size(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:,} B" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024


class App:
    def __init__(self, root):
        self.root = root
        root.title("余本   /   恢复演练")
        root.geometry("1010x716")
        root.minsize(850, 640)
        root.configure(bg="white")
        root.option_add("*Font", ("Microsoft YaHei UI", 10))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.busy = False
        self.controls = []
        self.sources = []
        self.item = ""
        self.restore = False
        self.loss = tk.BooleanVar()
        self.results = Queue()
        head = tk.Frame(root, bg=NAVY, padx=24, pady=13)
        head.pack(fill="x")
        tk.Label(head, text="余本", fg="white", bg=NAVY,
                 font=("Microsoft YaHei UI", 17, "bold")).pack(side="left")
        tk.Label(head, text="   /    恢复演练", fg="#b8d3dd", bg=NAVY).pack(side="left")
        tk.Label(head, text="本地处理    ·    不覆盖已有文件", fg="#b4e3d3", bg=NAVY).pack(side="right")

        main = tk.Frame(root, bg="white", padx=23, pady=14)
        main.pack(fill="both", expand=True)
        def line():
            row = tk.Frame(main, bg="white")
            row.pack(fill="x", pady=4)
            return row

        def button(parent, text, call, side="left", primary=False):
            b = tk.Button(parent, text=text, command=call, relief="flat", bd=0, padx=13, pady=6,
                          bg=GREEN if primary else SOFT, fg="white" if primary else INK,
                          activebackground="#bee8e0", activeforeground=INK, cursor="hand2")
            b.pack(side=side, padx=(0, 7))
            self.controls.append(b)
            return b

        top = line()
        self.tabs = [button(top, "检查与补存", lambda: self.switch(False)),
                     button(top, "验证与还原", lambda: self.switch(True))]
        self.policy = tk.Checkbutton(top, text="再丢任意一个备份来源也能恢复", variable=self.loss,
                                     bg="white", activebackground="white", fg=INK, command=self.clear)
        self.policy.pack(side="right")
        self.controls.append(self.policy)
        self.explain = tk.Label(line(), anchor="w", fg="#4b6375", bg="white")
        self.explain.pack(fill="x")
        pick = line()
        self.pick = button(pick, "", self.browse)
        self.chosen = tk.StringVar()
        tk.Entry(pick, textvariable=self.chosen, readonlybackground="#f5f7f9", fg=INK,
                 relief="flat", state="readonly").pack(fill="both", expand=True)
        backup = line()
        tk.Label(backup, text="备份来源    ", bg="white", fg=INK).pack(side="left")
        button(backup, "+  文件夹", lambda: self.add(False))
        button(backup, "+  ZIP 文件", lambda: self.add(True))
        button(backup, "移除选中", self.remove, "right")
        frame = line()
        self.list = tk.Listbox(frame, height=3, bg="#f5f7f9", relief="flat", highlightthickness=0,
                               fg=INK, selectbackground=GREEN, exportselection=False)
        bar = ttk.Scrollbar(frame, command=self.list.yview)
        self.list.config(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.list.pack(fill="x", expand=True)
        actions = line()
        self.scan = button(actions, "开始检查", lambda: self.run(False), primary=True)
        self.write = button(actions, "", lambda: self.run(True))
        self.pause = button(actions, "暂停", self.toggle_pause)
        self.cancel = button(actions, "取消", self.stop)
        self.status = tk.Label(actions, text="", fg=GREEN, bg="white", anchor="e")
        self.status.pack(side="right")
        self.progress = ttk.Progressbar(main, mode="indeterminate")
        self.progress.pack(fill="x", pady=6)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", rowheight=27, font=("Microsoft YaHei UI", 10), borderwidth=0)
        style.configure("Treeview.Heading", background=SOFT, foreground=INK, relief="flat",
                        font=("Microsoft YaHei UI", 10), padding=6)
        style.map("Treeview", background=[("selected", "#d6f3ed")], foreground=[("selected", INK)])
        bottom = tk.Frame(main, bg="white")
        bottom.pack(side="bottom", fill="x")
        self.previous = button(bottom, "上一页", lambda: self.page(self.offset-250))
        self.following = button(bottom, "下一页", lambda: self.page(self.offset+250))
        self.counter = tk.Label(bottom, bg="white")
        self.counter.pack(side="left")
        self.note = tk.StringVar()
        tk.Entry(bottom, textvariable=self.note, state="readonly", readonlybackground="white", fg="#506878",
                 relief="flat").pack(fill="x", pady=8)
        table = tk.Frame(main)
        table.pack(expand=True, fill="both")
        self.tree = ttk.Treeview(table, columns=("path","bytes","copies","state"), show="headings")
        for key, caption, width in zip(self.tree["columns"], ("原相对路径","文件大小","匹配来源数","检查结果"),
                                       (380,105,95,195)):
            self.tree.heading(key, text=caption, anchor="w")
            self.tree.column(key, width=width, anchor="w")
        self.tree.tag_configure("need", foreground="#9e4907")
        self.tree.tag_configure("ok", foreground=GREEN)
        bar = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.config(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>",self.detail)
        self.switch(False)

    def close(self):
        if not self.busy:
            self.root.destroy()
        else:
            self.status.config(text="正在校验文件，完成后可关闭")

    def switch(self, restore):
        if self.restore != restore:
            self.item = ""
        self.restore = restore
        for i, b in enumerate(self.tabs):
            b.config(bg=NAVY if i == restore else SOFT, fg="white" if i == restore else INK)
        self.explain.config(text=("选择余本生成的补包和仍可用的备份。无需原目录。还原时会新建子目录。"
                                  if restore else "选择原目录和已有备份，查看缺少哪些内容。补包依赖匹配的备份。未添加来源时制作完整包。"))
        self.pick.config(text="选择补包" if restore else "选择原目录")
        self.write.config(text="还原到新目录…" if restore else "生成补包…")
        self.chosen.set(self.item)
        self.policy.config(state="disabled" if restore else "normal")
        self.clear()

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self.status.config(text="等待读取")
        self.order = []
        self.offset = 0
        self.counter.config(text="")
        for b in (self.previous, self.following, self.pause, self.cancel):
            b.config(state="disabled")
        self.note.set("同一硬盘中的多个来源可能同时丢失。请将补包与备份分开保管。")
        self.report = None

    def browse(self):
        name = (filedialog.askopenfilename(title="选择余本补包", filetypes=[("余本 ZIP","*.zip")])
                if self.restore else filedialog.askdirectory(title="选择要保护的原目录",mustexist=True))
        if name:
            self.item = name
            self.chosen.set(name)
            self.clear()

    def add(self, archive):
        names = (filedialog.askopenfilenames(title="添加 ZIP 来源",filetypes=[("ZIP","*.zip")])
                 if archive else [filedialog.askdirectory(title="添加一个独立来源",mustexist=True)])
        for path in names:
            if path and path not in self.sources:
                self.sources.append(path)
                self.list.insert("end", path)
                self.clear()

    def remove(self):
        for i in reversed(self.list.curselection()):
            self.sources.pop(i)
            self.list.delete(i)
            self.clear()

    def toggle_pause(self):
        if self.running.is_set():
            self.running.clear()
            self.pause.config(text="继续")
            self.status.config(text="暂停中")
        else:
            self.running.set()
            self.pause.config(text="暂停")

    def stop(self):
        self.cancelled.set()
        self.running.set()
        self.pause.config(state="disabled")
        self.cancel.config(state="disabled")
        self.status.config(text="正在取消并清理临时文件…")

    def checkpoint(self, phase=None, done=0, total=0):
        self.running.wait()
        if self.cancelled.is_set():
            raise CancelledError()
        if phase:
            self.current = phase, done, total

    def run(self, write):
        if not self.item:
            self.browse()
        if not self.item:
            return
        target = None
        if write:
            if self.restore:
                parent = filedialog.askdirectory(title="选择还原位置，将在此新建子目录", mustexist=True)
                if not parent:
                    return
                target = Path(parent) / (Path(self.item).stem + "_还原")
                n = 2
                while target.exists():
                    target = Path(parent) / (Path(self.item).stem + f"_还原_{n}")
                    n += 1
            else:
                target = filedialog.asksaveasfilename(title="保存至原目录和备份之外，请使用新文件名",
                    filetypes=[("ZIP","*.zip")], defaultextension=".zip", initialfile=Path(self.item).name+"_余本.zip")
                if not target:
                    return
        self.clear()
        self.busy = True
        for b in self.controls:
            b.config(state="disabled")
        self.status.config(text="正在逐个读取并核对内容…")
        self.cancelled = Event()
        self.running = Event()
        self.running.set()
        self.current = ("准备", 0, 0)
        self.pause.config(state="normal", text="暂停")
        self.cancel.config(state="normal")
        self.progress.config(mode="indeterminate")
        self.progress.start(14)
        args = (self.item, tuple(self.sources))
        loss = int(self.loss.get())
        def work():
            try:
                result = (recover(*args, target, progress=self.checkpoint) if self.restore
                          else plan(*args, loss, target, progress=self.checkpoint))
                self.results.put((result, target))
            except Exception as error:
                self.results.put((error,None))
        Thread(target=work, daemon=True).start()
        self.root.after(60, self.poll)

    def poll(self):
        try:
            result, target = self.results.get_nowait()
        except Empty:
            if self.running.is_set() and not self.cancelled.is_set():
                phase, done, total = self.current
                text = f"{phase}  {done}"
                if total:
                    text += f" / {total}"
                    self.progress.stop()
                    self.progress.config(mode="determinate", maximum=total, value=done)
                elif str(self.progress["mode"]) != "indeterminate":
                    self.progress.config(mode="indeterminate", maximum=100)
                    self.progress.start(14)
                self.status.config(text=text)
            self.root.after(60, self.poll)
            return
        self.busy = False
        self.progress.stop()
        for b in self.controls:
            b.config(state="normal")
        if self.restore:
            self.policy.config(state="disabled")
        self.clear()
        self.pause.config(text="暂停")
        if isinstance(result, CancelledError):
            self.status.config(text="已取消")
            return
        if isinstance(result, Exception):
            self.status.config(text="未完成，请查看提示")
            messagebox.showerror("未完成",str(result))
            return
        self.display(result)
        if target:
            if self.restore:
                text = f"已还原并重新校验 {len(result.rows)} 个文件。\n{target}"
            else:
                required = sum(not r.packed for r in result.rows)
                text = f"已保存并回读验证。\n{target}\n\n有 {required} 个文件仍需外部备份。请保留所需的备份来源。"
            messagebox.showinfo("完成", text)

    def display(self, report):
        self.report = report
        self.order = sorted(range(len(report.rows)), key=lambda i: (
            bool(report.rows[i].copies), not report.rows[i].packed))
        self.page(0)
        total = len(report.rows)
        if self.restore:
            text = f"可还原 {total-len(report.missing)} / {total} 个文件"
        else:
            text = f"满足要求 {sum(not r.packed for r in report.rows)} / {total}    ·    需补存 {size(report.payload_bytes)}"
        self.status.config(text=text)
        self.note.set("选中一行查看路径和匹配的来源。补存量按相同内容去重，未计压缩和清单。")

    def page(self, offset):
        self.offset = offset
        end = min(offset+250, len(self.order))
        self.previous.config(state="normal" if offset else "disabled")
        self.following.config(state="normal" if end < len(self.order) else "disabled")
        self.counter.config(text=f"{offset+1}–{end} / {len(self.order)}" if end else "")
        self.tree.delete(*self.tree.get_children())
        self.tree.yview_moveto(0)
        for i in self.order[offset:end]:
            row = self.report.rows[i]
            if self.restore:
                state = "补包内已验证" if row.packed else ("备份可提供" if row.copies else "缺少内容")
                need = not (row.packed or row.copies)
            else:
                need = row.packed
                state = ("已覆盖" if not need else "来源不足，需补存" if row.copies else
                         "同名内容不同，需补存" if row.same_name else "未找到，需补存")
            self.tree.insert("", "end", iid=str(i), values=(row.path,size(row.size),len(row.copies),state),
                             tags=("need" if need else "ok",))

    def detail(self, event):
        items = self.tree.selection()
        if items and self.report:
            row = self.report.rows[int(items[0])]
            self.note.set(row.path+"    |    "+("包内数据已验证" if self.restore and row.packed else
                "  ·  ".join(row.copies) or "无匹配的外部来源"))


def smoke(root, app):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        original = folder / "原件"
        original.mkdir()
        (original/"任务.txt").write_text("留存", encoding="utf8")
        pack = folder/"测试.zip"
        out = folder/"恢复"
        app.display(plan(original,output=pack))
        assert len(app.tree.get_children()) == 1
        app.switch(True)
        app.display(recover(pack,destination=out))
        assert (out/"任务.txt").read_text(encoding="utf8") == "留存"
        root.update_idletasks()
    root.destroy()


if __name__ == "__main__":
    check = sys.argv[1:] == ["--self-test"]
    try:
        window = tk.Tk()
        window.withdraw()
        ui = App(window)
        if check:
            smoke(window, ui)
        else:
            window.deiconify()
            window.mainloop()
    except Exception:
        if check:
            sys.exit(1)
        raise
