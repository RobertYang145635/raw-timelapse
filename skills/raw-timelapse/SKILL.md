---
name: raw-timelapse
description: 处理相机 RAW 风光延时、日照金山及延时成片。适用于序列显影、去闪、分区调色、退光跳变、变速配乐、独立 SDR/HDR、杜比 P8.1、逐帧质检，或用 LRTimelapse、Lightroom Classic、DaVinci Resolve 协作。
---

# RAW 风光延时

按用户交付范围工作。原素材、旁车、目录和旧成片只读，输出进项目新目录。默认本地逐帧计算，首轮只读 `brief.txt` 和 `review.jpg`，疑点再看 `inspect.jpg` 或原尺寸局部连帧。不要把全量表格、连续截图和代码带入上下文。

1. 有同名 JPEG、线性 NPY 或成片时先用 `scripts/review.py 输入 --out 新目录`。查 [选样与软件协作](references/apps.md) 确认输入、工具和交接。只有 RAW 时先按 [显影与输出](references/run.md) 生成缓存。
2. 画面按光线转折选样，去闪按固定区逐帧测量。重查片尾最大变化，区分真实退光和曝光跳变。按 [风光调色](references/look.md) 重定主体、蒙版、关键帧和节奏。需要预览就先展示，等用户确认再导出。
3. 同一环节只选一套处理工具。从原始显影独立制作 SDR、HDR。仅需要杜比时加载 [P8.1](references/dolby.md)。用 `scripts/audit.py` 复核交付规格，回看原速运动和片尾。说明软件实际调用及验证边界。
