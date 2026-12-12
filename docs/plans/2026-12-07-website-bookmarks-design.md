# 网站收藏夹

| 项 | 值 |
| --- | --- |
| 作者 | （待填写） |
| 日期 | 2026-12-07 |
| 状态 | Draft |
| 程序 | 桌面助手 v9.20，`D:\Desktop Assistant`，`mainv920.py` 窗口标题「桌面助手 v9.20」 |
| 范围 | 只设计，不改现有工程文件 |

## Overview

桌面助手要加一页「网站收藏夹」。它是个人网址库：文件夹、排序、备注，以及从浏览器把已有书签带进来、再交回去。侧栏按钮放在「开机员」正下方。整理和导入导出都在这一页的工具条上完成，不进设置对话框。

收藏树单独放在 `userdata/marks.json`。`userdata/user.txt` 只留上次打开的文件夹、导入方式、展开的文件夹。开机员 `boot.sites` 原样保留，不改写。整库备份已经会把 `userdata/` 打进 zip，并只对 `user.txt` 里的 `api_key` 做脱敏，因此这份 JSON 会自动进备份，也不会被当成密钥。

## Background & Motivation

现在能记网址的地方只有开机员。`pages/page_boot.py` 的 `PageBoot._sites` 是扁平列表，字段只有 `id`、`name`、`url`，经 `export_settings` 写进 `user.txt` 的 `boot.sites`（`utils/user_prefs.py` 默认段约 534–539 行）。`PageBoot._clean_sites` 用 `boot_desk.normalize_url` 清洗后整表去重。没有文件夹，没有备注，也不能导入浏览器已经导出的书签。

开机员还同时管目录、程序和启动项。继续把个人书签库堆进 `boot.sites` 会把「开机要打开的几个站」和「平时收集的几百个站」混在一起，也会把树写进已经很大的 `user.txt`。中转站（`pages/page_yun.py`）是另一件事，不能拿来放书签。

浏览器侧，Chrome / Edge 的书签是配置目录里的 `Bookmarks` JSON，Firefox 和三家浏览器的「导出书签」都是 Netscape `bookmarks.html`。用户要的是：自己的格式来回不丢文件夹、顺序和备注；浏览器那份文件也能直接丢进来，并且能再导出成同一份 HTML。

规模按个人库估：约 2000 条书签、200 个文件夹。这个量级一次线性扫描是毫秒级，但 2000 个 `QFrame` 卡片（开机员现在的做法）会让搜索和重建掉到百毫秒以外。界面必须沿用开机员卡片的样子，实现改成绘制委托。

## Goals & Non-Goals

**Goals**

- 侧栏 key `marks`，按钮文案「网站收藏夹」，出厂顺序紧挨在 `boot` 后面。已有 `user.txt` 的 `ui.side_order` 不重排；缺这个 key 时插到「开机员」当前这一格的正下方。
- 日常整理：文件夹树、新建 / 改名 / 删除、手动添加、从剪贴板粘贴一条网址、拖拽排序和跨文件夹移动、多选移动和删除、按名称 / 网址 / 备注搜索、双击用默认浏览器打开。
- 页内始终可见的「导入」「导出」。本程序 JSON 全量往返；Netscape HTML 导入和导出；Chrome / Edge 的 `Bookmarks` JSON 导入。
- 导入默认追加。只有用户点明「替换全部」并再确认一次，才清空现有库。
- 结果行固定为「加入 N，跳过 N，失败 N」。
- 可选、默认不发生的「从开机员带入」：只复制 `boot.sites`，不删除开机员数据。
- 逻辑测试不依赖可见窗口，用 `python -m unittest` 从 `D:\Desktop Assistant` 跑。

**Non-Goals**

- 不改 `boot.sites` 的结构、清洗和开机员页面行为。不自动同步两边。
- 不把收藏树放进 `user.txt`，不用数据库，不新增 pip 依赖，不拉网页标题，不存图标、cookie、密码。
- 不解析 Firefox `places.sqlite`，不扫描 Chrome / Edge 的 User Data 目录。
- 不做标签、回收站、多级撤销、云同步、浏览器扩展、单独导出某个文件夹。
- 不把本页放进 `_HOTKEY_PAGE_KEYS`（现在是 `fast` / `paste` / `shot` / `region_rec`）。没有稳定页签，不写 `ui.sub_pages`。
- 不改语音克隆、语音录入、下载、CosyVoice、AuK、抠图、OCR，也不改共享包版本。
- 不改 `assets/app.qss` 和 `assets/app_light.qss`。

## Proposed Design

### 导航 key 与现有壳层

主窗口是 `ui_main.MainWindow`。页面第一次点开才导入，注册表在 `ui_main._PAGE_LOADERS`。新页沿这条线加，不在 `mainv920.py` 里直接 import。

| 位置 | 改动 |
| --- | --- |
| `_PAGES_MAIN` | 加入 `"marks"`。`_page_enabled` 只认这个集合。 |
| `_SIDE_SECTION_MAP` | `"marks": "assistant"`。空闲时长和按住不切看的是这张表，不看侧栏上被拖到哪。 |
| `_NAV_BTN_ATTR` | `"marks": "btn_marks"`。 |
| `_PAGE_LOADERS` | `"marks": ("pages.page_marks", "PageMarks", "page_marks")`。 |
| `_SIDE_SECTIONS` | `assistant` 的按钮列表里，`"marks"` 紧跟 `"boot"`。 |
| `utils/user_prefs.py` `DEFAULT_SIDE_ORDER` | 在 `"boot"` 和 `"paste"` 之间插入 `"marks"`。 |
| `_NAV_INSERT_BEFORE` | **不**给 `marks` 加条目。这张表现在只有 `{"ben3": "ollama"}`，语义是插到某按钮**上方**。 |
| `_HOTKEY_PAGE_KEYS` / `_SUB_PAGE_ALLOW` | 不加入。 |
| `utils/clock_idle.py` `_PAGE_ATTR` | `"marks": "page_marks"`。漏了的话 `_current_page_key` 对不上控件，空闲会掉回 3 分钟，按住也不生效。 |
| `styles/side_nav_icons.py` | `_NAV_COLORS["marks"]` 与 `_DRAWERS["marks"]`。 |

按钮在 `MainWindow` 构造函数里、`btn_boot` 下一行创建：

```python
self.btn_marks = _nav("marks", "网站收藏夹") if self._page_enabled("marks") else None
```

`_nav` 已把 `kind=side`、`navKey`、图标尺寸接上 `assets/app.qss` 的 `#SideBar QPushButton[kind="side"]`（13px / 高 26px）。侧栏宽 `_SIDE_W = 166`。五个汉字加 20px 图标大约 130px，放得下，文案不用缩短。顶栏标题走 `_title_for`，返回「网站收藏夹」。

图标：书签丝带（矩形加底部 V 形缺口），品牌色 `#B45309` / `#9A3412`（皮革棕）。不用 Ollama 的深色 `#7C3AED`，也不用语音录入 / Ollama 的 `#8B5CF6`。绘制函数 `_draw_marks` 只加在 `side_nav_icons.py`，不改全局 QSS。丝带笔画是白色。`paint_side_nav_icon` 在没有 drawer 时仍会画一块圆角色底（缺省石板灰），所以 `isNull()` 为假不能证明画了书签。测试要先断言 `"marks"` 在 `_DRAWERS` 和 `_NAV_COLORS` 里，再把 32px 图标画到 `QPixmap`，取丝带竖笔画上的一个像素，要求 R、G、B 都大于 200；角上色底之外的像素保持透明。

接线对齐开机员，不新开一套：

- 脏标记只在 `_wire_page` 里接一次。现有开机员在 `elif key in ("tz_fx", "ben3", "ollama", "sub_usage", "boot")` 这条臂上调用 `set_prefs_dirty_callback(self._schedule_save_user_prefs)`。把 `"marks"` 加进这个元组，不要在 `_ensure_page` 里再接一次。防抖是 500ms（`_schedule_save_user_prefs`）。
- `_apply_page_settings`：页面第一次创建时 `page.apply_settings(prefs.get("marks") or {})`，只恢复小段并在尚未装入时读盘。这不是备份恢复的入口。`_apply_prefs_to_all_pages` 的 `page_keys`（约 7445 行）本来就不含 `boot`，文件型数据走的是后面的显式钩子，例如 `page_paste._reload()`。收藏夹的重装见「数据从哪来」。
- `_collect_user_prefs`：`prefs["marks"] = page.export_settings()`，外面套 `try/except` 和 `log.exception("导出网站收藏夹设置失败")`。页面还没建就跳过，磁盘上的 `marks.json` 保持原样。`export_settings` 只有脏标记为真时才把备注写进已经装入的那份文档，见下一节的 flush 合同。
- `_open_page` 的 `on_enter` 元组加上 `"marks"`（与 `boot` 并列）。`on_enter` 只刷新当前文件夹的列表，不重新读盘。

空闲：`marks` 属于 `assistant`。`SECTION_IDLE_MS["assistant"]` 是 10 分钟，`HOLD_PAGE_SECTIONS` 只有 `assistant`。人在这一页时，预下载、批处理和热键切页都按住，和开机员、粘贴助手一样。用户自己点侧栏仍然可以离开。`IDLE_JUMP_ENABLED` 现在是 `False`，本页不单独打开它。

```mermaid
flowchart TD
  saved["user.txt 的 ui.side_order"] --> fold["去掉未知 key，保留相对顺序"]
  default["DEFAULT_SIDE_ORDER"] --> fill["fill_missing_side_keys"]
  fold --> fill
  before["insert_before：仅 ben3 在 ollama 前"] --> fill
  fill --> draw["_rebuild_nav"]
  map["_SIDE_SECTION_MAP marks=assistant"] --> idle["空闲 10 分钟，助手页按住"]
  attr["clock_idle._PAGE_ATTR page_marks"] --> idle
```

缺 key 的插入必须抽成纯函数，主窗口方法继续做去重、补分区头、丢掉 `overview` / `about`。函数放在 `utils/user_prefs.py`，测试不用创建 `MainWindow`。

```python
def fill_missing_side_keys(valid, default_order, insert_before=None):
    """把 default_order 里还没有的按钮补进 valid。

    insert_before[key] 存在且锚点已在 valid 中时，插到锚点正上方（BEN3）。
    否则插到默认序里、已出现在 valid 中的最近前一项之后。
    因此 marks 紧跟 boot 时，旧菜单会把「网站收藏夹」放在「开机员」正下方，
    即使用户曾经把「粘贴助手」拖走。已在 valid 里的 key 绝不搬动。
    """
    insert_before = insert_before or {}
    out = list(valid)
    seen = {k for k in out if not (isinstance(k, str) and k.startswith("@hdr:"))}
    for i, key in enumerate(default_order):
        if not isinstance(key, str) or key.startswith("@hdr:") or key in seen:
            continue
        anchor = insert_before.get(key)
        if anchor and anchor in out:
            out.insert(out.index(anchor), key)
            seen.add(key)
            continue
        insert_at = len(out)
        for prev in reversed(default_order[:i]):
            if prev in out:
                insert_at = out.index(prev) + 1
                break
        out.insert(insert_at, key)
        seen.add(key)
    return out
```

`_apply_side_order` 第 3 步（现在约 6912–6931 行）改成这一次调用，第二个参数必须是过滤后的默认序，不能是原始元组：

```python
valid = fill_missing_side_keys(valid, self._default_side_order(), _NAV_INSERT_BEFORE)
```

`_default_side_order()` 按 `_page_enabled` 过滤 `DEFAULT_SIDE_ORDER`，并把只写在 `_SIDE_SECTIONS` 里的已启用 key 补上。传入原始 `DEFAULT_SIDE_ORDER` 会把已禁用的 key 插回去，并跳过那第二遍。`boot` 在这份默认序里位于 `marks` 之前：即便旧文件里两个都没有，循环会先补上 `boot`，再把 `marks` 插到 `boot` 后面。用户已经把 `marks` 拖走之后，再启动不会把它拽回开机员下面。

出厂顺序片段：

```text
"@hdr:assistant", "boot", "marks", "paste", "img_proc", ...
```

旧 `user.txt` 没有 `marks` 段时，`load_user_prefs` 的 `_deep_merge(default_prefs(), data)` 会补上默认小设置。侧栏里残留的未知 key 会被 `_apply_side_order` 丢掉（不在 `_NAV_BTN_ATTR` 里）。因此：删掉导航注册、磁盘上留着 `marks.json`，启动不会坏；没有新段的旧 `user.txt` 也能读。

### 页面布局

`PageMarks` 边距与开机员相同：`apply_transparent_surface(self, "PageMarks")`，布局边距 0，因为 `ContentRoot` 已经有 14×10 的内边距。最小窗口 960×776，去掉侧栏后内容区大约 760px。工具条拆成两行。「撤销」放在第二行，避免第一行八个按钮把状态挤没。导入和导出在第二行最左，页面一打开就能看见，不放进菜单，也不要等拖拽整理做完才启用。

```text
行 1  添加  粘贴网址  新建文件夹  改名  删除  移动到  打开选中  ……状态……
行 2  导入  导出  从开机员带入  撤销  ……搜索名称、网址或备注……
+---------------- 文件夹卡 220px ----------------+  +----------- 收藏卡 -----------+
| 根目录                                        |  | 单行：色块  名称  网址           |
| 书签栏                                        |  |                                  |
|   工作                                        |  |                                  |
+-----------------------------------------------+  +----------------------------------+
备注（只读到单选的一条书签；文件夹或多选时禁用）
```

复用的现成控件，不新增全局样式：

| 用途 | 现成件 |
| --- | --- |
| 左右两块外框 | `make_card("MarksFolders")`、`make_card("MarksList")`，标题用 `install_card_title` |
| 两行上的全部按钮，含导入、导出、打开选中、撤销 | `apply_medium_button`（高 29）。不要在这两行使用 `apply_primary_button`：它把 `PRIMARY_BUTTON_H` 设成 22，和中按钮并排会高低不齐。导入导出靠位置显眼，不靠另一套高度 |
| 卡片标题条上不放第二套小按钮 | 添加动作在页顶，不学开机员把「添加」放进每张卡的标题 |
| 状态 | 与开机员相同的单行省略：颜色用 `tk("ok")` / `tk("err")` / `tk("warn")` / `tk("text")` |
| 搜索框 | `QLineEdit` |
| 备注 | `QPlainTextEdit`。只用 `setPlaceholderText` 和 `setPlainText` / `toPlainText`。它不是 `QTextEdit`，没有 `setAcceptRichText`，调用会在构造页面时抛 `AttributeError`。本页禁止 `QTextEdit` 和 `QTextDocument.setHtml` |
| 文件夹树 | `QTreeWidget`，200 个节点足够。`setDragDropMode(QAbstractItemView.NoDragDrop)`，禁止 Qt 自带的 InternalMove。放下之后只走 store |
| 书签列表 | `QListView` + `QStyledItemDelegate`，`uniformItemSizes`，`setSelectionMode(QAbstractItemView.NoSelection)`。选择由页面自己记，不走 Qt 的单击替换 |

`SimpleRecordList` 只是 `pages/page_text_editor.py` 里日志框的 objectName，不是可复用列表，本页不用。

书签行是一行，不是两行。对齐 `PageBoot._site_card` 里的 `HBox`：色块，然后 `_one_line` 把名称和网址放在同一行。行高仍是 `_CARD_H = 46`，圆角 8。不要在 46px 里再叠一行字。

- 底 `tk("panel_2")`，默认边 `tk("border")`，悬停边 `tk("accent")`，选中边 `#f0a542`（`_PICK_BORDER_COLOR`）。
- 左侧单字色块，边长沿用 `_SITE_ICON`。八个颜色与 `_MONOGRAM` 相同，哈希与 `_hue` 相同（按网址）。色值复制到 `page_marks.py`，不 import 开机员的私有函数。
- 名称：`QFont("Microsoft YaHei")`，14px，粗体，`tk("text")`，宽度上限 168，与 `_one_line` 相同，末尾省略。字体族字符串是 `"Microsoft YaHei"`，不是 `"微软雅黑"`。
- 名称右边是网址，`tk("text_mut")`，同一行省略。只有搜索时，才把文件夹路径加在网址前面，写成「工作 / 设计 · https://…」。这是网址那段的前缀，不是第二行。
- 委托在 `paint` 里读 `tk()`。主题切换时 `theme.changed` 触发 `viewport().update()`。不给每一行 `setStyleSheet`。

搜索或打开在 2000 条上要低于 100ms。委托只画可见行，过滤是内存里的线性扫描，不重建控件。导入 2000 条 HTML 的目标是 1 秒内，这不是打开链接的预算。

### 整理动作

默认状态句，对齐开机员 `_HINT` 的说法：

> 双击打开，单击加选，再点减选，拖拽可改顺序或放进左侧文件夹。

`QListView` 的默认选择会在普通单击时清掉其它行，并把 Ctrl 当修饰键。这和开机员相反。列表必须 `setSelectionMode(QAbstractItemView.NoSelection)`，由页面自己记 id。手势对齐 `_BootItem` 的按下 / 松开，而不是 `QListView` 的默认行为，也不使用 Ctrl：

- 按下未选中的行：立刻加选（相当于 `_toggle_off_on_release` 为假时马上 `_on_pick`）。
- 按下已选中的行：先不减选。记下 `_toggle_off_on_release`。若接着拖过 8px，保持选中；若松开时没有拖拽，再减选。这样按住已选中的行拖排序不会把选中弄掉。
- Shift+单击：锚点是上一次非 Shift 单击的那一行。选中从锚点到当前行的闭区间，并替换当前选择。锚点本身不变。还没有锚点时，这一行成为唯一选择，并成为锚点。
- 点在视口空白（`indexAt` 无效）：清空。清空前如果多于 1 项，记入 `_sel_undo`。「打开选中」在「没有当前选择、但有可恢复的多选」时改成「恢复选中」，文案和行为与开机员 `btn_open_sel` 一致。
- 改名只在恰好选中 1 项时可用。删除、移动到、打开选中在有选中时可用。
- 文件夹和书签可以同时选。打开选中只打开其中的书签，文件夹忽略。一次最多直接打开 20 条。超过 20 条时先确认。这不是开机员的对话框：`PageBoot._open_selected` 和 `_open_all` 会把能打开的项全部打开，没有条数上限。新确认框只借用 `_confirm` 的形状：`QMessageBox.Question`，Yes/No，默认 No。正文：「要打开选中的 N 个网站吗？」

打开：`marks_store.normalize_http_url` 通过之后，`QDesktopServices.openUrl(QUrl(url))`。失败时状态写「打不开网站：…」。`PageBoot._open_site` 失败时不写 `log.exception`；这一条日志只加在收藏夹自己的打开路径里：`log.exception("打开收藏网址失败")`。双击和 Enter 与「打开选中」同一条路径。不调用 `boot_desk.normalize_url`。

文件夹树：

- 第一项是虚拟节点「根目录」，不写入 JSON，表示 `parent == ""`。不要用「全部」。这个词会被读成「每一条书签」，而右侧只列直接子节点。Chrome 导入的网址在「书签栏」「其他书签」下面，不在根上，用「全部」会让人以为导入是空的。
- 只显示文件夹。子文件夹不在右侧再画一遍。
- 点一个真实文件夹：右侧只列出它的直接子书签，按 `order` 升序。
- 点「根目录」：同样只列 `parent == ""` 的书签。根上没有书签但有子文件夹时，空态写「根目录下没有直接放的网址。点左侧的文件夹查看，例如「书签栏」。」不要画成全库平铺。
- 导入落到根上、根上没有直接书签、但新建了子文件夹时，展开并选中第一个含书签的子文件夹，让列表不是空的。
- 「新建文件夹」：`QInputDialog`，标题「新建文件夹」，标签「文件夹名称：」，默认「新建文件夹」。重名则「新建文件夹 (2)」，以此类推。建在当前文件夹下；当前是「根目录」就建在根上。
- 改名：标题「改名」，标签「显示名称：」，空名称用 `message_box_warn`：「显示名称不能为空。」与开机员一致。
- 删除文件夹：标题「删除文件夹」，正文「删除文件夹「工作」？」，补充「里面的 N 条收藏和 M 个子文件夹会一起删除。可以马上点「撤销」。」默认 No。
- 删除一条书签：标题「删除收藏」，正文「从收藏夹里删除「B站」？」
- 删除多条：标题「删除选中」，正文「删除选中的 N 项？」文件夹和书签混选时，补充说明会带上被连带删除的数量。
- Delete 键删除，F2 改名，Ctrl+F 聚焦搜索，Ctrl+Z 撤销。

拖拽沿用开机员的 MIME 和插入线，不把 `_LineHost` 从 `page_boot.py` 里抽出来（那会改无关页面）：

- MIME：`application/x-marks-ids`，内容是 UTF-8 的 id，一行一个。
- 起拖阈值 8px，与 `DRAG_THRESHOLD` 相同。
- 拖影不调用 `grab()`。侧栏按钮才用 `grab()`。`_BootItem._start_drag` 和粘贴助手的卡片是 `self.render(pix)`，再用 `CompositionMode_DestinationIn` 铺一层 `QColor(0, 0, 0, 170)`。列表委托没有逐行控件，不能 `render` 那个控件。由委托把被拖的行画进 `QPixmap`（选中的书签行叠起来，最多三行高 46；更多时底下加「等 N 项」），然后同样用 `DestinationIn` 和 alpha 170。热点是按下点在源行里的位置。
- 从书签行起拖：若该行已在选中集合里，载荷是选中的书签 id；否则只有这一条。选中的文件夹不塞进这个载荷。
- 列表内上下拖：在目标行上半插入前面、下半插入后面。视口上画一条横线，高 2px，颜色 `tk("text")`，几何与 `_gap_line` 在 `flow=False` 时相同（横跨该行宽度）。
- 拖到左侧文件夹上：这些书签移动到该文件夹末尾。拖到「根目录」就是移到根。树自己不改父子，放下后调用 store。
- 从文件夹起拖：载荷只有这一个文件夹。拖到另一个文件夹上是改父节点；拖到兄弟之间是改顺序。不能拖进自己或自己的子孙。
- 多个文件夹要一起移动时用「移动到」，不靠拖拽，避免环。
- 「移动到」打开一个只有文件夹树的 `QDialog`，标题「移动到」，确定按钮「移动」。非法目标行禁用。这棵树同样禁止 InternalMove。

搜索：

- 占位「搜索名称、网址或备注」。输入防抖 50ms。
- 对全库书签做子串匹配，大小写不敏感。每条节点在修改时维护 `title + "\n" + url + "\n" + note` 的小写缓存，过滤不再临时拼字符串。
- 有搜索词时，右侧换成命中列表，网址前加上文件夹路径。列表内改顺序禁用；拖到左侧文件夹仍然是移动。清空搜索后回到当前文件夹。
- 空态：
  - 全库没有书签：「还没有收藏。点「添加」填写网址，或点「导入」带入浏览器书签。」
  - 当前文件夹没有直接子书签：「这个文件夹里还没有网址。可以添加，或从别的文件夹拖进来。」
  - 搜索无命中：「没有符合的收藏。」

添加：

- 「添加」打开 `QDialog`，标题「添加收藏」。字段：名称（可空）、网址、备注。按钮「确定」「取消」。
- 名称为空时用主机名，规则与 `page_boot._site_name_from_url` 相同（去掉协议和 `www.`）。
- 网址必须通过下面的 `normalize_http_url`。失败用 `message_box_warn`，标题「网址不能用」，正文「只接受 http 和 https 网址。」
- 同一文件夹里已有相同 `url_key`：不新增，状态「这个文件夹里已经有了。」与开机员「已经有了。」同一语气。别的文件夹里有同一网址仍然添加。
- 「粘贴网址」读 `QApplication.clipboard().text()`。只接受剪贴板里的第一条非空行，而且整段去掉空白后必须是一条合法网址。长文章不抽链接。失败状态：「剪贴板里不是一条网址。」成功则打开「添加收藏」，网址已填好，名称仍可空。
- 焦点在搜索框或备注框时，Ctrl+V 和 Ctrl+Z 都交给该控件。页面只在焦点不在这两个框里时处理 Ctrl+Z。不注册会抢走编辑框的应用级快捷键。不注册全局剪贴板监听，粘贴助手继续独占那条链路。焦点在列表或树上时，Ctrl+V 等于「粘贴网址」。

备注：

- 底部 `QPlainTextEdit`，最多 4000 字，纯文本。
- 恰好选中一条书签时可编辑；选中文件夹、多选或没有选择时禁用，占位「选中一条收藏后可以写备注。」
- 失焦或防抖 500ms 后写入节点的 `note` 和 `updated`。备注按键不进撤销栈。

撤销只保留一步，按钮「撤销」，工具提示「撤销上一步整理（Ctrl+Z）」。覆盖删除、移动、拖拽改序、改名、新建文件夹、导入、替换全部、从开机员带入。执行前 `deepcopy` 节点表（2000 条约 1MB）。撤销是 store 的一个命令：把快照换回内存，用同一次 `os.replace` 原子写回 `marks.json`，界面再按这份文档刷新。只改内存不够，崩溃或随后的重置会把刚撤销的编辑又写回来。撤销后状态「已撤销。」没有重做。备注打字不进这一步。`reload_from_disk` 清空这个栈。

焦点在备注框或搜索框时，Ctrl+Z 留给该控件（备注是文本撤销，搜索框通常无操作）。焦点在列表、树或工具条上时，Ctrl+Z 才是这一步库撤销。

每次结构修改（含撤销）立刻原子写 `marks.json`，并 `_mark()` 让主窗口在 500ms 后把小设置写入 `user.txt`。备注只把 store 标脏并 `_mark()`。`export_settings` 里的 flush 只在脏标记为真时，把备注写进当前已经装入的那份文档。重装之后脏标记为假，flush 不得创建或覆盖文件。崩溃窗口内最多丢掉最后一次还没防抖完的备注。

### 导入与导出

两个主按钮始终在第二行左侧。「导入」「导出」不放进菜单，也不进系统总览。

导出用 `QFileDialog.getSaveFileName`：

- 标题：「导出收藏」
- 建议文件名：`网站收藏夹.json`
- 过滤器，第一项即默认：`本程序收藏 (*.json);;浏览器书签 HTML (*.html)`
- 用户选好目录后，默认过滤器下直接确定就是一份全量 JSON，不需要再改格式。
- 若所选过滤器是 HTML，而文件名仍以 `.json` 结尾，改成 `.html`；反过来同样处理。没有扩展名就按过滤器补上。
- 覆盖确认用系统保存框自己的提示，不再加第二层确认。
- 导出范围永远是整库。只导出当前文件夹会让本程序格式无法无损往返。
- 写盘失败：`message_box_critical`，标题「导出失败」，正文「没有写到磁盘，请查看日志。」库不变。`log.exception("导出收藏失败")`。

导入用 `QFileDialog.getOpenFileName`：

- 标题：「导入收藏」
- 过滤器：`书签文件 (*.json *.html *.htm);;本程序收藏 (*.json);;浏览器书签 HTML (*.html *.htm);;所有文件 (*.*)`
- 格式不看扩展名，看内容。先去掉 UTF-8 BOM 和前导空白，再判断：以 `{` 开头走 JSON，以 `<` 开头走 HTML。浏览器导出和另存的文件经常带 BOM 或空行，不能只看第一个字节。普通网页仍然拒绝，规则见 Netscape 一节。读入前先看文件大小，大于 32MiB 直接拒绝。8MiB 会挡住带大量 `ICON` base64 的 Firefox / 浏览器导出，那种文件往往只有几百条真链接。32MiB 盖得住 8000 条带图标的个人导出。解析时丢掉 `ICON` 和 `ICON_URI`，不把 base64 放进节点。HTML 用 `HTMLParser.feed` 分块读，避免再复制一份巨大字符串。节点数、深度、字段长度的上限不变。不读浏览器正在使用的配置目录。
- 认不出来：不改库，`message_box_warn`，标题「无法导入」，正文「这个文件不是收藏夹能认的格式。」状态不写加入/跳过/失败。
- 认出来之后才弹出「导入到哪里」。

「导入到哪里」是三个互斥选项：

1. 「放入当前文件夹」。默认。当前是「根目录」时表示库的根。对话框写明「当前文件夹：工作」或「当前文件夹：根目录」。
2. 「放入新文件夹」。输入框预填 `导入 YYYY-MM-DD HH-mm`（本地时间）。同名则加 ` (2)`。文件里没有任何可导入节点时不创建这个文件夹。
3. 「替换全部」。不作为下次的默认值。选它并点「导入」后，再出一层 `QMessageBox.warning`，标题「替换全部收藏」，正文「现有收藏会被这份文件里能用的条目整个换掉。不能用的网址会被丢掉。」默认按钮 No。取消则整个导入中止，磁盘不动。

前两项记入 `marks.import_mode`（`into_current` 或 `new_folder`）。`replace` 只存在于这一次对话框，不写入设置。

结果只写状态行，不再弹成功框：

- 追加进当前文件夹：`加入 12，跳过 3，失败 1。`
- 新文件夹：`已放入「导入 2026-12-07 15-04」：加入 12，跳过 3，失败 1。`
- 替换：`已替换全部：加入 12，跳过 0，失败 1。`
- 文件合法但没有书签：唯一的状态句是「加入 0，跳过 0，失败 0。文件里没有收藏。」库不变，不建日期文件夹。不要再写一套只剩「文件里没有收藏」的句子。
- 失败数大于 0 且不超过 5 时，状态标签的 tooltip 写每条失败原因（只写原因和 scheme，不写完整恶意网址）。超过 5 条 tooltip 写「另有 N 条未列出」。

计数口径：

| 计数 | 算什么 |
| --- | --- |
| 加入 | 新写入的书签条数。新文件夹不占这个数。 |
| 跳过 | 同文件夹里 `url_key` 已存在的书签，加上 Netscape 分隔线 `<HR>`。 |
| 失败 | 非 http(s)、带账号密码的网址、空主机、超长、截断掉的超出上限部分、文件后半段解析失败。 |

文件内容里新建了嵌套文件夹时，同一行再追加「，新建文件夹 4」。这个数字是文件里新建出来的文件夹个数，不是日期文件夹。日期文件夹只出现在「已放入「导入 …」」里。替换全部时「加入」是替换后库里的书签数。

重复规则：

- 同一目标文件夹里，`url_key` 相同的书签跳过，保留原有的名称和备注，不用导入文件覆盖。
- 跨文件夹的相同网址保留，不算跳过。搜索结果用路径把它们分开。
- 导入文件内部，同一文件夹路径下的第二条相同网址跳过。
- 追加导入时，同一父文件夹下标题完全相同（去掉首尾空白、区分大小写）的文件夹合并，不另建「工作 (2)」。这样重复导入同一份浏览器书签是幂等的。手动「新建文件夹」仍然避让重名，两条路径不混用。
- 本程序 JSON 追加导入时，若 id 与库里已有 id 冲突，给新节点重新发 id，不覆盖旧节点。父子关系按文件内的 id 映射到新 id。

空文件与部分失败：

- 合法 JSON 且 `nodes` 为空，或 HTML 里没有 `<A>` 也没有 `<H3>`：不改库，不建日期文件夹，状态只用「加入 0，跳过 0，失败 0。文件里没有收藏。」
- 文件整体无法解析：不改库，走「无法导入」，不算部分成功。
- 解析出一部分坏网址：好的留下，坏的计入失败。内存里组装完整新树后，一次 `os.replace` 写盘。写盘失败则内存也不换，库保持原样。
- HTML 后半段让解析器抛错：若前面已经得到节点，提交前面的，失败 +1，原因「文件后半段无法解析」。若一个节点都没有，按整体无法解析处理。
- 单次导入上限：8000 条书签、800 个文件夹、深度 30，文件 32MiB。超出的书签计入失败，状态追加「已到上限，后面的没有再读。」PR 1 要有一份夹具：几个真的 `<A HREF>`，加上很长的 `ICON` base64。断言这些链接被导入，节点里没有图标数据。
- 库的硬上限：8000 条书签、800 个文件夹。手动再添加时状态「已经到 8000 条上限。」设计目标仍是 2000 / 200，界面不按百万行来做。到 5000 条时状态提示「收藏已经很多，搜索仍可用，但不建议再加。」但不拒绝。

「从开机员带入」是普通中按钮，不是导入对话框里的隐藏项。点击后：

- 若 `page_boot` 已创建且有 `export_settings`，读它的 `sites`，这样还没落盘的开机员修改也算上。否则读当前 `prefs["boot"]["sites"]`。
- 复制到当前文件夹（「根目录」则复制到根）。名称用开机员的 `name`，网址重新走 `normalize_http_url`。开机员那条宽松规则会把 `javascript:alert(1)` 收成 `https://javascript:alert(1)`。后者 scheme 已经是 https，但主机名解析会失败，必须计入失败，不复制。测试断言见网址一节。
- 不删除、不修改 `boot.sites`。
- 开机员没有网站：状态「开机员里还没有网站。」
- 结果行与导入相同。这一步默认不发生，没有启动任务，没有勾选框。

```mermaid
sequenceDiagram
  participant U as 用户
  participant P as PageMarks
  participant S as marks_store
  participant D as marks.json
  U->>P: 点「导入」并选文件
  P->>S: sniff + parse
  alt 认不出格式
    S-->>P: 格式错误
    P-->>U: 警告框，库不变
  else 解析出节点
    P-->>U: 「导入到哪里」
    alt 替换全部
      P-->>U: 再确认，默认否
    end
    P->>S: 追加或替换，同文件夹去重
    S->>D: 临时文件后 os.replace
    P-->>U: 加入 N，跳过 N，失败 N
  end
```

### 数据从哪来、备份怎么带走

```mermaid
flowchart LR
  page["PageMarks"] --> store["utils/marks_store.py"]
  store --> json["userdata/marks.json"]
  page --> prefs["user.txt 的 marks 小段"]
  ui["MainWindow._collect_user_prefs"] --> page
  ui --> txt["userdata/user.txt"]
  bak["数据管理导出"] --> zip["zip 整个 userdata"]
  json --> zip
  txt --> zip
  redact["只改写 zip 里的 user.txt"] --> txt
  boot["boot.sites 不读不写，除非点从开机员带入"] -.-> page
```

`utils/data_backup.py` 的 `export_backup` 遍历 `userdata/`。只有相对路径正好是 `user.txt` 时才调用 `redact_api_keys`。`marks.json` 按普通文件进 zip，不经过这个函数。`redact_api_keys` 只在 `_SECTIONS` 里删密钥字段：`ollama_chat`、`gameassist`、`game_assist`、`gamebrain` 的 `api_key` 和 `api_key_dpapi`。它不扫描其它段，也不会删网址。不要把 `marks` 加进 `_SECTIONS`。不要把书签 JSON 送进 `redact_api_keys`。收藏不是密钥。

系统总览「导出」在打包前调用 `_save_user_prefs`（约 7628 行），那会走到 `_collect_user_prefs`。`export_settings` 只有脏标记为真时才 flush 备注，写进当前已装入的文档。这样备份里的 JSON 和当时内存一致，也不会在没有脏备注时重写文件。

导入和重置不能走开机员那条 `apply_settings`。`_apply_records_from_disk` 只调用 `_apply_prefs_to_all_pages`。那里的 `page_keys`（约 7445–7462 行）没有 `boot`，也没有收藏夹。文件型界面是后面单独刷新的，例如 `page_paste._reload()`。重置更危险：`_on_reset_records` 先清掉 `local_data_roots()` 里的目录，`marks.json` 会没；`_apply_factory_defaults_after_records_reset` 接着 `_apply_prefs_to_all_pages`，然后立刻 `_save_user_prefs()`。若页面还活着，而 `export_settings` 把旧树 flush 出去，刚删掉的文件会被原库写回来。主题、窗口或 apply 过程里勾选框的 `toggled` 也会在 500ms 后触发同一次保存。

因此在 `_apply_prefs_to_all_pages` 的文件型数据那段、紧挨 `page_paste._reload()`、在函数返回之前，若 `page_marks` 已创建，调用：

```python
page.reload_from_disk(
    prefs.get("marks") if isinstance(prefs.get("marks"), dict) else {}
)
```

这里的 `prefs` 是 `_apply_prefs_to_all_pages(prefs)` 收到的整份用户文件。传进 `reload_from_disk` 的是其中的 `marks` 段，不是整份文件，也不是 `None`。段缺失或不是 dict 时传 `{}`。不要省略参数。重置时这份 `prefs` 是 `default_prefs()`（约 7559 行），所以段是出厂的空 `last_folder`、`into_current`、空 `expanded`。导入时这份 `prefs` 是 `_apply_records_from_disk` 里刚 `load_user_prefs()` 的结果。

1. 丢掉内存里的树、撤销栈和脏备注，此时不写盘。
2. 再读磁盘上的 `marks.json`。文件不存在就是空库，并且不得因此创建文件。
3. 刷新界面之前，用传入的 `marks` 段恢复 `last_folder`、`import_mode`、`expanded`，写到页面字段上，仍然不写 JSON。`import_mode` 不是 `into_current` 或 `new_folder` 时用 `into_current`。`expanded` 只留刚读入的树里存在的文件夹 id，最多 200 个。`last_folder` 不是这棵树里的文件夹 id 时用 `""`（根目录）。
4. 刷新树和列表。

调用返回之后，`export_settings` 必须返回刚刚写上页面的这三个键，不能返回重装前的文件夹 id、导入方式或展开列表。脏标记为假，flush 是空操作，不会把旧树盖回 `marks.json`。重置在这个函数返回后立刻 `_save_user_prefs()`（约 7567 行），三键必须在返回前已经换成传入的段，否则新的 `user.txt` 会写回旧 id。导入完成路径已经会进 `_apply_prefs_to_all_pages`，不必再找第二个入口。`finish` 清掉 `_data_backup_worker` 之后，勾选框的 `toggled` 仍可能在 500ms 后存盘，那一次也只能写出恢复后的三键。页面还没创建时没有内存树，跳过即可。

`_on_reset_records` 的说明文字加上一条「网站收藏夹（marks.json）」。只改文案不够，重装钩子必须在同一处 `ui_main.py` 里。

关窗时的 `save_user_prefs` 仍会 `export_settings`。那时脏备注可以写进重装之后的那份文档，不会写进重装前的旧树。

store 测试（无窗口）：先写入文档 A，再像恢复那样把文件换成 B，调用 `reload`，再 `flush` / `save`。磁盘字节必须仍是 B。脏备注在 `reload` 之后不得写回。

### 模块边界

`utils/marks_store.py` 不 import PyQt。页面只负责对话框、选择和绘制。下面这些都在 store 里，测试直接调用：

- 路径、加载、隔离损坏文件、原子保存
- `normalize_http_url`、`url_key`
- 增删改、移动、改序、合并文件夹
- 本程序 JSON、Netscape HTML、Chrome/Edge JSON 的解析和前两种的导出
- 导入计划：给定目标父节点和模式，返回新文档和计数，不碰 Qt

页面禁止自己拼 HTML，也禁止 `QTextDocument.setHtml`。

## API / Interface Changes

导航和偏好没有对外的 HTTP API。进程内新增下面这些。

`PageMarks` 对齐开机员：

```python
def set_prefs_dirty_callback(self, fn) -> None: ...

def export_settings(self) -> dict:
    """脏标记为真时，才把备注写进已经装入的文档。不创建文件，不含书签树。
    三个键始终是页面当前字段。reload_from_disk 返回后必须已是刚恢复的值。"""
    self._store.flush_if_dirty()
    mode = self._import_mode
    if mode not in ("into_current", "new_folder"):
        mode = "into_current"
    return {
        "last_folder": self._last_folder,
        "import_mode": mode,
        "expanded": list(self._expanded)[:200],
    }

def apply_settings(self, data: dict) -> None:
    """只给第一次创建页面用：恢复小段，尚未装入时读盘。不覆盖一次已经活着的树。"""

def reload_from_disk(self, marks: dict) -> None:
    """marks 是 user.txt 的 marks 段，不是整份用户文件。此钩子不接受 None，也没有默认值。
    丢掉树、撤销栈和脏标记，再读现在的 marks.json。缺文件则空库且不创建。
    刷新前套用段里的 last_folder、import_mode、expanded。
    last_folder 不是刚读入的树里的文件夹 id 时用空字符串。
    返回后 export_settings 必须返回这三键的恢复值，重置保存才不会写回旧 id。"""
```

`apply_settings` 只在 `_apply_page_settings` 创建页面时走。备份导入和重置走 `reload_from_disk`，由 `_apply_prefs_to_all_pages` 调用，并且必须传入 `marks` 段。日常编辑不走这两条，避免 500ms 存盘把界面打回旧状态。`export_settings` 读的是 `_last_folder`、`_import_mode`、`_expanded`。重装先改这三个字段，紧接着的重置保存和 500ms 防抖保存才会写出恢复后的段。

`utils/user_prefs.py`：

- `DEFAULT_SIDE_ORDER` 在 `boot` 与 `paste` 之间插入 `marks`。
- `default_prefs()` 增加 `"marks"` 段（见下一节）。
- 新增 `fill_missing_side_keys`。`_apply_side_order` 的调用是 `fill_missing_side_keys(valid, self._default_side_order(), _NAV_INSERT_BEFORE)`。

`clock_idle._PAGE_ATTR` 增加 `"marks": "page_marks"`。

不新增信号，不新增热键，不改 `boot.export_settings` 的形状。

## Data Model Changes

### 文件

路径：`os.path.join(userdata_dir(), "marks.json")`，`userdata_dir` 来自 `utils/app_paths.py`。固定文件名，不接受用户改路径。

2000 条、每条约 300 字节，大约 600KB。备注拉满时单文件仍应停在几 MB。导入文件上限 32MiB，用来容纳带 `ICON` 的 Netscape 导出；图标数据不写入 `marks.json`。

原子写，与 `save_user_prefs` 相同：

```python
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(doc, f, ensure_ascii=False, indent=2)
    f.write("\n")
os.replace(tmp, path)
```

打开页面但什么都没改：不创建文件。文件不存在等于空库。第一次添加、导入或导出才创建。

损坏或 `schema` 大于 1：移到 `userdata/marks.invalid.<reason>.<YYYYmmdd_HHMMSS>.json`，内存改用空库，`log.exception` 或 `log.warning`。不覆盖原文件内容之外的隔离副本。`schema` 大于 1 时隔离后也不再写一个 schema 1 的空文件盖住它，避免新版本的库被旧程序清掉。启动不因这个文件失败。

### schema 1

```json
{
  "schema": 1,
  "nodes": [
    {
      "id": "a1b2c3d4e5f6",
      "parent": "",
      "order": 0,
      "kind": "folder",
      "title": "工作",
      "url": "",
      "note": "",
      "created": 1733560000,
      "updated": 1733560000
    },
    {
      "id": "b2c3d4e5f6a1",
      "parent": "a1b2c3d4e5f6",
      "order": 0,
      "kind": "bookmark",
      "title": "B站",
      "url": "https://www.bilibili.com/",
      "note": "看视频",
      "created": 1733560000,
      "updated": 1733560000
    }
  ]
}
```

| 字段 | 规则 |
| --- | --- |
| `schema` | 整数。只写 1。没有这个字段但有合法 `nodes` 时按 1 读。大于 1 拒绝装载。 |
| `id` | 新节点用 `uuid.uuid4().hex[:12]`，与开机员 `_new_id` 相同。读入时接受 `^[0-9a-f]{8,32}$`，否则重发。 |
| `parent` | 父文件夹 id，根节点是 `""`。书签不能当父节点。 |
| `order` | 同一父节点下从 0 连续编号。每次保存前重排，不靠稀疏序号。 |
| `kind` | `folder` 或 `bookmark`。别的丢掉。 |
| `title` | 文件夹最多 80 字，书签最多 200 字。空白标题的书签改用主机名，空白标题的文件夹丢掉。 |
| `url` | 书签必填，且已经是规范后的 http(s)。文件夹必须是空字符串。 |
| `note` | 纯文本，最多 4000 字。文件夹必须是空字符串。 |
| `created` / `updated` | Unix 秒。缺省或非法则用装载时刻。改名、改备注、移动时更新 `updated`。 |

装载时做一次修复，不让坏指针弄崩界面：缺父节点、父节点不是文件夹、或者成环的节点，改挂到根上并记一条 `log.warning`。同父节点下重复 id 丢掉后来的那条。

导出的本程序 JSON 可以多一个 `exported_at`（ISO 本地时间）。导入忽略它，不写回库。往返保留 `id`、`parent`、`order`、`kind`、`title`、`url`、`note`、`created`、`updated`。

### user.txt 小段

```json
"marks": {
  "last_folder": "",
  "import_mode": "into_current",
  "expanded": []
}
```

`last_folder` 是文件夹 id，`""` 表示「根目录」。`import_mode` 只允许 `into_current` 和 `new_folder`。`expanded` 最多 200 个文件夹 id，多的丢掉。这一段预计小于 4KB。`export_settings` 的测试要断言键集合正好是这三个，不能出现 `nodes`。

重装时这三键来自传入 `reload_from_disk` 的 `marks` 段，并在刷新前写上页面。`last_folder` 若不是刚读入的树里的文件夹 id，改为 `""`。`expanded` 里不是该树文件夹 id 的项丢掉。这样重置后立刻保存，以及导入后 500ms 的防抖保存，写出的都是恢复后的段，不是活页面上的旧 id。

`default_prefs` 加上这段之后，旧文件深度合并即可。不增加 `_PREFS_VERSION`，也不把 `marks` 放进 `_APP_SECTIONS`。`_APP_SECTIONS` 是「像不像本程序」的判定，加一个新段会改变合法性判断，没有必要。

### 网址规范化

`boot_desk.normalize_url`（`utils/boot_desk.py` 47–54 行）在 scheme 不是 http(s) 时会前面加 `https://`。`javascript:alert(1)` 会变成 `https://javascript:alert(1)`。开机员继续用它。收藏夹用更严的函数，并且必须按下面的顺序，不能先看有没有 `://` 再补前缀。`javascript:` 和 `data:` 都没有 `://`，先补 `https://` 会让它们变成合法的 https 字符串。

```python
def normalize_http_url(raw: str) -> str:
    """返回可保存的 http(s) 网址；不能用则返回空字符串。

    顺序：去空白 → 拒绝空、控制字符、内部空白、长于 2048
    → 若第一个冒号前是 scheme（^[A-Za-z][A-Za-z0-9+.-]*$），只接受 http/https
    → 没有 scheme 才补 https://
    → urlsplit。拒绝 userinfo、空主机，以及 hostname/port 的 ValueError。
    """
```

具体规则：

- 去掉首尾空白。空串返回 `""`。含控制字符或内部空白返回 `""`。长于 2048 返回 `""`。
- 在任何补前缀之前判断 scheme。第一个冒号左边若匹配 `^[A-Za-z][A-Za-z0-9+.-]*$`，那就是 scheme。只接受 `http` 和 `https`（大小写不敏感）。`javascript:`、`JAVASCRIPT:`、`data:`、`file:`、`ftp:`、`vbscript:`、`about:`、`chrome:`、`edge:`、`blob:` 以及任何别的 scheme 都返回 `""`。
- 只有没有 scheme 的字符串才补 `https://`。`example.com/a` 得到 `https://example.com/a`。
- 然后 `urllib.parse.urlsplit`。有 userinfo（`user:pass@host`）返回 `""`。主机名为空返回 `""`。`hostname` 或 `port` 抛 `ValueError` 也返回 `""`。因此开机员已经存下的 `https://javascript:alert(1)` 被拒绝，不能再带进来。
- 路径里仅仅出现字母 javascript 的 https 网址仍然接受，例如 `https://example.com/javascript`。`http://localhost:8080/a` 接受。
- 存盘时 scheme 小写，主机名小写。路径和查询保持原样。不主动删 fragment；比较时再丢。

PR 1 的断言：下列输入都得到 `""`：`javascript:alert(1)`、`JAVASCRIPT:alert(1)`、`data:text/html,hi`、`https://user:pass@example.com/`、`https://javascript:alert(1)`。下列输入被接受：`example.com/a`、`http://localhost:8080/a`、路径中含有 `javascript` 这几个字母的 https 网址。

比较键 `url_key`：

- scheme、主机小写。
- 丢掉 fragment。
- 丢掉默认端口 80 / 443。
- 空路径当成 `/`，非根路径去掉末尾 `/`。
- 查询字符串原样保留，不排序。
- 存进文件的 `url` 是规范化结果，不是比较键，这样路径大小写还能往返。

### Netscape HTML

用标准库 `html.parser.HTMLParser`。不执行，不加载图片，不读 `ICON` / `ICON_URI`（里面经常是大段 base64）。

认作 Netscape 的条件：含 `<!DOCTYPE NETSCAPE-Bookmark-file-1>`，或者同时能看到 `DL` 与 `DT` 下的 `H3` 或带 `HREF` 的 `A`。普通网页拒绝。

| 标签 | 处理 |
| --- | --- |
| `DT` + `H3` | 文件夹，标题是文本。随后的 `DL` 是它的子节点。 |
| `DT` + `A` | 书签。`HREF` 走 `normalize_http_url`，可见文本是标题。 |
| 紧跟书签的 `DD` | 备注，只收文本。 |
| `HR` | 分隔线，跳过，计入跳过。不存。 |
| `SCRIPT`、`STYLE`、事件属性、`ICON` | 忽略。 |

编码：先 UTF-8（含 BOM），失败再试 GB18030。不用 chardet。

导出，供浏览器「导入书签」直接使用：

```html
<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>网站收藏夹</TITLE>
<H1>网站收藏夹</H1>
<DL><p>
    <DT><H3 ADD_DATE="1733560000">工作</H3>
    <DL><p>
        <DT><A HREF="https://example.com/" ADD_DATE="1733560000">示例</A>
        <DD>备注
    </DL><p>
</DL><p>
```

标题、备注、`HREF` 都用 `html.escape(..., quote=True)`。没有备注就不写 `DD`。不写分隔线，不写图标。`ADD_DATE` 用 `created`。兄弟节点按 `order`。HTML 往返能保住文件夹、顺序、标题、网址、备注和创建时间，保不住 id 和 `updated`。无损往返只承诺本程序 JSON。

### Chrome / Edge Bookmarks JSON

用户自己把文件复制出来再选。本程序不去读：

- `%LOCALAPPDATA%\Google\Chrome\User Data\Default\Bookmarks`
- `%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\Bookmarks`

判定：JSON 对象，含 `roots`，且没有本程序的 `schema == 1` 加 `nodes` 列表。两者都有时以本程序格式为准。

读取 `roots` 里实际出现的 `bookmark_bar`、`other`、`synced`，有 `mobile` 也读。每个根本身就是文件夹对象，含 `name`、`type` 和 `children`，不是一个裸列表。标题用 `name`（中文 Chrome 一般是「书签栏」「其他书签」「移动设备书签」，Edge 是「收藏夹栏」「其他收藏夹」）。`name` 为空时按 key 回退到「书签栏」「其他书签」「同步的书签」。

每个文件夹，包括每个根，只从自己的 `children` 列表往下读。`children` 缺失或不是列表，就当作没有子节点。`type == "folder"` 的子项再读它的 `children`。`type == "url"` 取 `name` 和 `url`。别的 `type` 跳过并计入失败。不读 `checksum`、`meta_info`、`date_added`。Chrome 的时间是 WebKit 微秒，不换算。导入后 `created` 和 `updated` 用当前时间。这个格式没有备注。

PR 1 的最小夹具要带上 `children`，并断言文件夹和网址都在：

```json
{
  "version": 1,
  "roots": {
    "bookmark_bar": {
      "name": "书签栏",
      "type": "folder",
      "children": [
        {
          "name": "工作",
          "type": "folder",
          "children": [
            {"name": "示例", "type": "url", "url": "https://example.com/"}
          ]
        }
      ]
    }
  }
}
```

只读根、不读 `children` 会得到文件夹和零条书签。这不符合「把浏览器里已有的文件导入」。

不导出 Chrome JSON。交回浏览器走 Netscape HTML，三家都能导入。

## Alternatives Considered

**把树继续放进 `user.txt` 的 `marks.nodes`。**  
和开机员一样省一个文件，`export_settings` 也最直观。但 2000 条加备注会把每次 500ms 防抖都写进那个已经很大的文件，和「树可以变大就不要放进 user.txt」冲突。备份脱敏虽然不会误伤没有 `api_key` 的段，可用户偏好和书签库的生命周期不同：坏一份 JSON 不应该把整个 `user.txt` 判成非法。否决。

**用 SQLite。**  
查询和排序更从容，但个人库 2000 行用不到，还要多一个文件格式和迁移故事，测试也更重。否决。标准库 JSON 足够。

**右侧继续用开机员那种一卡一个 `QFrame`。**  
视觉最省事，200 条以下也够快。2000 次 `setStyleSheet` 加布局，搜索时整表重建会超过 100ms，滚动也会卡。否决实现方式，保留它的尺寸、颜色和选中规则，改由委托绘制。

**解析 Firefox `places.sqlite` 或自动读取浏览器配置目录。**  
文件在浏览器开着时被锁，schema 也不稳定，还会在用户没点选的情况下读浏览器数据。否决。只接受用户选出的导出文件。

**导入时全局按网址去重。**  
实现更短，但同一篇文章放在「待读」和「工作」里是正常用法。全局去重会在第二次导入时悄悄丢掉另一个文件夹的条目。否决。只在同一文件夹里跳过。

**用 `_NAV_INSERT_BEFORE = {"marks": "paste"}` 把新按钮固定在「粘贴助手」上方。**  
用户一旦把粘贴助手拖走，新按钮会跟到粘贴助手上面，而不是留在开机员下面。现有的「插到默认序前一项之后」已经表达了「在开机员下面」。否决额外锚点。

## Security & Privacy Considerations

书签的标题、网址、备注都是不可信字符串。

| 威胁 | 严重性 | 处理 |
| --- | --- | --- |
| 导入的 HTML 里有脚本 | 高 | 只用 `html.parser`。本页禁止 `QTextEdit` 和 `QTextDocument.setHtml`，禁止 WebEngine，禁止当成本地文件打开。导出时转义。备注框是 `QPlainTextEdit`，不要调用不存在的 `setAcceptRichText`。 |
| `javascript:` / `data:` 被交给浏览器或资源管理器 | 高 | 添加、粘贴、导入、打开前都过 `normalize_http_url`。先认 scheme，再决定要不要补 `https://`。`https://javascript:...` 同样拒绝。失败不调用 `openUrl`。日志只记 scheme 和条数，不记完整 payload。 |
| 网址里的账号密码 | 中 | 拒绝 userinfo。不存 cookie，不读浏览器 Cookie 库。 |
| 备注被当成富文本 | 中 | 只用 `QPlainTextEdit` 的纯文本 API。备注不参与任何 HTML 渲染。 |
| 导入文件路径穿越写到别的目录 | 中 | 库路径只由 `userdata_dir()` 拼接 `marks.json`。导入文件只读。导出路径是保存框返回的那个文件。 |
| 超大文件把界面卡死 | 中 | 先看大小，32MiB 以上不解析。`ICON` 不入库。节点、深度、单字段都有上限。 |
| 备份被当成不含个人数据 | 中 | zip 里会有网址和备注，这和个人库的其他文件一样。它不是 API 密钥。不要把它加入 `_SECTIONS`，也不要送进 `redact_api_keys`。日志的导入导出行只记格式、计数和耗时，不记备注正文。 |
| `schema` 被改坏导致启动失败 | 中 | 隔离文件，页面显示空库，主窗口照常起来。 |
| 替换全部误触 | 中 | 单独一项，再加默认「否」的确认。撤销栈里留着替换前的整库。 |

v1 不访问网络，所以没有 SSRF，也没有「抓标题时打到内网」这件事。打开网站是用户双击之后交给系统默认浏览器，程序自己不发请求。

## Observability

没有指标系统，不加。沿用 `utils/logger.py` 的 `log = get_logger(__name__)`，日志在 `log/app.log`。

| 事件 | 级别 | 内容 |
| --- | --- | --- |
| 导入结束 | info | `收藏导入 format=%s added=%s skipped=%s failed=%s ms=%s` |
| 导出结束 | info | `收藏导出 format=%s bookmarks=%s` |
| 从开机员带入 | info | 同样只记计数 |
| 拒绝的 scheme | info | `收藏拒绝网址 scheme=%s count=%s` |
| 损坏文件被隔离 | warning | 原因和隔离后的文件名 |
| 读、写、解析、打开失败 | exception | `读取收藏失败`、`保存收藏失败`、`导出收藏失败`、`打开收藏网址失败`。在 `except` 里调用，栈才会进去 |

用户能看见的只有状态行和必要的警告框。不把日志句子显示到界面上。

## Rollout Plan

没有功能开关框架。页面随包含注册表的那一次发布出现。可以按下面的 PR 顺序合入：只有 store 的 PR 对用户不可见；导航 PR 合入后按钮会出现，点进去是空库。

回滚：revert 导航注册和页面。留在磁盘上的 `marks.json` 不会被读取。`ui.side_order` 里残留的 `marks` 因不在 `_NAV_BTN_ATTR` 中被忽略。旧 `user.txt` 本来就没有 `marks` 段，合并默认值即可。

数据回滚：替换全部和导入都在撤销栈里留一步，而且撤销会原子写回磁盘。关程序之后撤销栈消失，所以误替换要靠「先导出一份 JSON」。确认框正文不承诺跨会话撤销。重置会删掉 `marks.json`；确认框要写明白，并且 `reload_from_disk` 必须赶在随后的 `_save_user_prefs` 之前丢掉内存树，否则旧库会被写回去。同一次调用还要用传入的 `marks` 段换掉页面上的 `last_folder`、`import_mode`、`expanded`，否则这次保存会把旧 id 写进新的 `user.txt`。

不改数据库，没有迁移脚本。`schema` 从缺省升到 1 是读的时候兼容，不是改用户旧文件。

## References

- `D:\Desktop Assistant\ui_main.py`：`_PAGES_MAIN`、`_SIDE_SECTION_MAP`、`_NAV_BTN_ATTR`、`_NAV_INSERT_BEFORE`、`_PAGE_LOADERS`、`_HOTKEY_PAGE_KEYS`、`_SIDE_SECTIONS`、`_apply_side_order`、`_wire_page`、`_collect_user_prefs`、`_apply_page_settings`、`_apply_prefs_to_all_pages`、`_title_for`、`_on_export_records`、`_on_reset_records`
- `D:\Desktop Assistant\utils\user_prefs.py`：`DEFAULT_SIDE_ORDER`、`default_prefs`、`_deep_merge`、`load_user_prefs`
- `D:\Desktop Assistant\utils\clock_idle.py`：`_PAGE_ATTR`、`HOLD_PAGE_SECTIONS`、`SECTION_IDLE_MS`
- `D:\Desktop Assistant\pages\page_boot.py`：`BootSiteCard`、`_pick`、`_reorder_list`、`MIME_BOOT_CARD`、`_LineHost`、`_open_site`
- `D:\Desktop Assistant\utils\boot_desk.py`：`normalize_url`（收藏夹不调用）
- `D:\Desktop Assistant\pages\page_paste.py`：卡片拖拽 MIME 与拖影
- `D:\Desktop Assistant\utils\data_backup.py`：`export_backup` 只脱敏 `user.txt`
- `D:\Desktop Assistant\utils\prefs_secrets.py`：`redact_api_keys` 只处理 `_SECTIONS` 里的 `api_key` / `api_key_dpapi`
- `D:\Desktop Assistant\styles\style_all.py`：`make_card`、`apply_medium_button`、`apply_primary_button`、`install_card_title`
- `D:\Desktop Assistant\styles\side_nav_icons.py`：`_NAV_COLORS`、`_DRAWERS`
- `D:\Desktop Assistant\tools\test_boot_desk.py`：无窗口逻辑测试与 `QT_QPA_PLATFORM=offscreen` 的页面冒烟怎么分开
- Netscape Bookmark File Format：`<!DOCTYPE NETSCAPE-Bookmark-file-1>`，`DL` / `DT` / `H3` / `A` / `DD` / `HR`
- Chrome / Edge `Bookmarks`：`roots.bookmark_bar`、`roots.other`、`roots.synced` 都是带 `children` 的文件夹；子节点 `type` 为 `folder` 或 `url`

## Key Decisions

- **独立页面，key 用 `marks`。** 开机员继续是扁平的开机名单。两边不自动同步。
- **新按钮靠默认序插在 `boot` 后面，不用 `_NAV_INSERT_BEFORE`。** 调用是 `fill_missing_side_keys(valid, self._default_side_order(), _NAV_INSERT_BEFORE)`，第二个参数不是原始 `DEFAULT_SIDE_ORDER`。旧 `side_order` 会把按钮放在开机员当前格子的正下方。已经存在的 `marks` 不再被挪回去。
- **树在 `userdata/marks.json`（schema 1），`user.txt` 只有 `last_folder`、`import_mode`、`expanded`。** 备份把 JSON 当普通文件放进 zip。`redact_api_keys` 只剥 `_SECTIONS` 里的密钥字段，不要把 `marks` 加进去。
- **活着的页面在恢复或重置之后必须先 `reload_from_disk`。** 钩子在 `_apply_prefs_to_all_pages` 的文件型数据段，紧挨 `page_paste._reload()`，不在 `page_keys`，也不学开机员的 `apply_settings`。调用是 `page.reload_from_disk(prefs.get("marks") if isinstance(prefs.get("marks"), dict) else {})`。参数是 `marks` 段，不是整份 `user.txt`，并且不是 `None`。丢掉树、撤销栈和脏标记后再读盘；缺文件是空库且不创建。刷新前套用段里的三键；`last_folder` 不是刚读入的文件夹 id 则用 `""`。随后 `export_settings` 返回这三键，重置紧接着的 `_save_user_prefs` 不能把旧 id 写回。备注只在仍脏时 flush。
- **列表是一行，和 `_one_line` 一样。** 名称用 `QFont("Microsoft YaHei")`，网址在名称右边。搜索时只给网址加文件夹路径前缀。`QListView` 用 `NoSelection`，按下加选、松开才减选，Shift 的锚点是上一次非 Shift 单击。拖影由委托绘制再铺 alpha 170，不调用 `grab()`。树禁止 InternalMove。
- **虚拟根叫「根目录」，不叫「全部」。** 它只显示 `parent == ""` 的直接子书签。Chrome 导入后若根上没有书签，就选中第一个有书签的子文件夹。
- **网址先认 scheme，再决定是否补 `https://`。** `javascript:`、`data:` 和已经包过的 `https://javascript:...` 都返回空。没有 scheme 时仍补 `https://`。拒绝 userinfo 和 `urlsplit` 的 `ValueError`。
- **导入默认追加。** 文件上限 32MiB，解析时丢掉 `ICON`。同文件夹按 `url_key` 跳过，跨文件夹保留。Chrome 文件夹的子节点在 `children` 里。只有「替换全部」加默认否的确认才会清库。
- **无损往返是本程序 JSON。HTML 是浏览器交换格式。** 不读浏览器配置目录，不解析 `places.sqlite`。
- **撤销只有一步，并且会原子写回快照。** 焦点在备注或搜索框时 Ctrl+Z 留给该控件。备注打字不进库撤销。
- **「从开机员带入」是显式按钮，并且不排在整理功能后面。** 工具条两行全部用 `apply_medium_button`。图标色是 `#B45309` / `#9A3412`，测试要看到白色丝带像素。
- **不改全局 QSS，不加依赖，不加子页签，不加热键。** 脏标记只加在 `_wire_page` 的那条元组里。空闲和按住必须同时改 `_SIDE_SECTION_MAP` 和 `clock_idle._PAGE_ATTR`。

## PR Plan

### PR 1 — 收藏库的数据模型和测试

- 标题：`Add marks library store without UI`
- 文件：`utils/marks_store.py`，`tools/test_marks_store.py`
- 依赖：无
- 内容：schema 1 的加载、修复、隔离、原子保存；移动和改序；`normalize_http_url` 按「先 scheme、后补 https」实现，并覆盖评审里的拒绝和接受向量，包括 `https://javascript:alert(1)`。同文件夹去重、跨文件夹保留、文件夹合并。本程序 JSON 往返。Netscape 解析和导出，含一份以 `ICON` base64 为主、只有几条真链接的夹具。Chrome/Edge 夹具必须含 `roots.bookmark_bar.children` 里的一层文件夹和一条 URL。空文件、坏文件、32MiB 以上拒绝。另有一条：写入 A，把文件换成 B，`reload` 后 `flush`，字节仍是 B。测试不创建 `QApplication`。从 `D:\Desktop Assistant` 运行 `python -m unittest tools.test_marks_store`。

### PR 2 — 侧栏、空壳，以及已经能用的导入导出

- 标题：`Show 网站收藏夹 and enable import export`
- 文件：`utils/user_prefs.py`，`ui_main.py`（导航、`_wire_page`、创建时的 `apply_settings`、`_collect_user_prefs`；还不含恢复钩子），`utils/clock_idle.py`，`styles/side_nav_icons.py`，`pages/page_marks.py`，`tools/test_marks_store.py`（侧栏纯函数）
- 依赖：PR 1
- 内容：`DEFAULT_SIDE_ORDER` 与 `_SIDE_SECTIONS` 把 `marks` 放在 `boot` 后。调用必须是 `fill_missing_side_keys(valid, self._default_side_order(), _NAV_INSERT_BEFORE)`，并保住 `ben3` 在 `ollama` 前。`_wire_page` 的元组加上 `marks`，只接一次脏标记。`_PAGE_ATTR`、标题、懒加载、图标 `#B45309` / `#9A3412`。两行工具条全部 `apply_medium_button`。「导入」「导出」「从开机员带入」在这一 PR 就启用，目标先是根目录，不依赖拖拽和委托列表。对话框、结果行、替换全部的二次确认都在这里。列表区可以先只显示条数和结果，PR 3 再换成卡片行。`export_settings` 只在脏时 flush。页面冒烟用 `QT_QPA_PLATFORM=offscreen`：能打开，`QPlainTextEdit.toPlainText()` 在 `setPlainText` 之后读得回，不调用 `setAcceptRichText`。图标测试检查白色丝带像素，不只查 `isNull()`。不改其他业务页。含 PR 2 的发布必须连同 PR 4 一起合，否则重置会把旧树写回。

### PR 3 — 文件夹、单行列表、拖拽和搜索

- 标题：`Organize bookmarks with a one-line list`
- 文件：`pages/page_marks.py`。store 的移动和撤销写盘已在 PR 1，这里只接界面
- 依赖：PR 2。不挡住 PR 4
- 内容：「根目录」树，禁止 InternalMove。委托画单行，字体 `"Microsoft YaHei"`。`NoSelection`，按下加选、松开减选，Shift 锚点是上一次非 Shift 单击。委托绘制拖影（alpha 170），2px 插入线。多选移动和删除、改名、添加、粘贴一条网址、备注、搜索、打开。撤销按钮调用 store 的原子写回。焦点在备注或搜索框时不抢走 Ctrl+Z。不改 `page_boot.py` 和 `page_paste.py`。导入按钮保持 PR 2 的行为。

### PR 4 — 恢复和重置时重读 marks.json

- 标题：`Reload marks library after backup restore and reset`
- 文件：`ui_main.py`（`_apply_prefs_to_all_pages` 的文件型数据段，以及重置说明文案），`pages/page_marks.py` 的 `reload_from_disk`
- 依赖：PR 2。不依赖 PR 3
- 内容：在 `page_paste._reload()` 那一段旁边，若 `page_marks` 已存在就调用 `page.reload_from_disk(prefs.get("marks") if isinstance(prefs.get("marks"), dict) else {})`。参数是 `marks` 段，不是整份用户文件，不传 `None`。方法文档字符串写明这个参数。丢掉树、撤销栈和脏标记，再读磁盘；缺文件则空库且不创建。刷新前套用该段的 `last_folder`、`import_mode`、`expanded`；`last_folder` 不是刚读入的树里的文件夹 id 时用 `""`。然后才允许 `_apply_factory_defaults_after_records_reset` 里的 `_save_user_prefs`。调用返回后 `export_settings` 必须返回刚恢复的三键，不得把重装前的文件夹 id 写进新的 `user.txt`，也不得把重装前的树 flush 回去。重置文案写上「网站收藏夹（marks.json）」。不把 `marks` 加入 `prefs_secrets._SECTIONS`，不改 `data_backup.py`。PR 1 已有「换成 B 再 flush 仍是 B」的 store 测试；这一 PR 把同一个合同接到主窗口钩子上，并保证三键跟着传入的段走。

## Open Questions

没有必须等产品拍板才能实现的问题。根目录不叫「全部」、32MiB 并丢掉 `ICON`、恢复钩子放在 `_apply_prefs_to_all_pages` 且传入 `marks` 段，都已经定了。若以后要跨会话撤销「替换全部」，再加自动副本；这一版用导出按钮和会写盘的一步撤销就够。
