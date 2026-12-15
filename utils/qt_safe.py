# utils/qt_safe.py
# ---------------------------------------------------------------------------
# Qt 对象生命周期兜底。
#
# 抖音 / B站 / YouTube / 其它视频页会借用同一个媒体卡片布局（见
# pages/page_video.py 的 _borrow_visible_media），某页清空布局时会把别的页
# 仍记在 self._cards 里的控件一起 deleteLater 掉。之后再对这些 Python 包装
# 调用任何方法都会抛：
#   RuntimeError: wrapped C/C++ object of type MediaCard has been deleted
# 这里统一判断对象是否已销毁，避免重复删除和遍历已销毁的控件。
# ---------------------------------------------------------------------------

from __future__ import annotations


def is_alive(obj) -> bool:
    """控件 / QObject 的 C++ 对象是否仍然存在。"""
    if obj is None:
        return False
    try:
        from PyQt5 import sip
        return not sip.isdeleted(obj)
    except Exception:
        # 没有 sip 或对象类型不支持时，按存活处理，交给调用方的 try/except。
        return True


def safe_delete_later(obj) -> bool:
    """对象仍存在时才 deleteLater，已销毁则跳过。"""
    if not is_alive(obj):
        return False
    try:
        obj.deleteLater()
        return True
    except Exception:
        return False


def live(seq) -> list:
    """返回列表里仍然存活的控件，不修改原列表。"""
    return [obj for obj in (seq or []) if is_alive(obj)]


def prune_deleted(seq) -> list:
    """原地移除已销毁的引用（seq 是 list 时直接更新），返回存活列表。"""
    alive = live(seq)
    if isinstance(seq, list):
        seq[:] = alive
    return alive
