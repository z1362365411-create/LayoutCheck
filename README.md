# LayoutCheck

LayoutCheck 把 Ruby DRC、版图密度、图层面积占比和 JDV mask 拼接放在一个工作台。Windows 用户可直接运行仓库里的 `LayoutCheck.exe`；运行 DRC 和 JDV 需要安装 KLayout。

## 打开工作台

复制整个 `LayoutCheck` 文件夹到 `%USERPROFILE%\KLayout\salt\`，重新启动 KLayout。点击顶部工具栏上的 **LayoutCheck**，可在同一窗口切换 **DRC 规则检查**、**密度热图**、**面积占比** 和 **JDV Check**。也可双击 `LayoutCheck.exe` 独立启动。

顶部四个入口分别支持 `Ctrl+1` 至 `Ctrl+4`。切换工具会保留各自的设置和结果。独立版会跟随 Windows 的显示缩放，首次打开的窗口会按屏幕可用空间调整大小；较窄窗口下工具入口单独显示一行。

### 打开示例版图

选择一个工具，点击窗口右上角 **打开示例版图**。KLayout 会在独立标签页中打开该工具的 GDS；再次打开可复用已有标签页。独立 EXE 在 KLayout 尚未运行时也会自动启动它。示例 GDS 的工作副本保存在 `%LOCALAPPDATA%\LayoutCheck\Examples\`。

| 工具 | 示例内容 | 怎么看结果 |
| --- | --- | --- |
| DRC 规则检查 | 32 组几何对照，覆盖全部 24 类检查，以及同层与跨层、上下限、等于边界和角度筛选等组合 | 自动载入完整预设。选中规则可查看区域名和预期；勾选后点「运行 DRC」，在 Marker Browser 中定位违规。 |
| 密度热图 | 12 个场景，包括空窗口、满覆盖、重叠并集、正负偏置、非整窗口及纳米线阵列 | 切换「示例场景」自动填入图层、范围、窗口和 bias；点击「计算密度热图」，对照手算值。 |
| 面积占比 | 8 个场景，包括多层目标或基准、重叠去重、两组同时偏置、空基准、占比超过 100% 和 10 nm 阵列 | 选择场景并点击「计算面积占比」，分别检查两个面积和比值。空基准时比值显示为 `n/a`。 |

### DRC 预设

一个预设包含一组规则。左侧复选框决定哪些规则参与本次运行，右侧编辑选中规则。「预设」可新建、保存和打开整组规则，也支持旧版 `.drc_cfg` 和 JSON。保存预设会保留每项的勾选状态。

![DRC 工作台：左侧规则清单，右侧规则条件与报告示例](docs/drc.png)

「规则设置」里的几何示意图标出所测量的边、间距或区域。修改图层、比较符或阈值，底部的英文报告文字会同步更新。例如图层 `1/0` 的线宽条件为 `< 0.15 µm` 时，报告显示 `Width on layer 1/0 < 0.15 µm.`。选中「自定义」可改写文字，取消后即恢复自动生成。运行与导出的 DRC 均使用这些描述。

插件默认使用当前 GDS。独立运行时可选择 GDS，点击「运行 DRC」后，程序会复用已加载 LayoutCheck 的 KLayout 会话，或自动启动 KLayout。自定义安装可将 `KLAYOUT_EXE` 设为 KLayout 的可执行文件路径。

Ruby DRC 完成后，KLayout 会打开原生 **Marker Database Browser**。运行按钮旁的 **保存 .log 和 .lyrdb** 默认关闭，此时仅在浏览器中查看结果。需要留档时，在运行前勾选该项，程序会把日志（`.log`）和标记数据库（`.lyrdb`）写入本次运行的 GDS 所在目录。

**发布预设到 Tools**　选择「导出 → 发布到 KLayout Tools 菜单」，输入套件名和菜单项名。默认导出到 SALT，并在已加载 LayoutCheck 的 KLayout 中刷新菜单。用相同套件名和不同菜单项名，可以得到 **Tools → 套件名 → 预设一、预设二……**。每个菜单项执行发布时勾选的规则。复制导出的套件文件夹到另一台机器的 SALT 后，重启 KLayout 即可使用。

「导出 → 导出 Ruby DRC 脚本」可生成 `.drc` 或 `.lydrc`。批处理示例为 `klayout_app.exe -b -r rules.drc -rd input=chip.gds`。执行导出的脚本或已发布的 Tools 菜单项时，均会在输入 GDS 所在目录生成 `.log` 和 `.lyrdb`。

### 密度热图和面积占比

在对应工具页选择当前版图或打开 GDS，设置图层、范围、偏置后计算。热图支持点选图块、框选、缩放及 PNG/PDF 导出。整体覆盖率按各图块的实际面积加权，框选穿过图块时，读数是基于各图块覆盖率的估算。面积页可查看目标面积、基准面积及两者的比值，并导出 PDF。

左侧设置计算条件，右侧查看关键数值和分布图。示例场景上方显示默认条件下的预期结果；也可以修改参数后重新计算，观察图表和数值的变化。

![密度热图及逐窗口密度](docs/density.png)

![目标图层和基准图层面积覆盖率](docs/area.png)

几何坐标与偏置以版图的 DBU 为基准。用 1 nm DBU 的测试 GDS 验证了 1 nm 宽矩形、半平方纳米三角形、斜线跨图块及非整格窗口。可在有 `klayout.db` 与 NumPy 的 Python 环境运行 `python -m unittest discover -s tests -v` 复测。

### JDV Check

选择顶部 **JDV Check**（`Ctrl+4`），粘贴 `.JB` 文件或所在文件夹的路径，按 Enter；也可以把文件或文件夹拖入页面。程序自动寻找 Jobdeck 及其引用的 MEBES 图形文件并开始拼接。如果目录里有多个 `.JB`，先选择需要检查的那一个。

拼接在独立的 KLayout 后台进程中执行，页面显示进度并支持取消。完成后自动在 KLayout 新标签页打开完整 mask；独立 EXE 会复用已有的 LayoutCheck 会话，或启动 KLayout。转换和 JDV 结果视图采用只读模式保留重复图形的紧凑存储；直接复用最大的图形库，其他图形逐单元导入，降低内存峰值。其他版图的编辑状态不受影响。文件名中的 `5X` 不会触发额外缩放。

拼接结果默认导出到所选 `.JB` 文件所在的文件夹，命名为 `<JB 文件名>_check.oas`。新版结果写完并检查后自动覆盖同名文件。拼接完成后可在 KLayout 查看，或通过「输出文件夹」定位保存的文件。请使用有写权限的文件夹。

交互转换检查图形导入、放置次数、坐标范围和输出文件完整性。工作台在 KLayout 中打开结果时实际读取 OASIS，后台省去重复读回和对大分片的整文件哈希。转换报告和诊断日志保存在 `%LOCALAPPDATA%\LayoutCheck\JDV\`，运行中或失败时可通过「任务文件夹」查看。闲置任务缓存自动清理，当前任务和旧版缓存视图仍受保护。保存在 JB 同目录的成果可长期留存。

| 图层 | 内容 |
| --- | --- |
| `1/0` | 从 MEBES 读取的实际曝光图形 |
| `900/0` | mask 外框辅助线 |
| `901/0` | 各图形文件声明的边界辅助线 |
| `902/0` | Jobdeck 标题注释 |

支持 `SLICE 17`（152.4 mm 正方形）、`ROWS` 的 Y/X 中心坐标和阵列、`AD`/`SF`、全部/指定 mask level、局部 `M` 和全局 `OPTION M` 镜像。拼接按文件声明的边界中心定位，保持原始整数几何和子网格实例；输出网格根据位置与地址单位自动选择。无法精确表达的网格或未知指令会明确报错。多个 mask level 对应独立的 `MASK_L…` 顶层单元，可在 KLayout 的单元列表中切换。

同一个 `CHIP` 可以引用多个 mask level 的图形（含 `$` 续行）；各图形共用后续 `ROWS`，分别保留自己的 `AD`、`SF` 和镜像设置。若一个交付目录只包含部分 mask level 的完整分片，工具只生成资料齐全的 mask，并在页面和转换报告中列明未生成的 level 及缺失文件。公共 `A` 图形必须存在；不会拿另一 level 的文件替代缺失数据，也不会到其他目录自动补文件。

需要含 MEBES reader 的 KLayout。本机 Windows KLayout 0.30.9 已提供该组件；其他发行版若缺失会显示具体提示。这是输入曝光图形的检查视图：曝光机自行生成的时间、编号和专用字体只以注释表示，无法恢复原始 GDS 的器件名称、工艺层或推断最终光罩明暗极性。

格式依据：[KLayout 的 JB/MEBES 说明](https://www.klayout.de/forum/discussion/1870/jb-file)、[CHIP/AD/ROWS 示例](https://www.artwork.com/gdsii/job_array/page6.htm)、[多 mask level 的 CHIP 示例（RIT 讲义第 17 页）](https://diyhpl.us/~nmz787/mems/unorganized/LEC_STEP.pdf#page=17)、[ROWS 中心与坐标顺序](https://patents.google.com/patent/AU2002332649A1/en)、[全局与局部镜像](https://patents.google.com/patent/JP2008145850A/en)。

## 重新构建 Windows EXE

从本目录用 Windows 64 位 Python 3.13 创建虚拟环境，并使用已验证的打包依赖：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-build.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python -m PyInstaller --noconfirm --distpath . LayoutCheck.spec
```

本机验证使用 KLayout 0.30.9。发行包的第三方依赖及许可见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。
