# 低用量选样与专业软件协作

## 初检

在项目中用已有 Python 环境运行。缺依赖参见 [执行手册](run.md)。工作目录和输出目录分开。Windows 可用只读探测，用户更新软件后重新探测。其他系统直接核对程序和插件。不要因为装了软件就启动所有程序。

命令以用户级安装为例。如果 Skill 装在项目目录或其他位置，请把 `$s` 设为实际载入的 `SKILL.md` 同级的 `scripts` 目录。

```powershell
$base = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$s = Join-Path $base 'skills\raw-timelapse\scripts'
if (-not (Test-Path -LiteralPath "$s\review.py")) {
    $s = Join-Path $HOME '.agents\skills\raw-timelapse\scripts'
}
$py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& "$s\probe.ps1" -OutputFile .\software01.json
& $py -B "$s\review.py" .\源文件 --out camera01
& $py -B "$s\review.py" .\cache01\linear --config .\look.json --out linear01
& $py -B "$s\review.py" .\sdr01\sdr.mp4 --config .\look.json --out check01
```

按阶段选一条命令。相机文件夹使用同名 JPG 初筛，缺配对时走 RAW 显影。线性 NPY 使用确认过的线性 sRGB uint16 数据。成片支持零起点恒帧率、有限范围 8 位 709 或 10 位 PQ 2020 的 4:2:0 MP4/MOV。视频已完成裁切，区域坐标直接按最终画面读取。带有 `crop` 的计划用于未裁切素材。不要把同一裁切用在已经裁过的 NPY 上。

- `--keys` 默认 6。首尾、暖光峰值和亮度色彩差异大的帧组成样片。`focus` 为要追踪的区域名。编辑暂停或传感器时间断点需分段。样片用于决定调色方向，正式调色仍检查自然光转折和高光细节。
- `areas` 是裁切后归一化区域。未给区域时查整幅及九宫格。对天空、受光面、背阴、前景和用户提及处单独设区。`light` 是相邻对数亮度变化扣除附近中位趋势后的偏差，`color` 是红蓝比变化。`alert_ev` 默认 [0.055,0.07]，还需超出局部序列的稳健噪声阈值。`rail` 表示代理图通道触顶比例，`clip_fraction` 默认 0.002。这些是复看提示，不能据此自动压暗云层或抹除真实光变。
- `tail_fraction` 默认 0.25。即使没有警报也看尾段最大变化前后几帧。`review.json` 保留全部候选，摘要最多列五个事件和尾段峰值。`tracks.csv` 留在本地，用脚本筛选或比较同一种输入的改前改后，不默认全文读取。对重复任务，素材和配置未变时复用结果。
- JPG 有机内曲线，PQ 只读基础层并做 SDR 示意。降采样会漏掉细小高光。检查剪切要回到原 RAW 或全分辨率母版。不得把三种信号的变化量直接横向比较。

## 选择专业软件

LRT 7 的原生流程先按亮度变化用关键帧向导标记，再结合本地样片补足色彩转折。只在手动拍摄过程中变过快门或 ISO 且向导适用时用 Holy Grail。Classic 中用四星关键帧筛选和 LRT Sync Keyframes，保留 LRT 生成的蒙版及其结构。需要额外复杂分区时在独立后续调色阶段完成。不要把插件选样当作星标同步。

**LRTimelapse + Lightroom Classic** 适合需要镜头配置、RAW 精修、曝光换挡或视觉去闪的序列。核对导出插件主版本、同步脚本与筛选器。文件在场不代表已启用。先在连续小段副本上验证关键帧读写，保留 XMP 和 ACR。用 LRT 确定关键帧并保存，Classic 读元数据、精修、用 LRT 同步脚本、保存回文件，LRT 重载并处理过渡、可视预览和去闪。参考区避开云影、扫光与移动物体。回到 Classic 前确认未丢失局部编辑。选择正确曝光过渡工具后，不在另一软件重复全局校正。

```powershell
& $py -B "$s\handoff.py" .\camera01 --out photos01
& $py -B "$s\handoff.py" .\check01 --out markers01
```

- 相机文件夹生成 `candidates.csv`、旁车哈希和 `ReviewFrames.lrplugin`。候选供构图和关键光线参考，不能代替 LRT 的原生关键帧标记。按需通过 Classic 插件管理器载入，在完整源文件夹使用 Library 菜单中 Select review frames。只改变选择集，不写星级、调色、元数据。路径已变或没导入则不选。每次切换项目需重新生成并重新载入对应插件。
- 成片生成 `markers.csv` 和 `ReviewMarkers.lua`。先核对成片与 Resolve 时间线副本的内容、帧数、帧率。在 Resolve 的 Lua 环境执行脚本默认仅打印位置。确需添加标记时在生成副本里填 `expectedTimeline` 并改 `apply = true`。用时间线相对偏移，避开既有标记。不能用 RAW 帧号直接标记变速后的时间线。多镜头或软件版本不匹配时用 CSV 人工核对。
- Resolve 可负责二级调色、声音和分版交付。交接前确认色域、传递函数、位深、范围和帧率。带 ICC 的 TIFF、显示参考图或 PQ 不可冒充线性缓存。若没有可用专业接口，继续使用已验证的脚本。报告区分环境探测、脚本模拟和宿主实际运行。
