![RAW Timelapse · 风光延时后期，一幅从蓝调过渡到金色山脊的原创插画](docs/cover.png)

# 把一组 RAW 交给 AI，做成一段延时

**你负责拍摄、看样片、提意见。** `raw-timelapse` 让能读写本地文件、运行脚本的 AI Agent 接手延时后期。从检查漏帧、对齐画面、去闪和分区调色，到剪节奏、配音乐、加签名、导出和复查，都可以在同一个项目里完成。

[下载 Skill（ZIP）](https://github.com/RobertYang145635/raw-timelapse/releases/latest/download/raw-timelapse.zip) · [安装与试用](#安装与试用) · [查看去闪对比](#去闪之后天还会变暗吗) · [处理手册](skills/raw-timelapse/references/run.md)

## 拍完以后，怎么交给 Agent

把同一机位的一组 RAW 放进一个文件夹，在 Agent 里打开项目。装好 Skill 以后，选一种说法就能开始。

**只给原片，让它先做一版**

> $raw-timelapse 处理「原片」里的日落延时。金光刚照到山顶时慢一点，等光的部分剪短。按你判断的风格做一版 4K SDR，原片不要动。

**已有喜欢的色调，给它一张参考图**

> $raw-timelapse 参考「样片.jpg」里雪山的暖金色和山谷的蓝灰色。开场天空亮一点，日落后自然变暗。先给我看六张关键帧，再决定要不要导出 HDR。

**看过成片，只改不满意的地方**

> $raw-timelapse 最后两秒金光退去时闪了一下。对比山脊和天空，给我看那几帧。保留现在的颜色、音乐和时长。

第一轮只需看一张拼图。给了参考图，Agent 会先分析它的冷暖、明暗和主体关系，再按这组原片重画蒙版。改音乐可以复用显影缓存，改构图或防抖则要重查边缘。

## 去闪之后，天还会变暗吗

日落本来就会越来越暗。要找的是夹在渐暗过程里、只有一两帧的亮度跳变。下面这段合成日落在第 23、57、84 帧加入了额外的曝光变化。蓝线是固定区域的原始读数，金线是应用去闪补偿后的读数。

![100 帧合成日落，蓝线上的三处突变减弱，金线仍然随时间向下](docs/deflicker.png)

固定区域相邻两帧之间的最大变化从 **0.223 EV 降到 0.021 EV**，首尾仍相差 **1.226 EV**。图中数据来自 [100 帧合成测试](examples/dusk.py) 的线性源和校正计划。实际镜头要避开移动的云、雪面扫光和行人，选错参考区可能误伤真实光变。

## 从原片到交付

| 你关心的事 | Agent 能怎么处理 |
| --- | --- |
| 几百张照片，从哪张看起 | 检查编号、拍摄间隔和高光。默认按光线转折选 6 帧，另列片尾变化最大的位置。 |
| 山脊在抖，天空一明一暗 | 用静止纹理纠正三脚架轻微漂移，再测固定区域的逐帧曝光与色偏。大幅运镜需要另选方案。 |
| 山顶要暖，阴影别变橙 | 沿山脊划分天空和山体，结合受光范围、亮度与暖色做羽化蒙版。复杂轮廓需要单独调整。 |
| 成片拖沓，配乐没踩准 | 先确定哪些光线变化要保留原速，再调整等待段。可用你提供的音乐和透明签名，设置起点、淡入淡出和位置。 |
| 手机和电脑要不同版本 | 从同一份线性显影分别制作 SDR 和 HDR10，分别控制影调。导出后逐帧解码，核对帧数、时间戳、色彩标记和音轨。 |

**已经在用 LRTimelapse、Lightroom Classic 或 DaVinci Resolve？** 可以沿用熟悉的环节。LRTimelapse 负责原生关键帧和视觉去闪，Classic 可用生成的选片插件，Resolve 可导入复查标记。标记脚本默认只列位置。实际联动取决于本机版本、授权和插件状态，纯脚本路线可独立工作。[查看软件协作方式](skills/raw-timelapse/references/apps.md)

## 安装与试用

### 安装 Skill

以 Codex 为例，使用支持 `gh skill` 的 GitHub CLI 运行以下命令。

```sh
gh skill install RobertYang145635/raw-timelapse raw-timelapse --agent codex --scope user
```

也可以[下载独立安装包](https://github.com/RobertYang145635/raw-timelapse/releases/latest/download/raw-timelapse.zip)，把解压出的 `raw-timelapse` 文件夹放进 Agent 的技能目录。Codex 用户可放到 `~/.agents/skills/`。确认目录结构是 `raw-timelapse/SKILL.md`，重新打开会话，输入 `$raw-timelapse`。

**安装包只包含 Skill 和脚本。** 首次使用时可以把下面这段发给 Agent，检查运行环境再开工。

> $raw-timelapse 先检查当前项目的 Python 和 FFmpeg。缺依赖时在项目内新建隔离环境，按 Skill 里的 scripts/requirements.txt 安装。先检查素材并给我看关键帧，这一步不用导出视频。

<details>
<summary>没有 RAW 素材？用合成日落试跑 4 秒</summary>

安装 Git 和 [uv](https://docs.astral.sh/uv/)，下面的命令会下载仓库、准备 Python 3.12 依赖，并在新建的 `demo-out` 里生成一组 320 × 180 的测试画面。示例完全由程序绘制，无需相机文件或 AI 服务。

```sh
git clone https://github.com/RobertYang145635/raw-timelapse.git
cd raw-timelapse
uv run --no-project --python 3.12 --with-requirements skills/raw-timelapse/scripts/requirements.txt python -B examples/dusk.py --out demo-out --hdr
```

- `review/review.jpg` 和 `review/brief.txt` 是首轮选样和复查提示。
- `plan/proof.jpg` 是调色预览，`plan/tracks.csv` 和 `plan/jumps.json` 提供上图的测量数据。
- `sdr/sdr.mp4` 和 `hdr/hdr10.mp4` 是两条独立渲染的静音测试片，旁边各有一份 `audit.json`。

省略 `--hdr` 只导出 SDR。再次运行时换一个新的 `--out` 路径，脚本会拒绝覆盖旧目录。这个例子从线性缓存开始，RAW 解码、防抖和杜比封装需要单独验证。

</details>

<details>
<summary>本地环境、空间与素材隐私</summary>

- 主要验证环境为 Windows、Python 3.12。见[实测依赖清单](skills/raw-timelapse/scripts/requirements.txt)。相机格式需要本机 rawpy / LibRaw 支持，建议先用连续几张试显影。
- FFmpeg 由 imageio-ffmpeg 定位。SDR 需要 libx264 和 zscale，HDR10 需要支持 10 位的 libx265 和 zscale。系统还需能通过 pymediainfo 调用 MediaInfo。
- 16 位线性 RGB 缓存约占 `宽 × 高 × 6 × 帧数` 字节。330 帧 3840 × 2160 约 16.4 GB，按裁切前的实际缓存尺寸预留空间，成片另计。
- 默认将原片、旁车文件和旧成片留在原处，输出写到新目录。脚本在本地逐帧计算，Agent 首轮通常只读取摘要和拼图。云端模型仍可能接收这些内容，具体取决于所用 Agent 的设置。分享工程前检查绝对路径、拍摄信息和预览文件。

</details>

<details>
<summary>输出规格与 Dolby Vision Profile 8.1 条件</summary>

| 版本 | 处理方式 |
| --- | --- |
| SDR | H.264、8 位、Rec.709，独立曲线。 |
| HDR10 | HEVC Main 10、BT.2020 / PQ，独立中间调和高光过渡，测量 MaxCLL 与 MaxFALL。线性 sRGB 缓存的色域是上限。 |
| Dolby Vision P8.1 | 额外需要 dovi_tool。仅支持此流程生成的单镜头、3840 × 2160、25 fps、静音、非分片 hvc1 HDR10 底片及配套测量表，底片须小于 2 GiB。可另行复用匹配的 AAC 音轨。 |

P8.1 使用基于画面统计估算的单镜头元数据，逐帧写入并复核 RPU。该流程未经 Dolby 官方认证，屏幕亮度和实际播放效果需要在目标设备确认。[封装与验证细节](skills/raw-timelapse/references/dolby.md)

</details>

---

[Skill 入口](skills/raw-timelapse/SKILL.md) · [素材检查与选样](skills/raw-timelapse/references/apps.md) · [显影与输出](skills/raw-timelapse/references/run.md) · [蒙版与调色](skills/raw-timelapse/references/look.md) · [P8.1 封装](skills/raw-timelapse/references/dolby.md)
