# Chrome 缓存提取维护说明

下载页的“Chrome 缓存提取”读取 Windows Chrome 的 blockfile 缓存。默认扫描 Default 和 Profile * 下的 Cache/Cache_Data。仅识别带 data_1 的目录。

## 固定规则（用户指定）

- 同一来源、同一视频 ID 在列表中只显示一个版本，按宽 × 高的像素总数取最高分辨率。仅在像素数相同时，才依次比较完整性和文件大小。
- 最高画质缺片时仍显示该画质及缺片状态。即使低画质完整，也禁止自动降级、另列低画质、用低画质替代预览或保存。补齐后直接更新原行。
- 排查漏扫时，检查缓存读取、分片匹配和刷新逻辑，保留上述规则及相应回归测试。
- X 独立视频按容器、分块长度和视频轨道识别，不依赖编码目录白名单。页面可见时，即使缓存时间戳不变，也每隔约 20 秒复查。
- 每条记录保留“播放”按钮。最高画质缺片时禁用，补齐后原位启用。播放和双击共用临时预览，不写入下载目录。

## 代码导航

| 文件 | 入口和职责 |
| --- | --- |
| pages/download_home.py | 创建标签和 ChromeCachePanel，挂载到下载页 |
| pages/chrome_cache_panel.py | reload 发现用户目录，_poll_cache 监听变化，_load 后台扫描，_on_update 丢弃过期结果 |
| 同上 | _apply_clips 按来源和视频 ID 分组，_start_thumbs 生成缩略图，extract 预览或保存，remove_row 确认删除 |
| utils/chrome_cache.py | shared 和 Part.payload 读取并核验缓存，scan 汇总完整文件、X 流和 DASH 分段 |
| 同上 | dash_clips 按页面站点归组，_mpd_clips 读取 MPD 清单，_segment_refs 解析分段编号和时间线，分别匹配音轨和视频轨 |
| 同上 | cached_files 和 scan_files 识别完整 MP4、WebM 及 Range 分块，probe_file 探测时长和尺寸 |
| 同上 | stream_clips 解析 X 播放列表，segment_clips 在缺少列表时按时间匹配分片，_align_track 检查缺口和重叠 |
| 同上 | thumbnail 生成预览图，export_clip 导出。初始化段缺失时尝试从样本重建音视频轨道 |
| 同上 | delete_clip 独占打开索引，_delete_verified 复核全部画质，_other_references 检查其他条目的数据流引用 |
| utils/region_recorder.py | find_ffmpeg 和 find_ffprobe 查找外部媒体工具 |
| styles/style_all.py | 面板使用的 theme 和 tk 样式 |
| tests/test_chrome_cache_delete.py、tests/test_chrome_cache_stability.py | 临时缓存、Qt 界面、分片解析、导出和删除测试 |

## 排查顺序

1. 列表为空时，检查所选 Chrome 用户和“仅看 X”，确认缓存目录含 data_1。普通文件还依赖 FFprobe。未写入磁盘、加密或格式不受支持的视频可能无法显示。
2. 显示缺片时，先完整播放再刷新。同一视频只显示最高分辨率，即使低画质已经完整。缺少初始化段时能否还原取决于编码参数。
3. 列表显示后再后台生成缩略图。缩略图或预览过时时，检查扫描结果是否属于当前用户。Clip.media_version 按音视频分别记录分片索引信息，不读取媒体正文。每次扫描生成新的 Clip，生成版本后不要原地改动轨道列表。
4. 已保存的文件移走后，重新扫描会恢复保存按钮。保存位置沿用下载页设置，未设置时使用用户 Downloads 目录。
5. 删除前需退出 Chrome。发现目标视频分片被其他条目引用时中止删除。文件批量删除过程中若系统报错，已删除的文件无法自动回滚。不要用个人缓存做删除测试。

## 回归验证

在项目根目录运行以下命令。检查测试总数、失败、错误和跳过项。

```powershell
python -B -m unittest discover -s tests -p "test_chrome*.py" -v
```

保存和预览会取消当前扫描并立即提交后台任务。保存成功后提示目标路径。Steam 类视频需要已缓存的 MPD 和对应分片，支持 SegmentTemplate，跳过声明内容保护的轨道。

测试包含 6 秒模拟清单和 FFmpeg 生成的 60 秒 DASH 音视频。后者验证列表、缩略图、导出、音视频轨道及其时长。测试未使用用户的真实 Chrome 缓存。
