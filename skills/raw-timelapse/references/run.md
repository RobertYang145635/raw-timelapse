# 执行手册

在项目工作目录运行。示例用 PowerShell，按实际素材目录设置 `$raw`，按项目调整命名和尺寸。新目录不能预先存在。优先复用含依赖的 Python 3.12 环境，缺少时用 `uv venv --python 3.12 .venv` 在新工程中建立隔离环境，再用 `uv pip install --python $py -r "$s\requirements.txt"` 安装。清单记录实测版本。编码器由 imageio-ffmpeg 定位，需要 libx264、10 位 libx265 和 zscale。不要覆盖已有环境或在技能内安装环境。

命令以用户级安装为例。如果 Skill 装在项目目录或其他位置，请把 `$s` 设为实际载入的 `SKILL.md` 同级的 `scripts` 目录。

```powershell
$base = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$s = Join-Path $base 'skills\raw-timelapse\scripts'
if (-not (Test-Path -LiteralPath "$s\review.py")) {
    $s = Join-Path $HOME '.agents\skills\raw-timelapse\scripts'
}
$py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$raw = (Resolve-Path '.\源文件').Path
& $py -B "$s\sequence.py" scan $raw --out scan01
& $py -B "$s\sequence.py" develop $raw --out test01 --width 1280 --count 8
```

检查 `inventory.jpg`、`scan.json`、`capture.csv`。按文件名自然顺序，单目录、单 RAW 后缀。用 `--ext RW2` 选择格式。EXIF 优先同名 JPG，时间缺失时结合已有 EXIF 工具另查，勿猜测间隔。`--start`、`--stride`、`--count` 依次表示首个零基索引、步长、选中数量。抽样文件的间隔包含步长，抽样的变化量不能代替逐帧去闪。

## 显影与构图

```powershell
& $py -B "$s\sequence.py" develop $raw --out cache01 --width 3840 --align 0.12 0.63 0.90 0.86 --margin 0.016
```

先按样片选择静止区域。`--align` 四个数是未裁切画面左、上、右、下的归一化坐标。配准仅适合三脚架轻微漂移，检查 `registration.csv` 中内点数和代理图残差；机位固定可省略配准。`--margin` 在四边预留裁幅。默认取第一帧相机白平衡并整段固定，支持 `--wb R G B G2`。显影为线性 sRGB 基色的 uint16 RGB，原始高光溢出或色域截断无法靠后期重建。预估缓存字节为宽 × 高 × 6 × 帧数。

## 配置与预览

复制下方 JSON 成项目内 `look.json`，先根据实际画面修改。最小配置只需 `static`。裁切是可选项，示例适用于 3:2 到 16:9。用原片宽高计算归一化边界，检查最终像素为偶数。其余几何坐标以裁切后画面为准。

```json
{
  "fps": 25,
  "crop": [0, 0.078125, 1, 0.921875],
  "static": [[0.18,0.72,0.39,0.86],[0.64,0.72,0.84,0.87]],
  "areas": {"sky":[0.1,0.05,0.9,0.19],"rock":[0.61,0.68,0.83,0.84]},
  "sigma": 5,
  "limit": 0.3,
  "sdr": {"ev":0},
  "hdr": {"ev":0,"midtone_nits":34,"contrast":1.55}
}
```

```powershell
& $py -B "$s\plan.py" .\cache01\linear .\look.json --out plan01
& $py -B "$s\render.py" .\plan01 --mode sdr --out sdr01
& $py -B "$s\render.py" .\plan01 --mode hdr --out hdr01
```

- `plan.py` 接受单帧 NPY 目录或形状为 N×H×W×3 的单个 NPY。只接受已确认的线性 sRGB uint16 RGB。输入按顺序重编号为 0…N−1。代理图只用于验证，正式输出前用全分辨率线性源重新生成计划。
- `proof.jpg` 和 `proof_*.png` 是源帧的 SDR 样图，用于筛选构图、影调和水印，不含变速插帧。`proof_frames` 自定样帧。`jumps.json` 给最差相邻变化所在的后一帧和 EV，`tracks.csv` 给完整轨迹。`areas` 的数值是全局补偿后的区域对数亮度，`local_EV_` 列是拟施加的附加补偿。用成片独立检查实际效果。
- `sigma` 是固定区平滑宽度，单位为源帧。`limit` 为全局曝光补偿上限。色差微调另有限幅。`smooth_areas` 例如 `{"rock":[100,165,5,0.08]}` 表示在源帧 100 到 165 内对已有区域测量并施加羽化的局部曝光修正，宽度 5 帧，上限 0.08 EV。只适合区域内光线变化一致的静物，不跨越山脊。
- `edit` 例如 `[[0,0],[40,52,6,12],[69,81]]` 对应至少 82 张源片。每项为输出帧、源帧，可再填前一段加速渐入和渐出长度。末段逐帧连续，输出合计 70 帧。不设置即原速。`timeline.csv` 记录映射。`cloud_flow` 默认关闭，分数帧在线性光下混合。开启需配置准确的 `ridge`。
- 分区、水印和音乐字段见 [调色与复核](look.md)。配置中的相对媒体路径相对于原 JSON。计划记录绝对输入路径，源文件、标记或配置有变更须在新目录重做计划。`render.py` 的两个模式互相独立。可按需只导出一个版本。HDR 执行两遍计算，先量测后编码。
- 渲染经复检后产生 `sdr.mp4` 或 `hdr10.mp4` 及 `audit.json`。`unchecked.mp4` 表示未完成验证。视频导出采用恒定帧率，脚本按整数帧率设计。独立审查可调用 `audit.py FILE --expect sdr --frames 240 --fps 25 --size 3840 2160 --audio required`，参数按项目填写。`--areas` 接受仅含区域名和矩形的 JSON。`--match-audio` 要求编码包内容和时间一致，适合检查复用音轨。`max_step_8bit_code_at_seconds` 是每区最大相邻亮度码值变化及秒数，不能跨传递函数比较尼特。
