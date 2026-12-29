# 余本 Yuben

**检查已有备份能恢复哪些文件，只为缺少的内容再存一份。** 余本可以组合多个文件夹和 ZIP，按内容识别改名文件，找出同名旧版本，并在新目录中还原和复核结果。桌面应用和 Python 模块都在本机运行。

[下载 Windows 版本](https://github.com/zhangty51-ux/Yuben/releases/latest) · [虚拟机测试记录](docs/verification.md) · [Python 示例](demo.py)

## 选哪个版本

| 文件名 | 用途 |
| --- | --- |
| `Yuben-1.0.0-windows-x64.exe` | 常规版。已在 Windows 11 宿主机通过自检 |
| `Yuben-1.0.0-win7-x64.exe` | 兼容版。在 Windows 7 SP1 x64 虚拟机上完成三次还原，比对通过。仅建议离线处理可信数据 |
| `SHA256SUMS.txt` | 两个程序的 SHA-256 校验值，可用 PowerShell 的 `Get-FileHash` 核对 |

下载对应的程序即可运行，无需安装 Python。请保留原件，先用一个小目录试还原。

## 一分钟演练

已有 Python 的用户可以在项目根目录执行 `python demo.py`。脚本在临时目录里创建 6 个样本文件和一个旧 ZIP，结束时自动清理。

| 手里还剩什么 | 能还原多少 |
| --- | --- |
| 普通补包 | 4/6，缺少 `keep.txt` 和 `photo.bin` |
| 普通补包和旧 ZIP | 6/6，只需额外保存 40 字节的去重内容 |
| 要求再丢一份来源时生成的独立包 | 6/6，此例中不再依赖旧 ZIP |

40 字节是需要补存的文件内容。补包还包含路径、摘要和 ZIP 结构，实际文件会更大。

## Windows 用法

1. 双击下载的程序。在「检查与补存」里选择要保护的原目录。
2. 添加已有的备份目录或 ZIP。每次添加代表一个来源。选择目录会递归查看普通文件，里面的 ZIP 作为普通文件处理。想核对 ZIP 内的条目，请单独选中 ZIP，避免与其上级文件夹同时选择。
3. 点「开始检查」。绿色表示已经有足够来源，橙色表示需要补存。选中行可查看哪些来源能提供相同内容。此步骤只读取文件。
4. 需要额外防范一份备份丢失时，勾选「再丢任意一个备份来源也能恢复」并重新检查。没有添加来源时，程序会把全部内容存入一个可独立还原的包。
5. 点「生成补包」，选一个在原目录和备份目录之外的新文件名。生成时会重新扫描、回读包内数据、核对依赖的备份。完成后请保留程序提示需要的备份。
6. 切换到「验证与还原」，选择补包和现存备份。可以排除一个来源后检查。点「还原到新目录」，选择一个父目录。程序会新建带「_还原」后缀的子目录，同名时自动加数字。只有读回核验通过才会交付这个目录。

**保留补包和依赖的外部来源。** 补包是带内容索引的 ZIP，直接解压不能得到原目录结构。请通过余本恢复。手动解压、导入或运行来历不明的文件有风险。余本不会运行包内文件。

## 为什么会少存

对每份内容，计算能读出相同字节的来源数量 c。每个来源最多计一次。一个来源内有十个相同文件也只计一次。用文件大小筛选候选，再用 SHA-256 核对内容，改名和移动均不影响匹配。

假设补包本身保留，原目录丢失，允许再失去任意 k 个来源。

- c > k 时，最坏情况下至少剩一份可用副本，包里只记录如何重建路径。
- c ≤ k 时，所有可用来源可能一起丢失，包里保存这份内容。相同内容只保存一次。
- 这给出按完整文件内容选择时必须补存的集合。没有计算二进制差分，显示的补存量为压缩前的去重字节数，生成的 ZIP 还包含目录和索引。

例如 A、B 各有相同的教学视频，仅 A 有新版讲义。k=0 时两者都无需补存。k=1 时必须带上新版讲义。补包配合 A 或 B 中任意一个都能还原。

## 在项目中接入

复制 yuben.py 即可使用核心，无第三方运行时依赖。示例路径需要替换成自己的目录。输出文件及还原目录须使用未占用的路径，父目录须已存在。

~~~python
from yuben import plan, recover

stores = ["D:/旧版本.zip", "E:/素材存档"]
r = plan("D:/当前项目", stores, tolerate=1)
print("补存字节数", r.payload_bytes)
for row in r.rows:
    if row.packed:
        print(row.path, row.size, row.copies)

plan("D:/当前项目", stores, tolerate=1, output="F:/项目补包.zip")
# 演练少掉第一个来源。恢复过程不需要原目录。
check = recover("F:/项目补包.zip", stores[1:])
if not check.missing:
    recover("F:/项目补包.zip", stores[1:], destination="E:/演练结果")
else:
    print("仍缺少", check.missing)
~~~

plan 返回的 packed 表示按当前策略应写入补包。recover 中的 packed 表示已从补包读回并验证。recover 未指定目标时只检查，不写文件。Report.rows 保存逐文件结果，folders 保存子目录，missing 列出补包和已选来源都无法提供的路径。

### 接入自有的数据来源

可以把已有系统里的版本库、对象存储或应用内缓存适配为 Source。适配器需要信任，调用方负责保证各来源独立。每次扫描都要能够重新枚举和打开内容。这里只用内存给出一个可运行的来源。

~~~python
from io import BytesIO
from yuben import Source, Entry

def entries(stack):
    data = b"saved revision"
    yield Entry("old-name.txt", len(data), lambda: BytesIO(data))

memory = Source("应用缓存", entries)
# 将 memory 放进 plan 和 recover 的 backups 参数列表。
~~~

entries 收到一个 ExitStack。可用 stack.enter_context 打开需要在整个扫描或恢复期间保持可用的容器。Entry.open 应每次返回一个独立的二进制可读上下文管理器。

## 范围与限制

- 保留普通文件的相对路径、字节内容与空目录。不会还原 ACL、时间戳、硬链接关系、备用数据流或运行环境。拒绝扫描目录内的链接和重解析点。请先暂停写入，扫描没有锁定磁盘快照。
- 来源按选中的路径计数。会拒绝重复路径和父子嵌套，无法推断两个路径是否共享物理硬盘、底层存储或同步账户。补包与备份应分开保管。
- 包未加密，清单含原相对路径、大小和摘要。校验能发现内容不一致，无法证明包的作者身份。只使用可信的输入。清单上限为 32 MiB。大型任务会多次读取原件和备份进行核验，恢复需要足够的闲置磁盘空间。
- 不删除原件，不覆盖已有目标。生成或还原结束后仍应保留原件，直到独立确认自己的数据和应用都能正常使用。

## 运行和构建

在 Windows 上使用包含 Tk 的 Python 运行桌面应用。核心和自动化测试只使用标准库。桌面测试使用隐藏窗口。

~~~powershell
python app.py
python demo.py
python -m unittest -v
python app.py --self-test
~~~

打包时需要 PyInstaller。常规版使用 Python 3.9.13 和 PyInstaller 6.22.2 构建。

~~~powershell
python -m pip install pyinstaller==6.22.2
python -m PyInstaller --onefile --windowed --name 余本 --noupx app.py
~~~

Win7 兼容版使用同一份应用源码、Python 3.7.9、PyInstaller 5.13.2 和 Windows SDK 的 x64 UCRT 可再发行组件。该版本只针对上述旧系统测试。

核心逻辑见 [yuben.py](yuben.py)，桌面入口见 [app.py](app.py)。[核心测试](test_yuben.py)覆盖来源丢失、去重、损坏、输入变化和路径边界，[界面测试](test_app.py)覆盖创建、重新打开和还原。
