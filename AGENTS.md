# Desktop Assistant 项目规则

## Chrome 缓存提取

修改前阅读 docs/ChromeCache.md。用户指定同一视频只显示最高分辨率版本。最高画质缺片时保留缺片提示，不得降级显示、预览或保存较低画质。只有像素数相同才比较完整性与大小。保持最高画质相关回归测试通过。

## 垂直滚动条

- 所有桌面页面、弹窗和新建控件的垂直滚动条，唯一外观标准为 `styles/style_all.py` 的 `VERTICAL_SCROLLBAR_QSS`。深浅主题由 `ui_main.py` 统一加载。需调整时只改这份定义。
- 禁止在页面、组件或单独主题中重复定义或覆盖垂直滚动条的颜色、尺寸、边距、圆角、滑块状态和箭头。独立窗口未继承主窗样式时，直接复用上述常量。
- 默认采用 `Qt.ScrollBarAsNeeded` 并由 `utils/scroll_layout.py` 统一预留宽度。内容增减时，滚动条显隐不得改变内容宽度或造成布局抖动。确需隐藏时使用 `Qt.ScrollBarAlwaysOff`，禁止通过宽度为零隐藏。
- 修改后运行 `python -m unittest discover -s tests -p "test_scroll_layout.py"`，验证深浅主题、滚动条外观和布局稳定性。
