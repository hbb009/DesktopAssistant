<img width="960" height="880" alt="剪贴板_20261212_粘贴_19" src="https://github.com/user-attachments/assets/d4ef402c-007c-4f21-ac8f-0511ed1957ff" />

# 桌面助手 v9.21 · 给 AI 人的口袋瑞士军刀 🔧🧠

> 让每一个操作，都能为您省下宝贵的时间

**v9.17 起重新开源**（MIT 许可），v9.21 继续开源：仓库放完整源码，模型权重与个人数据不进仓库；编译好的 exe 通过 GitHub Releases 发布。

---

## v9.21

启动入口更新为 `mainv921.py`，主窗口、阅读器、看图器及安装脚本同步显示 v9.21。

v9.21 之后的调整（版本号不变）：

1. **新增「急速输入法」**（置顶常用，排在第一位）：页内可直接打字，支持拼音 + 五笔 86 混输、自定义词库（可从 txt 导入）、符号 / 字母 / 数字的全角半角切换、「转文本编辑」和打字速度统计。侧栏按钮旁的开关、页面上的「开启 / 关闭」或 **Alt＋·** 可打开「跨应用输入」：在其它程序里，只要前台有输入框和闪烁光标，输入的字母就会转成汉字。实现方式是全局低级键盘钩子，**不再注册 Windows 输入法**，输入法切换列表里不会多出「英语(美国) 急速输入法」。
2. **新增「网站集」**（助手区，开机员下方）：个人网址收藏夹，支持文件夹、备注、搜索、拖拽整理、撤销，可导入 / 导出本程序 JSON 和浏览器书签 HTML，也可导入本机 Chrome 书签；收藏存在 `userdata/marks.json`。页面下方同时显示开机员的「开机常用」网站，在这里修改会写回开机员。
3. **新增「BEN3」**（工具区）：用 `model/BEN3/ben3.pth` 给图片和视频抠背景，页签分「抠图」「抠视频」，推理在子进程 `--ben3-job` 中进行。权重可用 `python tools\download_models.py --only ben3` 下载（约 465MB）。
4. **「视频处理」「音频处理」「语音录入」合并为「视频音频」**：侧栏只剩一个「视频音频」按钮，页内用三个页签切换。
5. **侧栏默认顺序调整**：按 `utils/user_prefs.py` 的 `DEFAULT_SIDE_ORDER`，详见下面「功能模块」。
6. **「功能与说明」轮播图**：旧的 `assets/guides/001–018.webp` 已删除，现在内置 `021.jpg`、`022.jpg`、`023.jpg`；也支持 jpg / png / gif 等格式，用户可在 `userdata/` 根目录放 `guide_` 开头的图片。

## 🆕 v9.20 主要调整

1. **入口改为 `mainv920.py`**：`3启动-程序.bat` 仍先检查 PATH 里有没有 `python`，再试导入 `PyQt5` / `psutil` / `requests`，缺包时打印报错并暂停；确认 `mainv920.py` 存在后用 `start "" pythonw` 无窗口启动。窗口标题为「桌面助手 v9.20」。编译版子进程走 `mainv920.exe`。看图器、阅读器标题同步为 v9.20。
2. **新增「视频处理」**（助手区）：把视频拖进来抽出音轨，保存到公共保存目录下的「其它视频」，需要 ffmpeg。原来独立的「目录映射」改到本页右列：用 `mklink /D` 建软链接，系统盘映射可勾选「以管理员权限执行」。
3. **新增「磁盘分析」**（工具区）：选择磁盘或目录后扫描，查看容量、「目录树」、「大文件」（按大小最多 100 个）和「空间分布」Treemap。
4. **本地对话改为四个页签**（侧栏仍显示 `ollama`）：「对话」「Agent」「配置」「工作目录」。新增的「对话」直接请求本机 Ollama 或兼容 API，不走 Agent 任务流程。打开这一页时默认仍停在 Agent。
5. **图集补上 nhentai，并加强续下**：图集下载支持 e-hentai / ExHentai、hitomi.la、nhentai.net、Pixiv。e-hentai / hitomi / nhentai 中途断开可续下，目录已经齐全时跳过重复抓取。e-hentai 与 hitomi 默认不走系统代理，避免坏代理导致整本失败；Pixiv 仍使用系统代理。已下记录总表 `userdata/downloaded.txt` 增加 `# nhentai` 段（记 zip 名）；Pixiv 仍不写防重记录。
6. **速存图文的 Alt+1 更稳**：仍由 `utils/browser_image_save.py` 在 Chrome 或 Edge 里监听，不需要浏览器扩展。程序先读鼠标下的图片地址。读不到时，若剪贴板能安全备份，就用浏览器菜单里的「复制图片地址」，取完后把剪贴板还原；若剪贴板无法备份（例如受到系统保护，或里面是文件、截图这类无法完整还原的内容），则改走「图片另存为」，并自动填入保存位置。
7. **看图器适应模式**：按当前窗口重新计算显示比例，大图缩小、小图放大并贴合窗口。翻页时保持适应 / 铺满 / 1:1，状态栏在适应模式下标「适应」。

v9.19 已有的启动检查、对话式 Agent、已下记录总表、开机员、去掉 MV41 与 Cookie 导入、文本编辑用系统朗读、阅读器 Qwen3-TTS，以及 v9.18 起的下载、截图、录屏、粘贴、图片处理、语音、提示词、积分与订阅用量、比例计算、时区汇率和电子钟都还在。像素画板、游戏助手、游戏大脑已从主程序拆出，不再包含。下面按当前程序说明。

---

## 🗂️ 功能模块

侧边栏分三区：**置顶常用** → **助手 · 主手脚** → **工具 · 小偏门**，底栏固定「系统总览」+「预」开关 + 主题切换；顶栏另有「电子钟」图标入口（不占侧栏位置）。出厂默认顺序见各区标题下的列表（`utils/user_prefs.py` 的 `DEFAULT_SIDE_ORDER`）；已有 `userdata/user.txt` 的用户保留自己排好的顺序。
> 侧栏按钮可**按住拖拽排序**（可跨分区自由摆放），分区标题可自定义改名，顺序与命名自动保存到 `userdata/user.txt`。

### 置顶常用

默认顺序：急速输入法 → 下载助手 → 速存图文 → 截图工具 → 区域录屏。

- **⌨️ 急速输入法**：页内编辑区可直接打拼音或五笔 86（混输），空格选第一个候选，数字选词，`-` / `=` 或 PageUp / PageDown 翻页，回车上屏原字母，Esc 取消。工具栏有「开启 / 关闭」、符号 / 字母 / 数字全角半角（符号可用 Tab 切换）、「英文 右Shift」、「转文本编辑」，以及字数和打字速度；下方有软键盘、「字根」和词库管理（加新词、修改词条、从 txt 加词）。词库和学习记录存在 `userdata/quick_input.sqlite3`，词典来自 Rime 的五笔 86 与简体拼音词库（`assets/quick_input/`）。
  - **跨应用输入**：用侧栏开关、页面开关或 Alt＋· 开启。前台程序有输入框和闪烁光标时（依次用 Win32 光标、UI Automation、MSAA 检测；Chrome / Edge、QQ、Codex 等 Chromium / Electron 程序以 UI Automation 为准），输入的字母被拦下组成拼音 / 五笔，字母直接显示在闪烁光标前面，旁边弹出候选泡泡（泡泡上只显示候选，不显示字母）。空格或数字选词后，字母被替换成汉字；回车保留已输入的字母，Esc 删除字母并取消。没有输入框时按键原样放行；密码框不处理；按住 Shift 输入大写、Caps Lock 打开、或轻按右 Shift 时输入英文。
  - **限制**：以管理员身份运行的程序、全屏游戏不支持；个别自绘界面可能识别不到输入框。
- **📥 下载助手**：三个分页，分别是视频下载、音频下载、图集下载。剪贴板命中白名单后进入预下载队列自动处理，侧栏「预」角标显示排队条数；下载遇到同名文件会弹窗确认（中止/改名/覆盖，10 秒后默认中止），单条内容 180 秒无进度自动判定失败并跳过。
  - **🎬 视频下载**：不再分四个子页签。粘贴即梦、LibTV、XVideos、Pornhub、MissAV、x.com、抖音、B站、YouTube 链接即可解析下载，也支持跨平台批量下载。前六个站点共用一套解析、画质卡和下载；抖音、B站、YouTube 仍由原来的页面对象在后台处理。YouTube / B站合并成片依赖 ffmpeg；YouTube JS 挑战依赖 Deno。汽水链接会转到「音频下载」。
  - **🎵 音频下载**：目前支持汽水音乐，同样接入预下载队列与角标。
  - **🖼️ 图集下载**：粘贴漫画/图站网址批量抓图，支持 e-hentai/ExHentai、hitomi.la、nhentai.net、Pixiv；接入预下载队列、同名文件确认、断点续下、目录已齐跳过、下载防卡死保护。页底「已下记录」防重复下载（e-hentai 记文件夹名，hitomi / nhentai 记 zip 名，Pixiv 不记）。这些防重记录都在 `userdata/downloaded.txt` 的对应段里，并会扫描保存目录里已有的作品自动补全；弹窗顶部可点文件名直接定位这份总表。
- **📥 速存图文**：开启后台下载后，在 Chrome 或 Edge 的图片上悬停并按 Alt+1 即可保存。不需要浏览器扩展。支持全局快捷键速存文本和速建文件夹。
- **✂️ 截图工具**：自定义热键框选截图，自动存图/转格式/复制剪贴板，内置本地 OCR 识字（PaddleOCR-VL-1.6，支持常驻子进程模式，首次加载后续复用）。
- **⏺ 区域录屏**：Alt+2 定位/调整选区，再按 Alt+2（或点「开始录制」）开录；操作记录带视频缩略图，单击播放；依赖 ffmpeg。

### 助手 · 主手脚

默认顺序：开机员 → 网站集 → 粘贴助手 → 图片处理 → 视频音频 → 积分计算 → 比例计算 → 提示词 → 文本编辑。

- **🚀 开机员**：常用目录、网站、程序，以及本机启动项。单击加选、再点减选、双击打开，拖动调整顺序，目录和程序可以直接拖进来。程序以快捷方式复制到程序目录下的 `Boot/`（首次使用时创建），不改原文件。目录和网站记在 `userdata/user.txt`。本机启动项只读注册表和启动文件夹，停用和启用写 StartupApproved，启动项留在原处。
- **🔖 网站集**：个人网址收藏夹。文件夹树 + 卡片，双击文件夹进入、双击网址用默认浏览器打开，拖到文件夹上可移入；支持添加、改名、备注、剪切 / 复制 / 粘贴、移动、删除与撤销（Ctrl+Z），可按名称、网址、备注搜索。页内「导入」「导出」支持本程序收藏 JSON、浏览器导出的书签 HTML，以及本机 Chrome 书签；导入默认追加。收藏存在 `userdata/marks.json`。页面下方挂着开机员的「开机常用」网站，在这里修改会写回开机员。
- **📝 粘贴助手**：主题 + 内容 + 七色标签存为卡片，流式布局可拖拽排序，点击复制并载入编辑区；Ctrl+Alt+1 / 2 / 3 把选中文本加入 / 减去 / 互换复制内容；预下载记录也可一键转出为本页记录卡。
- **🖌️ 图片处理**：缩小 / 放大（Upscayl · Real-ESRGAN，2–6×）/ 切割 / 抠图（BiRefNet）/ 更多修改，底栏选格式保存；输出预览区可滚动查看历史结果，单击打开输出目录。
- **🎬 视频音频**：一个侧栏按钮，页内三个页签。
  - **🎞 视频处理**：把视频拖到左列抽出音轨，格式可选，结果存到公共保存的「其它视频」；没有 ffmpeg 时会提示。右列是目录映射：新建软链接、查看映射记录，系统盘建议勾选管理员权限。
  - **🎧 音频处理**：AUK（降噪 / 改词 / 配音 / 改情绪 / 转耳语）+ CosVoice3（语音克隆）两个页签，共用声音卡与记录时间线；均在独立子进程中运行。
  - **🎙 语音录入**：录音和导入文件都可选 Qwen2.5-Omni-3B 或 Qwen3-ASR-1.7B，默认优先使用 Qwen3-ASR-1.7B（只有 Omni 已就绪且 ASR 尚未就绪时才改用 Omni）。千问直接在本机转写原声，优先使用 CUDA。结果可从记录卡送至文本编辑页。右栏可选择阅读器朗读用的 Qwen3-TTS 音色（默认男声 Dylan、女声 Serena）。
- **💰 积分计算**：按订阅费用（月/年，USD/CNY 汇率）、每月积分、单次消耗积分，折算单图/单秒视频的真实成本和月成本，历史可保存。
- **📐 比例计算**：比例换算、金额大写、汉字速查、公式计算、计算器。
- **📋 提示词**：文生视频提示词编辑，顶部分页（每页正文与预设分开存），左栏填写 / 右栏预设，字段化管理（基础参数 / 镜头 / 人物 / 体型 / 服装 / 装备 / 环境 / 场景细节 / 动作 / 表演 / 台词 / 色彩 / 画面质量）；预设来自 `docs/提示词分类.txt`。点过的 chip 会把该条提到本分类第 1 条并写回 txt。每栏前 15 条直接显示，其余折进「H3 ▸」。分类卡有「随机」「顺序」「锁定」「冻结」。完整提示词可用本地 Hy-MT2 中英互译预览。
- **📄 文本编辑**：主编辑区 + 一键整理 / 加序号（可设起始号，123 / ABC）/ 加符号前缀，前缀符号历史卡片可拖拽排序；右栏「文件处理」含序列文件检查与查重（把文件夹拖进底部拖放区，或点拖放区选目录）。男声 / 女声按钮朗读选区或光标之后的正文（Windows 中文声音康康 / 慧慧）。

### 工具 · 小偏门

默认顺序：中转站 → 时区汇率 → BEN3 → Ollama → 订阅用量 → 磁盘分析。

- **📡 中转站**：在本机启动中转站后，可用二维码或局域网地址让手机、其它电脑加入。本页有文件箱和信息箱：选择文件发送，输入文字后点「添加」记入信息箱。也可以加入对方的中转站。桌面端仍可用「粘贴」把剪贴板内容写入信息箱。
- **时区汇率**：多城市模拟时钟（可增删/可模拟时间）+ 汇率转换器。
- **🪄 BEN3**：用 BEN3 模型（`model/BEN3/ben3.pth`）抠图、抠视频。上方页签切换「抠图」「抠视频」，左边原图、右边完成图对比；图片可输出透明 PNG / 透明 WebP / 白底 JPG / 绿底 JPG，可同时保存遮罩；视频可选透明 PNG 序列、透明 WebM、白底 MP4，可保留原音。推理在独立子进程 `--ben3-job` 中运行，点「取消」直接结束子进程。
- **💬 本地对话**（侧栏显示 `Ollama`）：「对话」直接和模型聊天；「配置」连接本机 Ollama 或兼容 API；「工作目录」选文件夹并勾选 Skill；「Agent」用聊天下达网站保存、文档处理、文风 Skill、大纲和小说写作。长任务的步骤缓存在 `userdata/agent_tasks/`，中断后从「历史任务」打开，在聊天里说「继续」。
- **📊 订阅用量**：积分月池 / 月付 / 包年的用量色条，正向（剩余）/ 反向（已用）可切换，到点自动重置。
- **磁盘分析**：选择磁盘或目录后扫描，查看容量统计、目录树、体积最大的文件，以及空间分布 Treemap。

### 底栏 · 系统总览

环境信息（设备名 / 处理器 / 内存 / 系统 / Python / 磁盘）与资源监控（GPU 使用率、显存、内存、CPU、GPU 温度、GPU 功耗、硬盘；非 NVIDIA 显卡用 Windows 性能计数器兜底读 GPU 利用率）；「功能与说明」教程轮播（内置 `assets/guides/021–023.jpg`，也可放 jpg / png / webp 等；`userdata/` 根目录下 `guide_` 开头的图片也会显示）；屏幕取色（Ctrl+2）；预下载域名白名单、组件安装、「预处理文件」弹窗；设置区：ACDSeeMini（看图）与文件阅读器的文件关联开关、界面缩放、公共保存、预下载自动处理开关、数据管理（导出 / 导入 / 重置）。

数据导出会排除 API 密钥。已保存的密钥由当前 Windows 用户加密保护，换电脑后需重新填写。导入会先验证备份，恢复覆盖以备份中包含的目录为准。

### 顶栏入口（不占侧栏）

- **⏰ 电子钟**：点击顶栏时钟图标进入。空闲自动跳转目前关闭。七段数码时分 + 月历 + 天气卡（天气界面先行，实况接口待接入）。

---

## 🛠️ 安装与运行

### A. 源码运行

> 仅支持 **Python 3.10 / 3.11 · Windows 10+**（部分能力仅限 Windows）。CosyVoice、PaddlePaddle 等依赖锁定了版本，其它 Python 版本装不上或运行出错；`1安装-组件.bat` 会先检查版本，不符合直接停止。
>
> 前置：**Git**（克隆 CosyVoice 源码要用）、**Deno**（YouTube JS 挑战要用）。两者第 1 步都会自动用 winget 安装（已在 PATH 就跳过，装不上只警告并给出手动命令）；也可以先手动装：`winget install Git.Git`、`winget install DenoLand.Deno`。

三步安装（推荐）：

```bat
1安装-组件.bat
2安装-模型.bat
3启动-程序.bat
```

1. **安装组件**：检查 Python 版本 → `requirements.txt` + ffmpeg / Deno / Git / torch / paddle / paddleocr[doc-parser] / CosyVoice 源码与依赖等（按本机 CUDA 选轮子），不下载大权重。`faster-whisper` 装进独立的 `runtime/whisper`。
2. **安装模型**：交互选择，把开源模型下到 `model\`（PaddleOCR-VL-1.6、faster-whisper tiny/small/large-v3、Fun-CosyVoice3-0.5B、CosyVoice 源码、可选 Hy-MT2-1.8B、BEN3）。国内用户可加 `--mirror modelscope`（需 `pip install modelscope`），例如 `python tools\download_models.py --only paddleocr --mirror modelscope`。`model/` 不进 Git。
3. **启动程序**：检查 `python`、核心包（PyQt5 / psutil / requests）与 `mainv921.py`，缺了会打印原因并暂停；正常时 `pythonw mainv921.py` 无窗口启动。也可直接 `python mainv921.py`。

手动安装等价命令（先确认 `python --version` 是 3.10 或 3.11）：

```bat
winget install Gyan.FFmpeg
winget install DenoLand.Deno
winget install Git.Git
pip install -r requirements.txt
python tools\setup_components.py --only deps --yes
python tools\download_models.py
```

- 模型主环境使用 `paddleocr[doc-parser]`、NumPy 1.x 和 `onnxruntime-gpu==1.26.0`。安装器会用 `constraints-models.txt` 约束 OpenCV 和 NumPy 的兼容版本。
- `faster-whisper` 在 `runtime/whisper` 中单独安装（`requirements-whisper.txt`）。它使用自己的 ONNX Runtime，主环境继续为抠图提供 GPU 版。已有版本可重运行第 1 步创建独立环境。
- **可选千问转写（Windows 源码版）**：在项目根目录、已装 CUDA 版 PyTorch 的 Python 下运行以下命令。两个千问模型共用独立环境；已有完整权重会跳过下载。

  ```powershell
  python -m venv --system-site-packages runtime/qwen-voice
  .\runtime\qwen-voice\Scripts\python.exe -m pip install qwen-asr==0.0.6 av zhconv
  python tools/download_models.py --only qwen3-asr --only qwen25-omni --mirror modelscope
  ```

  模型目录为 `model/Qwen3-ASR-1.7B` 和 `model/Qwen2.5-Omni-3B`。打包分发时，将 `utils/qwen_voice_job.py` 作为同路径的数据文件随包附上，或复制到 `runtime/qwen-voice/` 供独立解释器调用。

- Hy-MT2 翻译使用 `runtime/hy-mt2` 的 Transformers 环境，配置见模型安装脚本。
- PyTorch、PaddlePaddle 请按本机 CUDA 另装，命令见 `requirements-models.txt` 注释。
- `requirements.txt` 只含 ASCII 注释。`requirements-models.txt` 里有少量中文说明。三个安装/启动 bat 会设置 `PYTHONUTF8=1`；若在中文 Windows 上直接 `pip install -r requirements-models.txt`，建议先使用 UTF-8 代码页，或同样设置 `PYTHONUTF8=1`。
- winget 装完 ffmpeg / Deno / Git 后要**新开命令行窗口**，PATH 才生效。

装完组件后请**完全退出再开**；装过 ffmpeg 请**新开命令行窗口**再启动。

排障：

```bat
python tools\setup_components.py --check
python tools\diagnose_dll.py ocr
tools\fix_ocr.bat
```

`--check` 只检查不安装：会列出 ffmpeg、语音、OCR、CosyVoice、Deno、Git，以及下面几个手动组件的状态（手动组件缺了只提示，不算失败）。

低配 / 高配也可以走 `python tools\install_ab.py basic`（只装程序组件）或 `python tools\install_ab.py full`（再加上模型运行库和可自动下载的权重）。AuK、Qwen2.5-Omni-3B、BiRefNet、Upscayl 两种装法都要自己放进 `model/`。

#### 手动安装的可选组件

以下组件 `2安装-模型.bat` / `download_models.py` **不会下载**，需要自己准备文件放到下面的位置（路径相对项目根；编译版相对 exe 所在目录）。缺了只影响对应功能，其它功能照常。

| 组件 | 用在哪 | 程序查找的位置 |
|------|--------|----------------|
| **AuK** 权重 | 音频处理 · AUK 页签 | `model\AuK\auk_base.safetensors`、`model\AuK\config.yaml` |
| **AuK** 运行库 | 同上 | `model\AuK-src\src\`（里面是 `auk` 包，程序调用 `auk.infer.infer_auk`；启动子进程时把这个目录加进 `PYTHONPATH`） |
| **Qwen2.5-Omni-3B** | 同上（AuK 依赖）；语音录入也可选用 | `model\Qwen2.5-Omni-3B\`（完整模型目录，不能为空） |
| **BiRefNet-general** | 图片处理 · 抠图 | `model\BiRefNet-general\*.onnx`（只认大于 10 MB 的 `.onnx`，有多个时用最大的那个） |
| **Upscayl** | 图片处理 · 放大 | `model\upscayl\upscayl-bin.exe` + 模型 `model\upscayl\models\<模型名>.bin` / `.param`（也可直接放在 `model\upscayl\` 下；至少要有默认的 `realesrgan-x4plus`）；没有时回退到已安装的 Upscayl 桌面版 `C:\Program Files\Upscayl\resources\bin\upscayl-bin.exe` 及其 `resources\models` |

> ⚠️ **AuK 与 CosyVoice 的 transformers 冲突**：AuK 需要 `transformers 4.57`，CosyVoice 安装脚本仍固定 `transformers 4.51.3`。AuK 子进程用的是主程序同一个 Python（`sys.executable`，只额外加了 `PYTHONPATH`），没有独立的包目录。曾为 AuK 把全局 transformers 升到 4.57，结果 CosyVoice 生成的声音变成乱声。二选一：
> - **推荐**：另建一个 venv（同样 Python 3.10 / 3.11）专门装 AuK 的依赖，需要用 AuK 时从这个环境启动桌面助手；语音克隆留在主环境里用。
> - **或者接受**：主环境保持 `transformers==4.51.3`，AuK 可能跑不起来。如果要在主环境装 4.57，语音克隆就会出问题，用完 AuK 要换回 4.51.3。

**关于管理员权限**：默认普通用户启动，需要时可显式提权 `python mainv921.py --as-admin`；视频处理页右列的目录映射也可单独勾选管理员执行。

### B. 编译版（GitHub Releases）

编译好的 `mainv921.exe` 通过 GitHub Releases 发布，子进程以 `mainv921.exe --whisper-job / --ocr-job / --ocr-server / --cosyvoice-job / --cosyvoice-serve / --auk-job / --matting-job / --ben3-job / --qwen-voice-job` 方式拉起。发布目录要点：

| 路径 | 说明 |
|------|------|
| `mainv921.exe` | 主程序 |
| `_internal\` | PyInstaller 依赖；程序会在 `_internal\ffmpeg\bin\` 与 `_internal\deno\` 里查找 ffmpeg / Deno |
| `docs\` | **必须随 exe 一起发**：`docs\提示词分类.txt`（程序先找 exe 旁 `docs\`，再回退打包资源目录与旧位置）。Agent 说明 `agent-chat.md`、`agent-v2-integrated.md` 可一并带上 |
| `model\` | 本地大模型权重（体积大，按需拷贝或用 `tools\download_models.py` 下载） |
| `userdata\` / `log\` / `temp\` / `Boot\` 等 | 首次运行自动创建，**不要打包进发布**（`temp\` 发布前整夹删除） |

> 换电脑：整夹复制，不要只拷单个 exe。建议目标机安装 [VC++ Redistributable x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)。

**可选环境（源码与编译版通用）**
- **NVIDIA**：GPU 监控需 `nvidia-smi` 在 PATH（非 NVIDIA 显卡只读利用率）；OCR / 语音 / AuK 在有 GPU 时更快。
- **yt-dlp + yt-dlp-ejs + ffmpeg + Deno/Node.js**：视频下载 B站 / YouTube、「其它视频」HLS 封装、视频处理抽音与区域录屏需要；`yt-dlp-ejs` 处理 JS 签名校验，建议随 `yt-dlp` 一同升级。程序在解析或下载时才导入 yt-dlp。
- **faster-whisper**：声音克隆识别原声逐字稿时使用，建议装在 `runtime/whisper`，权重放 `model/faster-whisper-*`。
- **paddlepaddle + paddleocr[doc-parser]**：截图工具的 OCR 识字，权重放 `model/PaddleOCR-VL-1.6`（约 1.9GB）；异常可用 `tools/fix_ocr.bat` 修复。Agent 的扫描 PDF 也走这套 OCR。
- **阅读器朗读**：默认男声 Dylan、女声 Serena，由本机运行 `Qwen3-TTS-12Hz-1.7B-CustomVoice`（也可在「语音录入」页右栏改选其它音色）。下载完整模型（含 `speech_tokenizer/`）至 `model/Qwen3-TTS-12Hz-1.7B-CustomVoice/`。在有 CUDA 版 PyTorch 的 Python 环境中运行以下命令，阅读器会在首次朗读时启动独立进程并复用模型，音频直接在内存中播放。

  ```powershell
  python -m venv --system-site-packages runtime/reader-tts
  .\runtime\reader-tts\Scripts\python.exe -m pip install qwen-tts==0.1.1
  modelscope download --model Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice --local_dir model/Qwen3-TTS-12Hz-1.7B-CustomVoice
  ```

- **CosyVoice3（可选，体积大）**：音频处理 · CosVoice3 页签使用，权重 `model/Fun-CosyVoice3-0.5B`（约 9GB），源码 `model/CosyVoice`（`python tools/download_models.py --only cosyvoice --only cosyvoice-code`）；PyTorch 按本机 CUDA 安装。
- **AuK（可选，需手动放置）**：音频处理 · AUK 页签需要 `model/AuK`（`auk_base.safetensors` + `config.yaml`）、`model/Qwen2.5-Omni-3B`、`model/AuK-src/src`；`download_models.py` 暂不包含这几项，transformers 版本与 CosyVoice 冲突，见上文「手动安装的可选组件」。
- **Upscayl / BiRefNet（可选，需手动放置）**：图片处理「放大」需要 `model/upscayl/upscayl-bin.exe` 及 `model/upscayl/models` 下的模型（或本机已装 Upscayl）；「抠图」需要 `model/BiRefNet-general` 下大于 10 MB 的 `.onnx`。详见上文「手动安装的可选组件」。
- **Ollama**：本地对话的配置、工作目录、对话和 Agent 使用本机 Ollama（默认 `http://127.0.0.1:11434`）。配置页也可以改走 OpenAI 兼容 API；走 API 时不能把文章写入工作目录。

### 🖼️ 后台下载图片

不需要安装浏览器扩展。在「速存图文」打开「后台下载」，或打开侧栏「速存图文」旁的开关。前台窗口是 Chrome 或 Edge 时，把鼠标停在图片上，按 Alt+1。Shift、Ctrl 或 Win 按着时不拦截这组键。

程序先读鼠标下的图片地址。读不到时，若剪贴板能安全备份，会打开图片菜单并点「复制图片地址」，然后把原来的剪贴板放回去；若剪贴板无法备份，则改用「图片另存为」，并自动填入保存目录。只保存 http / https 图片，或由另存为对话框写入的文件。

页面状态会显示「等待 Alt+1」「已识别图片」或「下载中」。操作记录保留最近 20 次，可用「打开日志」查看 `log/background_image_download.log`。

### 🔑 配置

- **API Key**：仓库不含任何密钥。本地对话的兼容 API 密钥在该页「配置」里填写，由当前 Windows 用户加密后写入 `userdata/user.txt`。数据导出时不会带上密钥；换电脑或换 Windows 用户后需重新填写。
- **数据目录**：`userdata/`（偏好、已下记录、预下载队列、Agent 聊天与任务）、`log/`（日志）、`model/`、`VoiceEdit/`、`Boot/`（开机员的快捷方式副本）、`skills/`（可勾选的 Skill）按需使用；`userdata/marks.json` 是网站集收藏，`userdata/quick_input.sqlite3` 是急速输入法词库和学习记录，`temp/` 为临时文件。都属于个人数据，不要上传到仓库。若本地还留有旧的 `gameassist/`、`gamebrain/`，也不要上传。备份时带上 `userdata/`；用过开机员再带上 `Boot/`。
- **保存位置**：各功能的输出统一放在「公共保存」根目录下（默认系统「下载」文件夹），可在系统总览设置区修改。Agent 成果写在所选工作目录的 `Agent成果/` 下。

---

## 📁 代码结构

```
桌面助手/
├─ mainv921.py                  # 入口（默认普通用户；--as-admin 显式提权；启动前设 QT_SCALE_FACTOR）
│                                 #   --whisper-job / --ocr-job / --ocr-server
│                                 #   --cosyvoice-job / --cosyvoice-serve / --auk-job / --matting-job
│                                 #   --ben3-job / --qwen-voice-job
│                                 #   语音转写 / 截图 OCR（单次、常驻）/ 语音克隆 / AuK / 抠图 / BEN3 / 千问转写
│                                 #   硬崩溃兜底：faulthandler → log/crash_*.log
├─ ui_main.py                   # 主窗口 + 侧栏三分区 + 拖拽排序 + 分区改名 + 底栏 + 顶栏（电子钟）
│                                 #   + 复制归属槽 + F7 静默复制
├─ Agent/                       # 对话式 Agent（界面 + 任务引擎）
│  ├─ agent_chat_panel.py / agent_chat_bubbles.py / agent_task_panel.py
│  └─ agent_core/               # 网站 / 文档 / 文风 Skill / 大纲 / 小说
│     ├─ engine.py / workflow_runtime.py / conversation.py
│     ├─ adapters/              # 文档、网页、OCR
│     └─ workflows/             # 计划与文档步骤
├─ requirements.txt / requirements-models.txt / requirements-whisper.txt / constraints-models.txt
├─ 1安装-组件.bat / 2安装-模型.bat / 3启动-程序.bat
├─ pages/
│  ├─ page_overview.py          # 系统总览（环境信息 + 资源监控 + 设置区 + 白名单/组件安装）
│  ├─ settings_section.py       # 设置区（缩放 / 公共保存 / 预下载 / 数据管理 / 功能与说明）
│  ├─ page_about.py             # 组件安装 + 预下载域名白名单（嵌入系统总览）
│  ├─ pre_download_panel.py     # 「预处理文件」弹窗（文件名定位 / 重新处理 / 转出）
│  ├─ page_fast_save.py         # 速存图文（图片由本机监听，不依赖扩展）
│  ├─ page_dup_clean.py         # 同名清理（被文本编辑右栏的查重复用）
│  ├─ seq_dup_panel.py          # 序列文件检查 + 查重（文本编辑页右栏）
│  ├─ page_download.py          # 下载助手（视频 / 音频 / 图集三个分页）
│  ├─ page_video.py             # 视频下载容器（界面为其它视频；抖音/B站/YouTube 在后台处理）
│  ├─ page_douyin.py / page_bilibili.py / page_youtube.py   # 三平台解析与下载
│  ├─ page_other_video.py       # 视频下载可见界面（即梦 / LibTV / XVideos / Pornhub / MissAV / x.com）
│  ├─ page_jimeng.py / page_liblib.py                       # 即梦 / LibTV 解析
│  ├─ page_audio.py             # 音频下载（汽水音乐）
│  ├─ page_gallery.py           # 图集下载（e-hentai/ExHentai + hitomi.la + nhentai + Pixiv）
│  ├─ page_screenshot.py        # 截图工具（含 OCR 识字）
│  ├─ page_region_record.py     # 区域录屏
│  ├─ page_boot.py              # 开机员
│  ├─ page_marks.py             # 网站集（网站收藏夹；下方挂开机员的开机常用网站）
│  ├─ page_paste.py             # 粘贴助手
│  ├─ page_image_proc.py        # 图片处理（缩小/放大/切割/抠图/更多修改）
│  ├─ page_video_proc.py        # 视频音频 → 视频处理（抽音；右列目录映射）
│  ├─ dir_link_panel.py         # 目录映射（嵌在视频处理右列）
│  ├─ page_voice_input.py       # 视频音频 → 语音录入（本地转写 + 阅读器音色）
│  ├─ page_text_editor.py       # 文本编辑（含男/女声朗读）
│  ├─ page_quick_input.py       # 急速输入法页面（拼音 + 五笔混输、词库、软键盘）
│  ├─ page_ben3.py              # BEN3（抠图 / 抠视频）
│  ├─ editor_speak.py           # 文本编辑朗读（Windows 康康 / 慧慧）
│  ├─ page_auk.py               # 视频音频 → 音频处理 + AUK 页签
│  ├─ page_cosvoice3.py / page_voice_clone.py               # CosVoice3 页签（语音克隆面板）
│  ├─ shared_log_panel.py       # 音频处理共用记录面板
│  ├─ page_prompt_editor.py     # 提示词编辑器
│  ├─ page_ollama_chat.py       # 本地对话（对话 / Agent / 配置 / 工作目录）
│  ├─ ollama_direct_chat.py     # 本地对话「对话」页签
│  ├─ page_yun.py               # 中转站
│  ├─ yun/                      # 中转站服务与网页端（web/）
│  ├─ page_sub_usage.py         # 订阅用量
│  ├─ page_points_calc.py       # 积分计算
│  ├─ page_ratio_calc.py / page_timezone_fx.py              # 比例计算 / 时区汇率
│  ├─ page_disk_analysis.py     # 磁盘分析（目录树 / 大文件 / 空间分布）
│  ├─ disk_analysis_model.py / disk_analysis_map.py / disk_analysis_map_index.py / disk_treemap_widget.py
│  ├─ record_list_dialog.py     # 记录列表弹窗
│  └─ page_clock.py             # 电子钟（顶栏入口；空闲跳转当前关闭）
├─ utils/                       # 通用模块（不依赖页面）
│  ├─ app_paths.py              # 统一路径 + 旧布局迁移 + temp/ 定时清理
│  ├─ user_prefs.py             # 偏好持久化 userdata/user.txt（原子写入）
│  ├─ prefs_secrets.py          # API Key 用当前 Windows 用户加密保存
│  ├─ data_backup.py            # 数据导出 / 导入（备份中不含密钥）
│  ├─ logger.py                 # 日志 log/app.log
│  ├─ download_confirm.py / download_watchdog.py   # 同名确认 / 下载防卡死（180s）
│  ├─ download_reuse.py         # 图集断点续下
│  ├─ ytdlp_runtime.py          # 解析或下载时再导入 yt-dlp
│  ├─ browser_image_save.py / browser_save_dialog.py
│  │                             # 速存图片：Chrome / Edge 里听 Alt+1；必要时走另存为
│  ├─ background_image_download.py / background_download_log.py   # 后台下载与最近 20 次记录
│  ├─ pre_download.py           # 预下载队列，存 userdata/pre_download.txt
│  ├─ downloaded_records.py     # 已下记录总表 userdata/downloaded.txt
│  ├─ gallery_records.py / other_video_records.py / qishui_records.py
│  ├─ records_dialog_ui.py      # 已下记录弹窗共用（可点文件名 + 共 N 条）
│  ├─ xvideos.py / pornhub.py / missav.py / xcom.py
│  ├─ ocr_util.py / ocr_job.py  # 本地 OCR（PaddleOCR-VL-1.6，含常驻服务模式）
│  ├─ voice_input.py / whisper_job.py / whisper_runtime.py / qwen_voice_job.py
│  ├─ cosyvoice_clone.py / cosyvoice_job.py    # 语音克隆
│  ├─ auk_client.py / auk_job.py               # AuK
│  ├─ video_audio_extract.py    # 视频抽音
│  ├─ translate_opus.py / translate_job.py     # Hy-MT2 中英翻译（runtime/hy-mt2 常驻子进程）
│  ├─ ollama_chat.py / ollama_agent.py / ollama_skills.py / ollama_dirs.py
│  ├─ yun_host.py / yun_discover.py / yun_qr.py
│  ├─ jubao_names.py            # 中转站「随机名」用的昵称表
│  ├─ boot_desk.py / boot_capture.py           # 开机员：目录、网站、快捷方式、启动项
│  ├─ marks_store.py            # 网站集书签树 userdata/marks.json
│  ├─ quick_input.py            # 急速输入法：拼音 / 五笔查词与学习
│  ├─ quick_input_system.py     # 急速输入法：Alt＋· 开关、启动 / 停止键盘钩子
│  ├─ quick_input_hook.py       # 急速输入法：全局键盘钩子、输入框检测、候选泡泡、SendInput 上屏
│  ├─ quick_input_hint.py       # 急速输入法开启提示
│  ├─ ben3_job.py / ben3_model.py              # BEN3 子进程与推理代码
│  ├─ color_pick.py             # 屏幕取色
│  ├─ md_reader_cfg.py / photo_viewer_cfg.py   # 文件阅读器 / 看图 的文件关联
│  ├─ matting_job.py            # 抠图（BiRefNet ONNX）
│  ├─ selection_capture.py      # F7 静默复制的前台选区捕获
│  ├─ clock_idle.py             # 电子钟空闲跳转（当前关闭，只保留手动入口）
│  ├─ region_recorder.py        # 区域录屏核心
│  ├─ qthread_util.py           # 统一安全停止 QThread
│  ├─ flow_layout.py            # 流式布局
│  └─ cursor_toast.py           # 全局鼠标旁轻提示气泡
├─ styles/                      # style_all.py、side_nav_icons.py（侧栏矢量图标）、file_drop.py、glass_window.py、tk_caption.py
├─ assets/                      # app.qss / app_light.qss / 图标 / guides/*.jpg（功能与说明）、quick_input/（急速输入法词典与许可证，见 SOURCES.txt；windows/ 下旧 TSF 输入法 DLL 源码已不再使用）
├─ docs/                        # 提示词分类.txt、Agent 说明、jev_api.md、GITHUB分发说明.md
├─ PhotoViewer/                 # 极简看图 viewer.pyw + run.bat
├─ MarkdownViewer/              # 文件阅读器 reader.pyw（Markdown / Word / PDF，可 Qwen3-TTS 朗读）
├─ skills/                      # 本地对话可勾选的 Skill（.md）
├─ tools/                       # 安装 / 模型下载 / OCR 修复 / Agent 验收 / 打包瘦身
├─ tests/                       # 急速输入法等测试
│
│  # —— 运行时生成（不进仓库）——
├─ userdata/                    # user.txt、downloaded.txt、pre_download.txt、marks.json、quick_input.sqlite3、agent_chat/、agent_tasks/
├─ log/                         # app.log / crash_*.log / background_image_download.log
├─ temp/                        # 临时文件（7 天）/ bak_patches（30 天）自动清理；发布前删除
├─ Boot/                        # 开机员复制的程序快捷方式
├─ VoiceEdit/                   # 语音录入的录音与转写文本
└─ model/                       # 本地大模型权重
```

> 本地长任务在「本地对话 → Agent」里完成，由 `Agent/agent_core/` 按步执行并缓存。程序只把当前要求、文件清单和最近任务摘要交给本地模型，再校验后交给工作流。

---

## ❗ 常见问题

- **`ModuleNotFoundError: No module named 'utils'`** → 从项目根目录运行 `python mainv921.py`。
- **资源监控无 GPU 数据** → 安装 `psutil`；显存/温度/功耗需 NVIDIA 且 `nvidia-smi` 在 PATH，其它显卡只显示利用率。
- **语音录入转写无反应** → 请检查所选千问模型的权重和千问转写环境。麦克风录入还需安装 `sounddevice`；具体错误显示在语音录入页的操作记录中。
- **B站 / YouTube 无法解析 / 提示缺 ffmpeg 或 Deno** → 安装 `yt-dlp`（建议同时装 `yt-dlp-ejs`）、ffmpeg、Deno/Node；编译版请确认 `_internal\ffmpeg\bin\` 与 `_internal\deno\` 存在或系统 PATH 里有。
- **区域录屏 / 视频处理提示找不到 ffmpeg** → `winget install Gyan.FFmpeg` 后新开窗口再启动。
- **图集下载访问 ExHentai / hitomi.la / nhentai / Pixiv 失败** → 只下载公开内容。需要登录才能看的图库会失败；hitomi.la 可用 `tools/hitomi_zip_debug.py` 单独核实。e-hentai / hitomi 默认不走系统代理；Pixiv 需要代理时请开启系统代理。
- **图集「已下记录」删了又回来** → 记录会扫描保存目录里已有的作品文件夹/zip 自动补全；要清空需先移走对应作品或改用空目录。
- **找不到以前的 gallery_eh.txt / other_video.txt** → 已并入 `userdata/downloaded.txt`，按 `# e-hentai`、`# hitomi`、`# nhentai`、`# 即梦` 等标题分段。各页只改自己的段。
- **下载一直卡在某一条不动** → 防卡死看门狗 180 秒无新数据会自动判定失败并跳过；若仍长时间无响应，请检查网络或站点是否失效。
- **下载提示「已存在同名文件」** → 弹窗默认 10 秒后自动中止，也可手动选择改名或覆盖。
- **预下载队列不自动继续** → 确认系统总览「预下载」开关（或侧栏底栏「预」）已打开；也可点「预处理文件」手动查看/编辑队列。
- **调整界面缩放后重启没生效** → 检查 `userdata/user.txt` 里 `ui.scale` 是否写入正确。
- **后台下载 / Alt+1 没反应** → 不需要浏览器扩展。先打开「后台下载」，并让 Chrome 或 Edge 留在前台，鼠标停在图片上再按 Alt+1。状态若是「浏览器监听未就绪」，关掉再打开一次后台下载。读不到地址时，图片菜单里要有「复制图片地址」或「图片另存为」。剪贴板里是文件或截图、或受到系统保护时，会改走另存为，而不是改剪贴板。红灯和详情在「速存图文」的操作记录里，「打开日志」对应 `log/background_image_download.log`。
- **截图 OCR 无法识字** → 需安装 `paddlepaddle`（或 `paddlepaddle-gpu`）与 `paddleocr[doc-parser]`，并把 `PaddleOCR-VL-1.6` 权重放到 `model/`；可运行 `tools/fix_ocr.bat`，或在「截图工具」内点「检测」。
- **CosVoice3 没反应 / 提示缺权重** → 需要 `model/Fun-CosyVoice3-0.5B` 与 `model/CosyVoice` 源码；参考原声超过 30 秒会被裁剪。
- **AUK 提示「还缺：…」** → 按提示把 AuK 权重、`model/AuK-src`、`model/Qwen2.5-Omni-3B` 放齐（见「手动安装的可选组件」）；显存不够可打开「省显存」。不要为了 AuK 在主环境升级 transformers，否则语音克隆会出乱声。
- **`1安装-组件.bat` 提示 Python 版本不对** → 只支持 3.10 / 3.11，装好后新开窗口再运行；装了多个版本时让 PATH 里的 `python` 指向 3.10 / 3.11。
- **第 1 步 Deno / Git 装不上** → 不影响其它组件；手动执行 `winget install DenoLand.Deno` / `winget install Git.Git`，新开窗口后运行 `python tools\setup_components.py --check` 确认。
- **图片处理「放大」提示缺少程序** → 把 `upscayl-bin.exe` 与模型放到 `model/upscayl`，或安装 Upscayl 桌面版。
- **按 F7 没反应 / 和其它程序冲突** → 确认静默复制已开启、侧栏复制归属指向目标页；与其它热键冲突时关掉静默复制即可让出 F7。
- **提示词页没有 H3 按钮 / 预设很少** → 确认 `docs/提示词分类.txt` 存在（编译版放 exe 旁 `docs\`）；某栏不超过 15 条时不显示 H3。
- **双击启动 `3启动-程序.bat` 闪一下没开** → 窗口会打印原因：没装 Python / 缺核心包（先跑 `1安装-组件.bat`）/ 找不到 `mainv921.py`。
- **本地对话没有模型** → 先启动 Ollama 并拉取模型，在「配置」里确认服务地址（默认 `http://127.0.0.1:11434`）后刷新模型。对话和 Agent 都使用这里选中的模型。
- **Agent 说了话却没动文件** → 先在 Agent 里选定工作目录，再用一句话写清要保存网页、处理文档或写小说。普通问候和功能询问不会启动文件任务。条件不够时它会在对话里追问一句。
- **小说写完一章停住** → 在聊天里明确回复「确认本章」。只说「继续」会接着未完成的步骤，不会把这一章算作通过。要改就直接说意见，改完的稿仍要再次确认。
- **文件关联提示「系统保护拦截」** → 被拦截的扩展名记在 `userdata/user.txt` 的 `assoc_blocked`，可在 Windows「默认应用」里手动指定。
- **换电脑后缺 DLL / 子进程起不来** → 安装 VC++ x64 运行库；保持 `_internal`、`docs`、`model` 与 exe 同目录整夹复制。
- **急速输入法在某个程序里只能打出英文** → 先确认已开启跨应用输入（侧栏开关亮起，或按 Alt＋·）；确认光标在输入框里闪烁；Shift / Caps Lock 状态会输入英文；以管理员身份运行的程序和全屏游戏不支持。改完代码后要完全退出并重启桌面助手。
- **输入法列表里出现「英语(美国) 急速输入法」** → 新版已改用键盘钩子，不再注册输入法；若仍看到，多半是旧版残留，可在 Windows「语言选项」里删除，或重启相关程序。
- **BEN3 提示缺模型** → 运行 `python tools\download_models.py --only ben3`，或把 `ben3.pth` 放到 `model\BEN3\`。
- **找不到「关于」页** → 自 v9.17 起并入底栏「系统总览」；电子钟不在侧栏，点击顶栏时钟图标进入。开机员、网站集在助手区。目录映射在「视频音频 → 视频处理」右列；中转站、BEN3、Ollama、订阅用量、磁盘分析在工具区。

---

## ✅ 开发规范

- **样式与逻辑分离**：视觉样式写入 `assets/*.qss` 与 `styles/style_all.py`；布局与业务逻辑写在 Python。
- **优雅降级**：`psutil` / `nvidia-smi` / `yt-dlp` / `faster-whisper` / `paddleocr` / CosyVoice / AuK / 大模型 API 不可用时提示但不崩溃。
- **Windows 依赖隔离**：`pywin32`、WinAPI 相关代码均有 `try/except` 保护。
- **子进程隔离**：OCR、语音转写、语音克隆、AuK、抠图、千问转写等易与主进程 Qt 抢占 DLL 的能力，统一放到独立子进程（`--ocr-job` / `--ocr-server` / `--whisper-job` / `--cosyvoice-job` / `--cosyvoice-serve` / `--auk-job` / `--matting-job` / `--ben3-job` / `--qwen-voice-job`）执行，且必须在 import PyQt5 之前退出分支。
- **不动旧功能的依赖**：新功能缺的包装进自己的子进程，不升级主环境里旧功能正在用的公共包。
- **不抢焦点**：F7 静默复制全程不 `activateWindow` / `raise_`，不 `grabKeyboard`，不弹模态框。
- **后台线程与关窗清理**：涉及定时器/`QThread` 的页面需在 `ui_main.py` 的 `closeEvent` 统一停止，见 `utils/qthread_util.py`。
- **持久化原子写入**：用户配置「写 `.tmp` + `os.replace`」，见 `utils/user_prefs.py`。API Key 另用当前 Windows 用户加密，见 `utils/prefs_secrets.py`。
- **数据与模型分层**：用户数据进 `userdata/`，日志进 `log/`，临时文件进 `temp/`（定时清理）；大体积模型权重进 `model/`；开机员快捷方式放 `Boot/`；Agent 成果放在用户选定的工作目录。
- **不提交密钥与个人数据**：API Key 只来自页面输入或环境变量；运行时目录不上传到仓库。

---
