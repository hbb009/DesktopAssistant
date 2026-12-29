# pages/page_sub_usage.py
# 订阅用量：积分月池、月付、包年。
# 每条按自己的方向记录：正向 100% 是还剩，反向 100% 是已经用完。
# 卡片和编辑区共用显示方向，切换时保留原始计量数据。

from styles.action_buttons import mark_action
import calendar
from datetime import datetime, timedelta

from PyQt5.QtCore import Qt, QEvent, QTimer, QSize, QRectF, QPoint, pyqtSignal
from PyQt5.QtGui import QPainter, QColor, QFont, QFontMetrics, QPen, QPixmap, QIcon
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QRadioButton, QButtonGroup, QCheckBox, QScrollArea,
    QSizePolicy, QMessageBox, QFrame, QDialog, QComboBox, QFormLayout,
    QStackedLayout,
)

from styles.style_all import (
    PAGE_COLUMN_GAP, PAGE_ROW_GAP,
    apply_medium_button, make_card, restyle_card_frame, restyle_card_title,
    theme, tk,
)
from utils.logger import get_logger

log = get_logger(__name__)



def record_dir(item):
    direction = (item or {}).get("record_dir") or "forward"
    if direction not in ("forward", "reverse"):
        return "forward"
    return direction


def editor_dir(item, fallback="forward"):
    """右边「正向 / 反向」按每条记录记。没单独写过的，用页面缺省。"""
    raw = (item or {}).get("editor_dir")
    if raw in ("forward", "reverse"):
        return raw
    if fallback in ("forward", "reverse"):
        return fallback
    return "forward"


def full_mark(direction):
    """还没开始用时，这一条记录方向上的数字。"""
    return 0 if direction == "reverse" else 100


def as_display(stored, record, display):
    stored = _clamp_pct(stored)
    if record == display:
        return stored
    return 100 - stored


def as_stored(shown, record, display):
    shown = _clamp_pct(shown)
    if record == display:
        return shown
    return 100 - shown


def window_on(item):
    """日重置。缺省开着，只有明确关掉的平台才没有。"""
    return (item or {}).get("window_on") is not False


def _editor_sense(display):
    """右边编辑区的读法：正向是已用，反向是剩余。"""
    return "reverse" if display == "forward" else "forward"


def _usage_word(display):
    return "已用" if display == "forward" else "剩余"


def _parse_dt(text):
    text = (text or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _fmt_dt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def _parse_hhmm(text, fallback=(8, 0)):
    parts = (text or "").strip().replace(".", ":").split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return fallback
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return fallback


def _clamp_pct(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 100
    return max(0, min(100, number))


def next_week_reset(now, weekday, hhmm):
    hour, minute = _parse_hhmm(hhmm)
    weekday = int(weekday) % 7
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    candidate = candidate + timedelta(days=(weekday - candidate.weekday()) % 7)
    if candidate <= now:
        candidate += timedelta(days=7)
    return candidate


def roll_item(item, now):
    """到点回到还没开始用，并把下一次重置推到未来。返回是否改过。"""
    changed = False
    direction = record_dir(item)
    if item.get("record_dir") != direction:
        item["record_dir"] = direction
        changed = True
    full = full_mark(direction)
    if window_on(item):
        try:
            hours = int(item.get("window_hours") or 5)
        except (TypeError, ValueError):
            hours = 5
        hours = max(1, min(720, hours))
        if item.get("window_hours") != hours:
            item["window_hours"] = hours
            changed = True
        reset = _parse_dt(item.get("window_reset"))
        if reset is None:
            base = now.replace(second=0, microsecond=0)
            item["window_reset"] = _fmt_dt(base + timedelta(hours=hours))
            changed = True
        elif now >= reset:
            item["window_remain"] = full
            while now >= reset:
                reset += timedelta(hours=hours)
            item["window_reset"] = _fmt_dt(reset)
            changed = True
    try:
        weekday = int(item.get("week_weekday") or 0) % 7
    except (TypeError, ValueError):
        weekday = 0
    if item.get("week_weekday") != weekday:
        item["week_weekday"] = weekday
        changed = True
    hhmm = "%02d:%02d" % _parse_hhmm(item.get("week_time"))
    if item.get("week_time") != hhmm:
        item["week_time"] = hhmm
        changed = True
    week_reset = _parse_dt(item.get("week_reset"))
    if week_reset is None:
        item["week_reset"] = _fmt_dt(next_week_reset(now, weekday, hhmm))
        changed = True
    elif now >= week_reset:
        item["week_remain"] = full
        item["week_reset"] = _fmt_dt(next_week_reset(now, weekday, hhmm))
        changed = True
    if meter_of(item) == "points":
        preset = _parse_dt(item.get("points_reset"))
        if preset is not None and now >= preset:
            item["points_remain"] = full
            total = _points_total(item)
            if total > 0:
                item["points_left"] = total
            day = _renew_day(item)
            nxt = preset
            guard = 0
            while now >= nxt and guard < 36:
                nxt = _next_month(nxt, day)
                guard += 1
            item["points_reset"] = _fmt_dt(nxt)
            changed = True
    for key in ("window_remain", "week_remain"):
        clamped = _clamp_pct(item.get(key, full))
        if item.get(key) != clamped:
            item[key] = clamped
            changed = True
    return changed


def _read_pair(day_text, hour_text):
    def _num(text):
        try:
            return max(0, int((text or "0").strip() or "0"))
        except ValueError:
            return 0
    return min(_num(day_text), 3660), min(_num(hour_text), 9999)


def _read_span3(day_text, hour_text, minute_text):
    days, hours = _read_pair(day_text, hour_text)
    try:
        minutes = max(0, int((minute_text or "0").strip() or "0"))
    except ValueError:
        minutes = 0
    return days, hours, min(minutes, 9999)


def _split_span(reset, now):
    """把距离拆成整天和剩余小时，按最近的小时取整。不足 1 小时记成 0。"""
    if reset is None:
        return 0, 0
    seconds = int((reset - now).total_seconds())
    if seconds < 1800:
        return 0, 0
    total_hours = (seconds + 1800) // 3600
    if total_hours <= 0:
        return 0, 0
    return divmod(total_hours, 24)


def _span_reset(now, days, hours):
    base = now.replace(second=0, microsecond=0)
    return base + timedelta(days=days, hours=hours)


def _split_span_min(reset, now):
    """日重置、周重置的还剩：整天、小时、分钟，按最近的一分钟取整。"""
    if reset is None:
        return 0, 0, 0
    seconds = int((reset - now).total_seconds())
    if seconds < 30:
        return 0, 0, 0
    total_minutes = (seconds + 30) // 60
    days, rem = divmod(total_minutes, 24 * 60)
    hours, minutes = divmod(rem, 60)
    return days, hours, minutes


def _span_reset_min(now, days, hours, minutes):
    """从现在起算日、时、分。存成整分钟后，读回来仍是这一组数。"""
    days, hours, minutes = int(days), int(hours), int(minutes)
    base = now.replace(second=0, microsecond=0)
    if now.second > 30 or (now.second == 30 and now.microsecond):
        base += timedelta(minutes=1)
    when = base + timedelta(days=days, hours=hours, minutes=minutes)
    total = days * 24 * 60 + hours * 60 + minutes
    target_days, rem = divmod(total, 24 * 60)
    target_hours, target_minutes = divmod(rem, 60)
    target = (target_days, target_hours, target_minutes)
    if _split_span_min(when, now) != target:
        for nudge in (1, -1):
            trial = when + timedelta(minutes=nudge)
            if _split_span_min(trial, now) == target:
                return trial
    return when


def _span_phrase(reset, now):
    seconds = int((reset - now).total_seconds())
    if seconds < 60:
        return "不到1分钟后重置"
    if seconds < 3600:
        return f"{seconds // 60}分钟后重置"
    days, hours = _split_span(reset, now)
    if days <= 0:
        return f"{max(1, seconds // 3600)}小时后重置"
    if hours <= 0:
        return f"{days}天后重置"
    return f"{days}天{hours}小时后重置"


def _next_month(dt, day):
    year = dt.year + (1 if dt.month == 12 else 0)
    month = 1 if dt.month == 12 else dt.month + 1
    last = calendar.monthrange(year, month)[1]
    day = min(max(1, int(day)), last)
    return dt.replace(year=year, month=month, day=day, second=0, microsecond=0)


def _on_month_day(dt, day):
    """把重置日改到这个月的某一天；这一天已经过去就推到下个月。"""
    last = calendar.monthrange(dt.year, dt.month)[1]
    use = min(max(1, int(day)), last)
    moved = dt.replace(day=use, second=0, microsecond=0)
    if moved <= datetime.now():
        moved = _next_month(moved, day)
    return moved


def window_caption(reset, now):
    if reset is None:
        return "未设重置时间"
    clock = reset.strftime("%H:%M")
    if reset.date() == now.date():
        when = f"今天{clock}"
    elif reset.date() == (now.date() + timedelta(days=1)):
        when = f"明天{clock}"
    else:
        when = f"{reset.month}月{reset.day}日{clock}"
    return f"{_span_phrase(reset, now)}・{when}"


def week_caption(reset, now=None):
    if reset is None:
        return "未设重置日"
    when = f"{reset.month}月{reset.day}日 {reset.strftime('%H:%M')}"
    if now is None:
        return f"{when}重置"
    return f"{_span_phrase(reset, now)}・{when}"


def meter_of(item):
    mode = (item or {}).get("meter") or "progress"
    if mode not in ("progress", "points"):
        return "progress"
    return mode


def _points_total(item):
    try:
        value = int((item or {}).get("monthly_points") or 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, value)


def _points_left(item):
    """剩余积分。有 points_left 就用它，否则按还剩百分比从月积分推出来。"""
    raw = (item or {}).get("points_left", None)
    if raw is not None and raw != "":
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            pass
    total = _points_total(item)
    if total <= 0:
        return 0
    direction = record_dir(item)
    shown = as_display(
        (item or {}).get("points_remain", full_mark(direction)),
        direction,
        "forward",
    )
    return max(0, int(round(total * shown / 100.0)))


def _renew_day(item):
    try:
        day = int((item or {}).get("renew_day") or 1)
    except (TypeError, ValueError):
        day = 1
    return min(31, max(1, day))


def _points_due(item, now):
    """积分下一次重置的日期。有 points_reset 就用它，没有就用每月重置日。"""
    preset = _parse_dt((item or {}).get("points_reset"))
    if preset is not None:
        if preset.date() >= now.date():
            return preset
        day = preset.day
        nxt = preset
        guard = 0
        while nxt.date() < now.date() and guard < 36:
            nxt = _next_month(nxt, day)
            guard += 1
        return nxt
    day = _renew_day(item)
    last = calendar.monthrange(now.year, now.month)[1]
    use = min(max(1, day), last)
    candidate = now.replace(day=use, hour=0, minute=0, second=0, microsecond=0)
    if candidate.date() < now.date():
        candidate = _next_month(candidate, day)
    return candidate


def _points_pace_parts(item, now):
    """积分第三行只留剩余积分。建议按距重置的天数摊，当天按 1 天算，放到第四行。"""
    total = _points_total(item)
    left = _points_left(item)
    if total <= 0 and left <= 0:
        return "未设", ""
    due = _points_due(item, now)
    days = (due.date() - now.date()).days
    if days < 1:
        days = 1
    pace = int(left / days + 0.5)
    return f"剩余 {left} 积分", f"建议 {pace}/天"


def _due_hex(days, span):
    """离重置越近越红。按这段周期的三分之二、三分之一分档，和色条同一套。"""
    if span <= 0:
        span = 1
    ratio = int(round(100.0 * max(0, days) / float(span)))
    return _state_color(ratio).name()


def _points_due_line(item, now):
    """第四行右侧：哪一天重置，还剩几个整天。当天是 0 天。"""
    due = _points_due(item, now)
    days = (due.date() - now.date()).days
    return f"{due.month}月{due.day}日重置・还剩{days}天"


def blank_item(name, kind):
    return {
        "id": datetime.now().strftime("%Y%m%d%H%M%S%f"),
        "name": name,
        "kind": kind,
        "meter": "progress",
        "monthly_points": 0,
        "renew_day": 1,
        "expire": "",
        "record_dir": "forward",
        "points_remain": 100,
        "window_hours": 5,
        "window_reset": "",
        "window_remain": 100,
        "week_weekday": 0,
        "week_time": "08:00",
        "week_reset": "",
        "week_remain": 100,
    }


_CARD_COLS = 3
_RING = 92  # 百分比和名字都放在环里，所以比资源监控的环再大一圈
_EDIT_H = 29  # 与 kind=medium「添加」一致：内容 27px，加上下 1px 边框


def _progress_edit_qss(color=None):
    return (
        "QLineEdit{background:%s;color:%s;border:1px solid %s;"
        "border-radius:6px;padding:4px 2px;font-size:13px;"
        "selection-background-color:%s;}QLineEdit:focus{border-color:%s;}"
        % (tk("input_bg"), color or tk("text"), tk("border_2"), tk("sel_bg"), tk("accent"))
    )


_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _compose_month_day(month, day, hour, minute, existing, now):
    """月、日两个框合成重置日。同一天不改年份；改了就取下一次还没到的那天。"""
    if not (1 <= month <= 12 and 1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    if (
        existing is not None
        and existing.month == month
        and existing.day == day
        and existing.hour == hour
        and existing.minute == minute
    ):
        return existing.replace(second=0, microsecond=0)
    for year in (now.year, now.year + 1, now.year + 2):
        last = calendar.monthrange(year, month)[1]
        if day > last:
            continue
        candidate = datetime(year, month, day, hour, minute)
        if candidate > now:
            return candidate
    return None


def _card_colors():
    dark = theme.is_dark
    return {
        "card": tk("panel"),
        "card_on": "#29394A" if dark else "#EFF6EF",
        "line": tk("border"),
        "line_on": tk("accent"),
        "title": tk("text_strong"),
        "text": tk("text"),
        "muted": tk("text_mut"),
        "direction": "#91C4FA" if dark else "#32629A",
        "err": tk("err"),
    }


def _break_at_dot(text):
    """按间隔号换行。「12月23日」留在同一行，不从月和日中间断开。"""
    raw = (text or "").replace("・", "·").replace("•", "·")
    parts = [part.strip() for part in raw.split("·")]
    return "\n".join(part for part in parts if part)


def _state_color(value):
    value = _clamp_pct(value)
    try:
        dark = bool(theme.is_dark)
    except Exception:
        dark = True
    if value >= 67:
        return QColor("#6AC6AE" if dark else "#28765F")
    if value >= 34:
        return QColor("#E6B775" if dark else "#996016")
    return QColor("#EE9395" if dark else "#B7484E")


class _DragPreview(QWidget):
    """半透明拖拽影：跟鼠标走。原卡留在原位。"""

    def __init__(self, pixmap, parent=None):
        super().__init__(parent)
        self._pm = QPixmap(pixmap)
        self.setFixedSize(max(1, self._pm.width()), max(1, self._pm.height()))
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setOpacity(0.55)
        painter.drawPixmap(0, 0, self._pm)
        painter.end()


class _DropGuide(QWidget):
    """拖拽插入点：横向虚线，落在两条记录之间或最上/最下。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(12)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            dark = bool(theme.is_dark)
        except Exception:
            dark = True
        color = QColor("#ffffff") if dark else QColor("#334155")
        pen = QPen(color, 2, Qt.CustomDashLine)
        pen.setDashPattern([3, 3])
        pen.setCapStyle(Qt.FlatCap)
        painter.setPen(pen)
        if self.height() > self.width():
            x = self.width() // 2
            painter.drawLine(x, 6, x, max(6, self.height() - 6))
        else:
            y = self.height() // 2
            painter.drawLine(6, y, max(6, self.width() - 6), y)
        painter.end()


class _RemainBar(QWidget):
    """圆形用量，画法和系统总览的资源环一致。圆心是百分比，只显示，不改数值。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._remaining = self._value = 100
        self._caption = ""
        self.setFixedSize(_RING, _RING)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        try:
            theme.changed.connect(self.update)
        except Exception:
            pass

    def value(self):
        return self._value

    def setValue(self, value, remaining=None):
        value = _clamp_pct(value)
        remaining = value if remaining is None else _clamp_pct(remaining)
        if (value, remaining) != (self._value, self._remaining):
            self._value, self._remaining = value, remaining
            self.update()

    def setCaption(self, text):
        text = text or ""
        if text != self._caption:
            self._caption = text
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        try:
            dark = bool(theme.is_dark)
        except Exception:
            dark = True
        color = _state_color(self._remaining)
        # 线宽 6，内缩 7。用 QRectF，避免浮点尺寸撞上整型重载。
        rect = QRectF(7, 7, self.width() - 14, self.height() - 14)
        track = QColor(color)
        track.setAlpha(49 if dark else 35)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(track, 6))
        painter.drawEllipse(rect)
        if self._value >= 100:
            painter.setPen(QPen(color, 6))
            painter.drawEllipse(rect)
        elif self._value > 0:
            painter.setPen(QPen(color, 6, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(rect, 90 * 16, -round(self._value * 57.6))
        self._paint_center(painter)
        painter.end()

    def _paint_center(self, painter):
        """百分比在上，名字在下，都在环心里。"""
        ink = _card_colors()
        percent = f"{self._value}%"
        num_font = QFont("Segoe UI")
        num_font.setPixelSize(18)
        num_font.setWeight(QFont.DemiBold)
        num_fm = QFontMetrics(num_font)
        caption = self._caption
        if not caption:
            painter.setFont(num_font)
            painter.setPen(QColor(ink["text"]))
            painter.drawText(QRectF(self.rect()), Qt.AlignCenter, percent)
            return
        cap_font = QFont(self.font())
        cap_font.setPixelSize(12)
        cap_fm = QFontMetrics(cap_font)
        gap = 2
        block = num_fm.height() + gap + cap_fm.height()
        top = (self.height() - block) / 2.0
        painter.setFont(num_font)
        painter.setPen(QColor(ink["text"]))
        painter.drawText(
            QRectF(4, top, self.width() - 8, num_fm.height()),
            Qt.AlignHCenter | Qt.AlignVCenter,
            percent,
        )
        painter.setFont(cap_font)
        painter.setPen(QColor(ink["muted"]))
        painter.drawText(
            QRectF(4, top + num_fm.height() + gap, self.width() - 8, cap_fm.height()),
            Qt.AlignHCenter | Qt.AlignVCenter,
            caption,
        )


def _edit_button(text):
    """和「添加」同一套中按钮，高度对齐。"""
    btn = apply_medium_button(QPushButton(text))
    btn.setFocusPolicy(Qt.NoFocus)
    btn.setFixedHeight(_EDIT_H)
    return btn


def _edit_field(width, placeholder=""):
    edit = QLineEdit()
    edit.setObjectName("CalcInput")
    edit.setFixedHeight(_EDIT_H)
    edit.setFixedWidth(width)
    edit.setAlignment(Qt.AlignCenter)
    if placeholder:
        edit.setPlaceholderText(placeholder)
    return edit


def _set_direction_icon(button, used):
    current, target = ("已用", "剩余") if used else ("剩余", "已用")
    tip = f"当前显示{current}，点击切换为{target}"
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    # 向上累计已用，向下表示余额递减。
    icon = QPixmap(36, 36)
    icon.setDevicePixelRatio(2)
    icon.fill(Qt.transparent)
    painter = QPainter(icon)
    painter.setRenderHint(QPainter.Antialiasing)
    color = _card_colors()["direction"] if used else _state_color(100).name()
    painter.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawEllipse(QRectF(1.5, 1.5, 15, 15))
    if not used:
        painter.translate(0, 18)
        painter.scale(1, -1)
    painter.drawLine(9, 13, 9, 5)
    painter.drawPolyline(QPoint(6, 8), QPoint(9, 5), QPoint(12, 8))
    painter.end()
    button.setIcon(QIcon(icon))
    return color



class _CardTitle(QLabel):
    """完整名称用于提示，绘制时按可用宽度省略。"""
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QColor(tk("text_strong")))
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, text)


class _RecordRow(QFrame):
    """单条订阅。外观对齐语音录入的转写记录卡。按住卡片可拖动排序。"""

    direction_requested = pyqtSignal(object)
    remove_requested = pyqtSignal(object)
    picked = pyqtSignal(object)
    reorder_started = pyqtSignal(object, QPoint)
    reorder_moved = pyqtSignal(object, QPoint)
    reorder_finished = pyqtSignal(object)

    def __init__(self, item, parent=None, display_dir="forward"):
        super().__init__(parent)
        self.item = item
        self.display_dir = display_dir if display_dir in ("forward", "reverse") else "forward"
        self._selected = False
        self._press_gpos = None
        self._dragging = False
        self.setObjectName("SubUsageCard")
        self.setFrameShape(QFrame.NoFrame)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.OpenHandCursor)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self._apply_selected_style()
        try:
            theme.changed.connect(self._apply_selected_style)
        except Exception:
            pass

        form = QVBoxLayout(self)
        form.setContentsMargins(8, 8, 8, 8)
        form.setSpacing(4)
        self.lbl_title = _CardTitle()
        self.lbl_title.setObjectName("SubTitle")
        self.lbl_title.setTextFormat(Qt.PlainText)
        self.lbl_title.setFixedHeight(22)
        self.lbl_title.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.lbl_title.setMinimumWidth(0)
        self.lbl_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.btn_direction = QPushButton()
        self.btn_direction.setObjectName("SubDirection")
        self.btn_direction.setFixedSize(24, 22)
        self.btn_direction.setIconSize(QSize(18, 18))
        self.btn_direction.setCursor(Qt.PointingHandCursor)
        self.btn_direction.setFocusPolicy(Qt.NoFocus)
        self.btn_direction.clicked.connect(lambda: self.direction_requested.emit(self))
        self.btn_del = QPushButton("×")
        self.btn_del.setObjectName("SubDel")
        self.btn_del.setCursor(Qt.PointingHandCursor)
        self.btn_del.setFocusPolicy(Qt.NoFocus)
        self.btn_del.setFixedSize(22, 22)
        self.bar_window = _RemainBar()
        self.lbl_window = self._wrap_note()
        self.bar_week = _RemainBar()
        self.lbl_now = QLabel("剩余", self)
        self.lbl_now.hide()
        self.lbl_span = QLabel("本周", self)
        self.lbl_span.hide()
        self.lbl_month_value = QLabel()
        self.lbl_month_value.setObjectName("SubTotal")
        self.lbl_month_value.setAlignment(Qt.AlignCenter)
        self.lbl_month_value.setTextFormat(Qt.RichText)
        self.lbl_month_value.setFixedHeight(24)
        self.lbl_month_value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.lbl_week = self._wrap_note()
        self.lbl_suggest = self._wrap_note()
        self.lbl_suggest.hide()
        form.addWidget(self._title_line())
        form.addWidget(self._rings_line())
        form.addWidget(self._note_line(self.lbl_window, self.lbl_suggest, self.lbl_week))
        for lab in (
            self.lbl_title, self.lbl_window, self.lbl_week,
            self.lbl_month_value, self.lbl_suggest, self.lbl_now, self.lbl_span,
        ):
            lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self.btn_del.clicked.connect(lambda: self.remove_requested.emit(self))
        self._arm_drag()
        self.sync_from_item()

    def _paint_direction(self):
        if not hasattr(self, "btn_direction"):
            return
        used = editor_dir(self.item, self.display_dir) == "forward"
        _set_direction_icon(self.btn_direction, used)

    def _arm_drag(self):
        """方向和删除单独点。圆环不接收鼠标，按住卡片其它地方拖动排序。"""
        self.installEventFilter(self)
        skip = {self.btn_del, self.btn_direction}
        for child in self.findChildren(QWidget):
            if child in skip:
                continue
            child.installEventFilter(self)

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press_gpos = event.globalPos()
            self._dragging = False
            return False
        if (
            et == QEvent.MouseMove
            and self._press_gpos is not None
            and (event.buttons() & Qt.LeftButton)
        ):
            if not self._dragging:
                dist = QApplication.startDragDistance()
                delta = (event.globalPos() - self._press_gpos).manhattanLength()
                if delta < dist:
                    return False
                self._dragging = True
                self.setCursor(Qt.ClosedHandCursor)
                self.reorder_started.emit(self, event.globalPos())
            self.reorder_moved.emit(self, event.globalPos())
            return True
        if et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            was = self._dragging
            self._press_gpos = None
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            if was:
                self.reorder_finished.emit(self)
                return True
            return False
        return False

    def _wrap_note(self):
        """说明只在「·」处换行，不把日期从中间拆开。"""
        label = QLabel()
        label.setObjectName("SubHint")
        label.setWordWrap(False)
        label.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        return label

    def _title_line(self):
        row = QHBoxLayout()
        row.setSpacing(4)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.lbl_title, 1, Qt.AlignTop)
        row.addWidget(self.btn_direction, 0, Qt.AlignTop)
        row.addWidget(self.btn_del, 0, Qt.AlignTop)
        host = QWidget()
        host.setObjectName("SubLine")
        host.setAttribute(Qt.WA_StyledBackground, True)
        host.setLayout(row)
        return host

    def _rings_line(self):
        host = QWidget()
        host.setObjectName("SubLine")
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 4, 0, 2)
        col.setSpacing(8)
        col.addWidget(self.bar_window, 0, Qt.AlignHCenter)
        col.addWidget(self.bar_week, 0, Qt.AlignHCenter)
        col.addWidget(self.lbl_month_value)
        host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return host

    def _note_line(self, *labels):
        """说明上下排开，放不下就换行。"""
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        host = QWidget()
        host.setObjectName("SubLine")
        host.setAttribute(Qt.WA_StyledBackground, True)
        for label in labels:
            col.addWidget(label)
        host.setLayout(col)
        return host

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.picked.emit(self)
            event.accept()
            return
        super().mousePressEvent(event)

    def set_selected(self, on):
        if self._selected != bool(on):
            self._selected = bool(on)
            self.update()

    def paintEvent(self, event):
        # 选中时只重绘底色和描边，不触发子控件重新排版。
        ink = _card_colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(ink["card_on" if self._selected else "card"]))
        painter.setPen(QPen(QColor(ink["line_on" if self._selected else "line"]), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 12, 12)
        painter.end()

    def _apply_selected_style(self, *_args):
        ink = _card_colors()
        self.setStyleSheet(
            "#SubUsageCard{background:transparent;border:1px solid transparent;}"
            "QPushButton#SubDirection{background:transparent;border:none;padding:0;border-radius:5px;}"
            f"QPushButton#SubDirection:hover{{background:{tk('border_soft')};}}"
            f"#SubLine{{background:transparent;border:none;}}"
            f"QLabel#SubTitle{{background:transparent;color:{ink['title']};"
            f"font-size:13px;font-weight:700;border:none;}}"
            f"QLabel#SubMeter{{background:transparent;color:{ink['text']};"
            f"font-size:12px;border:none;}}"
            f"QLabel#SubHint{{background:transparent;color:{ink['muted']};"
            f"font-size:12px;border:none;}}"
            f"QPushButton#SubDel{{background:transparent;color:{ink['muted']};"
            f"border:none;border-radius:5px;padding:0;font-size:12px;}}"
            f"QPushButton#SubDel:hover{{color:{ink['err']};}}"
        )
        self._paint_direction()
        self._paint_due_line(datetime.now())
        self._paint_points_emphasis(ink["text"], ink["muted"])
        if hasattr(self, "lbl_window"):
            self._size_notes()

    def _paint_meter(self, bar, key):
        direction = record_dir(self.item)
        stored = _clamp_pct(self.item.get(key, full_mark(direction)))
        remaining = as_display(stored, direction, "forward")
        if key == "points_remain" and _points_total(self.item) > 0:
            remaining = _clamp_pct(round(_points_left(self.item) * 100 / _points_total(self.item)))
        used = editor_dir(self.item, self.display_dir) == "forward"
        bar.setValue(100 - remaining if used else remaining, remaining)

    def sync_from_item(self):
        now = datetime.now()
        roll_item(self.item, now)
        title = (self.item.get("name") or "").strip() or "未命名"
        self.lbl_title.setText(" ".join(title.splitlines()))
        self.lbl_title.parentWidget().setToolTip(title)
        points = meter_of(self.item) == "points"
        now_name = _usage_word(editor_dir(self.item, self.display_dir))
        self.lbl_now.setText(now_name)
        self.bar_window.setCaption(now_name)
        self.lbl_span.setText("总分" if points else "本周")
        self.bar_week.setCaption("本周" + now_name)
        self.bar_week.setVisible(not points)
        self.lbl_month_value.setVisible(points)
        if points:
            self._paint_meter(self.bar_window, "points_remain")
        else:
            if window_on(self.item):
                self._paint_meter(self.bar_window, "window_remain")
            else:
                # 日重置关掉时，当前这条只显示空环和 0，不改已存的数。
                self.bar_window.setValue(0)
            self._paint_meter(self.bar_week, "week_remain")
        self.refresh_captions(now)
        self._apply_selected_style()

    def refresh_captions(self, now):
        if meter_of(self.item) == "points":
            left, suggest = _points_pace_parts(self.item, now)
            self._show_label(self.lbl_window, left)
            self._show_label(self.lbl_suggest, suggest)
            self.lbl_suggest.setVisible(bool(suggest))
            self._show_label(self.lbl_week, _points_due_line(self.item, now))
            self._paint_due_line(now)
            return
        self.lbl_suggest.hide()
        if not window_on(self.item):
            self._show_label(self.lbl_window, "无单日重置")
        else:
            self._show_label(
                self.lbl_window,
                window_caption(_parse_dt(self.item.get("window_reset")), now),
            )
        self._show_label(self.lbl_week, week_caption(_parse_dt(self.item.get("week_reset")), now))
        self._paint_due_line(now)

    def _show_label(self, label, text):
        label.setText(_break_at_dot(text))

    def _size_notes(self):
        # 进度卡的两个重置说明各留两行，关闭日重置也不改变卡高。
        points = meter_of(self.item) == "points"
        for label in (self.lbl_window, self.lbl_suggest, self.lbl_week):
            label.ensurePolished()
            fm = label.fontMetrics()
            lines = 2 if label is self.lbl_week or not points else 1
            label.setFixedHeight(lines * max(fm.height(), fm.lineSpacing()))
            label.setAlignment(Qt.AlignCenter)

    def _paint_due_line(self, now):
        """重置说明：离重置还早是绿，过了三分之一是黄，过了三分之二是红。"""
        label = getattr(self, "lbl_week", None)
        if label is None:
            return
        if meter_of(self.item) == "points":
            due = _points_due(self.item, now)
            color = _due_hex((due.date() - now.date()).days, 30)
        else:
            reset = _parse_dt(self.item.get("week_reset"))
            if reset is None:
                try:
                    color = tk("text_mut")
                except Exception:
                    color = "#94a3b8"
            else:
                color = _due_hex((reset.date() - now.date()).days, 7)
        label.setStyleSheet(
            "QLabel#SubHint{background:transparent;color:%s;font-size:12px;border:none;}"
            % color
        )

    def _paint_points_emphasis(self, text, muted):
        """积分第三行用正文色。总分和数字用次要色。进度恢复卡片原样。"""
        window = getattr(self, "lbl_window", None)
        span = getattr(self, "lbl_span", None)
        month = getattr(self, "lbl_month_value", None)
        if window is None or span is None or month is None:
            return
        if meter_of(getattr(self, "item", None) or {}) == "points":
            window.setStyleSheet(
                "QLabel#SubHint{background:transparent;color:%s;"
                "font-size:12px;border:none;}" % text
            )
            self._paint_total_face(text, muted)
            return
        window.setStyleSheet("")
        month.setText("")

    def _paint_total_face(self, text, muted):
        total = _points_total(self.item)
        shown = str(total) if total else "未设"
        self.lbl_month_value.setText(
            f"<span style='font-size:12px;color:{muted}'>总分</span> "
            f"<span style='font-size:15px;font-weight:600;color:{text}'>{shown}</span>"
        )


class PageSubUsage(QWidget):
    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        hint = super().sizeHint()
        if not hint.isValid() or hint.height() <= 0:
            return QSize(0, 0)
        if hint.height() > 700:
            return QSize(hint.width(), 700)
        return hint

    def showEvent(self, event):
        super().showEvent(event)
        self._match_reset_label_width()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._cards = []
        self._current = None
        self._loading = False
        self._filling = False
        self._dirty_cb = None
        self._display = "forward"
        self._display_default = "forward"
        self._drag_card = None
        self._drag_preview = None
        self._drag_guide = None
        self._drag_grab = None
        self._drag_insert = None
        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(PAGE_COLUMN_GAP)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._scroll.setAttribute(Qt.WA_StyledBackground, True)
        self._scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollArea > QWidget > QWidget{background:transparent;}"
        )
        try:
            self._scroll.viewport().setAutoFillBackground(False)
            self._scroll.viewport().setStyleSheet("background:transparent;")
        except Exception:
            pass
        self._host = QWidget()
        self._host.setObjectName("SubUsageHost")
        self._host.setAttribute(Qt.WA_StyledBackground, True)
        self._host.setMinimumWidth(0)
        self._host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._host.setStyleSheet("#SubUsageHost{background:transparent;border:none;}")
        self._list = QHBoxLayout(self._host)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(PAGE_ROW_GAP)
        self._columns = []
        for _col in range(_CARD_COLS):
            column = QWidget()
            column.setObjectName("SubLine")
            column.setAttribute(Qt.WA_StyledBackground, True)
            column.setMinimumWidth(0)
            column.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            lay = QVBoxLayout(column)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(PAGE_ROW_GAP)
            lay.addStretch(1)
            self._columns.append(lay)
            self._list.addWidget(column, 1)
        self._scroll.setWidget(self._host)
        self._usage_panel = make_card("UsageSummary", borderless=True)
        self._usage_panel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        summary = QVBoxLayout(self._usage_panel)
        summary.setContentsMargins(0, 0, 0, 0)
        self._usage_count = QLabel()
        self._usage_count.setProperty("role", "card-title")
        restyle_card_title(self._usage_count)
        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(self._usage_count, 1)
        self.btn_add = _edit_button("新建")
        self.btn_modify = _edit_button("修改")
        self.btn_modify.setEnabled(False)
        self.btn_add.clicked.connect(lambda: self._edit_subscription())
        mark_action(self.btn_modify)
        self.btn_modify.clicked.connect(lambda: self._edit_subscription(self._current))
        header.addWidget(self.btn_add)
        header.addWidget(self.btn_modify)
        summary.addLayout(header)
        self._empty_usage = QLabel("还没有订阅，点击上方「新建」添加平台")
        self._empty_usage.setAlignment(Qt.AlignCenter)
        self._empty_usage.setProperty("typo", "muted")
        summary.addWidget(self._empty_usage, 1)
        summary.addWidget(self._scroll, 1)
        root.addWidget(self._usage_panel, 7)
        self._update_usage_summary()

        self._editor = make_card("SubUsageEditor")
        # 不让首次显示的隐藏表单重新计算左右栏的宽度比例。
        self._editor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._editor.setMinimumWidth(226)
        side = QVBoxLayout(self._editor)
        side.setContentsMargins(12, 10, 12, 12)
        side.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self._editor_title = QLabel("用量")
        self._editor_title.setProperty("role", "card-title")
        restyle_card_title(self._editor_title)
        self.btn_display = QPushButton("已用")
        self.btn_display.setFocusPolicy(Qt.NoFocus)
        self.btn_display.setCursor(Qt.PointingHandCursor)
        self.btn_display.setFixedHeight(_EDIT_H)
        self.btn_display.setFixedWidth(78)
        self.btn_display.setIconSize(QSize(18, 18))
        self.btn_display.clicked.connect(lambda _checked=False: self._toggle_display())
        head.addWidget(self._editor_title, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self.btn_display, 0, Qt.AlignVCenter)
        side.addLayout(head)

        self._empty = QLabel("请先新建或选择左侧订阅")
        self._empty.setObjectName("ResultHint")
        self._empty.setWordWrap(True)
        side.addWidget(self._empty)

        def _form_label(text):
            lab = QLabel(text)
            lab.setObjectName("SubFormLab")
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lab.setContentsMargins(0, 0, 0, 0)
            self._form_labs.append(lab)
            return lab

        def _value_row(widgets):
            row = QHBoxLayout()
            row.setSpacing(6)
            row.setContentsMargins(0, 0, 0, 0)
            for widget, stretch in widgets:
                row.addWidget(widget, stretch, Qt.AlignVCenter)
            if not any(stretch for _widget, stretch in widgets):
                row.addStretch(1)
            return row

        def _sep():
            line = QFrame()
            line.setObjectName("SubUsageSep")
            line.setFixedHeight(1)
            line.setAttribute(Qt.WA_StyledBackground, True)
            self._seps.append(line)
            return line

        self._form_labs = []
        self._seps = []
        self.platform_name = _CardTitle()
        self.platform_name.setTextFormat(Qt.PlainText)
        self.platform_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.platform_name.setMinimumHeight(_EDIT_H)
        self.chk_window = QCheckBox("日重置")
        self.chk_window.setChecked(True)
        self.chk_window.setCursor(Qt.PointingHandCursor)
        self.chk_window.setMinimumWidth(0)
        self.chk_window.setStyleSheet("background:transparent;font-size:12px;")
        self.chk_window.toggled.connect(self._editor_window_on)
        self._meter_group = QButtonGroup(self)
        self._meter_radios = {}
        for key, text in (("progress", "进度"), ("points", "积分")):
            radio = QRadioButton(text)
            radio.setStyleSheet("background: transparent;")
            radio.setCursor(Qt.PointingHandCursor)
            self._meter_radios[key] = radio
            self._meter_group.addButton(radio)
        self._meter_radios["progress"].setChecked(True)
        self._meter_group.buttonClicked.connect(self._on_meter_radio)

        self.edit_window_pct = _edit_field(64, "100")
        self.edit_win_days = _edit_field(40, "0")
        self.edit_win_span = _edit_field(40, "0")
        self.edit_win_min = _edit_field(40, "0")
        self.edit_win_month = _edit_field(40, "10")
        self.edit_win_dom = _edit_field(40, "27")
        self.lbl_win_day = QLabel("周一")
        self.lbl_win_day.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_win_day.setFixedHeight(_EDIT_H)
        self.lbl_win_day.setFocusPolicy(Qt.NoFocus)
        self.edit_win_hour = _edit_field(40, "8")
        self.edit_win_clock_min = _edit_field(40, "0")
        self._win_colon = QLabel(":")
        self._win_colon.setAlignment(Qt.AlignCenter)
        self._win_colon.setFixedHeight(_EDIT_H)
        self.edit_week_pct = _edit_field(64, "100")
        self.lbl_week_day = QLabel("周一")
        self.lbl_week_day.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_week_day.setFixedHeight(_EDIT_H)
        self.lbl_week_day.setFocusPolicy(Qt.NoFocus)
        self.edit_week_hour = _edit_field(40, "8")
        self.edit_week_min = _edit_field(40, "0")
        self._week_colon = QLabel(":")
        self._week_colon.setAlignment(Qt.AlignCenter)
        self._week_colon.setFixedHeight(_EDIT_H)
        self.edit_week_days = _edit_field(40, "0")
        self.edit_week_span = _edit_field(40, "0")
        self.edit_week_span_min = _edit_field(40, "0")
        self.edit_week_month = _edit_field(40, "10")
        self.edit_week_dom = _edit_field(40, "27")
        self.edit_points = _edit_field(88, "0")
        self.edit_monthly = _edit_field(88, "30000")
        self.edit_renew = _edit_field(48, "1")
        self.edit_pts_days = _edit_field(44, "0")
        self.edit_pts_span = _edit_field(44, "0")
        self._pct_unit = QLabel("%")
        self._week_unit = QLabel("%")
        self._day_unit = QLabel("日")
        self._win_day_unit = QLabel("天")
        self._win_span_unit = QLabel("小时")
        self._win_min_unit = QLabel("分钟")
        self._win_month_unit = QLabel("月")
        self._win_dom_unit = QLabel("日")
        self._week_day_unit = QLabel("天")
        self._week_span_unit = QLabel("小时")
        self._week_span_min_unit = QLabel("分钟")
        self._week_month_unit = QLabel("月")
        self._week_dom_unit = QLabel("日")
        for lab in (
            self._week_day_unit, self._week_month_unit, self._week_colon,
            self._win_day_unit, self._win_month_unit, self._win_colon,
        ):
            lab.setFixedWidth(24)
            lab.setFixedHeight(_EDIT_H)
            lab.setAlignment(Qt.AlignCenter)
        for lab in (
            self._week_span_unit, self._week_span_min_unit, self._week_dom_unit,
            self._win_span_unit, self._win_min_unit, self._win_dom_unit,
        ):
            lab.setFixedWidth(32)
            lab.setFixedHeight(_EDIT_H)
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._pts_day_unit = QLabel("天")
        self._pts_span_unit = QLabel("小时")

        self._form = QWidget()
        self._form.setObjectName("SubUsageForm")
        self._form.setAttribute(Qt.WA_StyledBackground, True)
        self._form.setStyleSheet("#SubUsageForm{background:transparent;border:none;}")
        form_lay = QVBoxLayout(self._form)
        form_lay.setContentsMargins(0, 0, 0, 0)
        form_lay.setSpacing(0)
        top = QWidget()
        top.setObjectName("SubUsageForm")
        grid = QGridLayout(top)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)

        def _place(row, label, widgets):
            grid.addWidget(_form_label(label), row, 0, Qt.AlignLeft | Qt.AlignVCenter)
            grid.addLayout(_value_row(widgets), row, 1)

        _place(0, "平台", [(self.platform_name, 1)])
        radio_row = QHBoxLayout()
        radio_row.setSpacing(4)
        radio_row.setContentsMargins(0, 0, 0, 0)
        radio_row.addWidget(self._meter_radios["progress"])
        radio_row.addWidget(self._meter_radios["points"])
        radio_row.addStretch(1)
        grid.addWidget(_form_label("方式"), 1, 0, Qt.AlignLeft | Qt.AlignVCenter)
        grid.addLayout(radio_row, 1, 1)

        self._progress_box = QWidget()
        self._progress_box.setObjectName("SubUsageForm")
        progress_grid = QGridLayout(self._progress_box)
        progress_grid.setContentsMargins(0, 8, 0, 0)
        progress_grid.setHorizontalSpacing(8)
        progress_grid.setVerticalSpacing(6)
        progress_grid.setColumnStretch(1, 1)

        def _place_in(target, row, label, widgets):
            lab = _form_label(label)
            target.addWidget(lab, row, 0, Qt.AlignLeft | Qt.AlignVCenter)
            target.addLayout(_value_row(widgets), row, 1)
            return lab

        def _span_grid(host=None):
            grid = QGridLayout(host) if host is not None else QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(6)
            grid.setVerticalSpacing(6)
            grid.setColumnStretch(5, 1)
            return grid

        self._lab_current = _form_label("已用")
        day_head = QHBoxLayout()
        day_head.setSpacing(6)
        day_head.setContentsMargins(0, 0, 0, 0)
        day_head.addWidget(self.chk_window, 0, Qt.AlignVCenter)
        day_head.addStretch(1)
        day_head.addWidget(self._lab_current, 0, Qt.AlignVCenter)
        day_head.addWidget(self.edit_window_pct, 0, Qt.AlignVCenter)
        day_head.addWidget(self._pct_unit, 0, Qt.AlignVCenter)
        progress_grid.addLayout(day_head, 0, 0, 1, 2)

        self._window_box = QWidget()
        self._window_box.setObjectName("SubUsageForm")
        self._window_box.setAttribute(Qt.WA_StyledBackground, True)
        self._window_box.setStyleSheet("#SubUsageForm{background:transparent;border:none;}")
        day_rows = _span_grid(self._window_box)
        self._lab_day_remain = _form_label("还剩")
        day_rows.addWidget(self._lab_day_remain, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
        day_rows.addWidget(self.edit_win_days, 0, 1)
        day_rows.addWidget(self._win_day_unit, 0, 2, Qt.AlignCenter)
        day_rows.addWidget(self.edit_win_span, 1, 1)
        day_rows.addWidget(self._win_span_unit, 1, 2, Qt.AlignLeft | Qt.AlignVCenter)
        day_rows.addWidget(self.edit_win_min, 1, 3)
        day_rows.addWidget(self._win_min_unit, 1, 4, Qt.AlignLeft | Qt.AlignVCenter)
        self._lab_day_date = _form_label("日期")
        day_rows.addWidget(self._lab_day_date, 2, 0, Qt.AlignLeft | Qt.AlignVCenter)
        day_rows.addWidget(self.edit_win_month, 2, 1)
        day_rows.addWidget(self._win_month_unit, 2, 2, Qt.AlignCenter)
        day_rows.addWidget(self.edit_win_dom, 2, 3)
        day_rows.addWidget(self._win_dom_unit, 2, 4, Qt.AlignLeft | Qt.AlignVCenter)
        day_rows.addWidget(self.lbl_win_day, 3, 0, Qt.AlignLeft | Qt.AlignVCenter)
        day_rows.addWidget(self.edit_win_hour, 3, 1)
        day_rows.addWidget(self._win_colon, 3, 2, Qt.AlignCenter)
        day_rows.addWidget(self.edit_win_clock_min, 3, 3)
        progress_grid.addWidget(self._window_box, 1, 0, 1, 2)
        progress_grid.addWidget(_sep(), 2, 0, 1, 2)
        self._lab_week = _form_label("已用")
        self._lab_week_reset = _form_label("周重置")
        week_head = QHBoxLayout()
        week_head.setSpacing(6)
        week_head.setContentsMargins(0, 0, 0, 0)
        week_head.addWidget(self._lab_week_reset, 0, Qt.AlignVCenter)
        week_head.addStretch(1)
        week_head.addWidget(self._lab_week, 0, Qt.AlignVCenter)
        week_head.addWidget(self.edit_week_pct, 0, Qt.AlignVCenter)
        week_head.addWidget(self._week_unit, 0, Qt.AlignVCenter)
        progress_grid.addLayout(week_head, 3, 0, 1, 2)

        week_rows = _span_grid()
        self._lab_week_remain = _form_label("还剩")
        self._lab_week_date = _form_label("日期")
        week_rows.addWidget(self._lab_week_remain, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
        week_rows.addWidget(self.edit_week_days, 0, 1)
        week_rows.addWidget(self._week_day_unit, 0, 2, Qt.AlignCenter)
        week_rows.addWidget(self.edit_week_span, 1, 1)
        week_rows.addWidget(self._week_span_unit, 1, 2, Qt.AlignLeft | Qt.AlignVCenter)
        week_rows.addWidget(self.edit_week_span_min, 1, 3)
        week_rows.addWidget(self._week_span_min_unit, 1, 4, Qt.AlignLeft | Qt.AlignVCenter)
        week_rows.addWidget(self._lab_week_date, 2, 0, Qt.AlignLeft | Qt.AlignVCenter)
        week_rows.addWidget(self.edit_week_month, 2, 1)
        week_rows.addWidget(self._week_month_unit, 2, 2, Qt.AlignCenter)
        week_rows.addWidget(self.edit_week_dom, 2, 3)
        week_rows.addWidget(self._week_dom_unit, 2, 4, Qt.AlignLeft | Qt.AlignVCenter)
        week_rows.addWidget(self.lbl_week_day, 3, 0, Qt.AlignLeft | Qt.AlignVCenter)
        week_rows.addWidget(self.edit_week_hour, 3, 1)
        week_rows.addWidget(self._week_colon, 3, 2, Qt.AlignCenter)
        week_rows.addWidget(self.edit_week_min, 3, 3)
        progress_grid.addLayout(week_rows, 4, 0, 1, 2)

        self._points_box = QWidget()
        self._points_box.setObjectName("SubUsageForm")
        points_grid = QGridLayout(self._points_box)
        points_grid.setContentsMargins(0, 8, 0, 0)
        points_grid.setHorizontalSpacing(8)
        points_grid.setVerticalSpacing(6)
        points_grid.setColumnStretch(1, 1)
        self._lab_points = _place_in(points_grid, 0, "积分", [(self.edit_points, 0)])
        _place_in(points_grid, 1, "总分", [(self.edit_monthly, 0)])
        _place_in(points_grid, 2, "重置", [(self.edit_renew, 0), (self._day_unit, 0)])
        _place_in(points_grid, 3, "还剩", [
            (self.edit_pts_days, 0), (self._pts_day_unit, 0),
        ])
        points_grid.addLayout(_value_row([
            (self.edit_pts_span, 0), (self._pts_span_unit, 0),
        ]), 4, 1)

        form_lay.addWidget(top)
        # 两种表单共用最小尺寸，避免切换时左右栏宽度变化。
        self._mode_stack = QStackedLayout()
        self._mode_stack.addWidget(self._progress_box)
        self._mode_stack.addWidget(self._points_box)
        points_grid.setRowStretch(5, 1)
        form_lay.addLayout(self._mode_stack)
        side.addWidget(self._form)
        side.addStretch(1)

        self._editor_widgets = (
            self.chk_window,
            self._meter_radios["progress"], self._meter_radios["points"],
            self.edit_window_pct,
            self.edit_win_days, self.edit_win_span, self.edit_win_min, self.edit_week_pct,
            self.lbl_win_day, self.edit_win_hour, self.edit_win_clock_min,
            self.edit_win_month, self.edit_win_dom,
            self.lbl_week_day, self.edit_week_hour, self.edit_week_min,
            self.edit_week_days, self.edit_week_span, self.edit_week_span_min,
            self.edit_week_month, self.edit_week_dom,
            self.edit_points, self.edit_monthly, self.edit_renew,
            self.edit_pts_days, self.edit_pts_span,
        )
        self.edit_window_pct.editingFinished.connect(self._editor_window_pct)
        self.edit_win_days.editingFinished.connect(self._editor_win_span)
        self.edit_win_span.editingFinished.connect(self._editor_win_span)
        self.edit_win_min.editingFinished.connect(self._editor_win_span)
        self.edit_win_hour.editingFinished.connect(self._editor_win_time)
        self.edit_win_clock_min.editingFinished.connect(self._editor_win_time)
        self.edit_win_month.editingFinished.connect(self._editor_win_date)
        self.edit_win_dom.editingFinished.connect(self._editor_win_date)
        self.edit_week_pct.editingFinished.connect(self._editor_week_pct)
        self.edit_week_hour.editingFinished.connect(self._editor_week_time)
        self.edit_week_min.editingFinished.connect(self._editor_week_time)
        self.edit_week_days.editingFinished.connect(self._editor_week_span)
        self.edit_week_span.editingFinished.connect(self._editor_week_span)
        self.edit_week_span_min.editingFinished.connect(self._editor_week_span)
        self.edit_week_month.editingFinished.connect(self._editor_week_date)
        self.edit_week_dom.editingFinished.connect(self._editor_week_date)
        self.edit_points.editingFinished.connect(self._editor_points)
        self.edit_monthly.editingFinished.connect(self._editor_monthly)
        self.edit_renew.editingFinished.connect(self._editor_renew)
        self.edit_pts_days.editingFinished.connect(self._editor_pts_span)
        self.edit_pts_span.editingFinished.connect(self._editor_pts_span)
        self._restyle_editor()
        try:
            theme.changed.connect(self._restyle_editor)
        except Exception:
            pass
        root.addWidget(self._editor, 3)
        self._fill_editor(None)
        self._watch_commit(self)

    def _restyle_editor(self, *_args):
        restyle_card_frame(self._editor)
        restyle_card_frame(self._usage_panel)
        restyle_card_title(self._usage_count)
        restyle_card_title(self._editor_title)
        try:
            border = tk("border")
            muted = tk("text_mut")
            ink = tk("text")
        except Exception:
            border, muted = "#2a3965", "#94a3b8"
            ink = "#e8eaf0"
        for line in self._seps:
            line.setStyleSheet(
                f"#SubUsageSep{{background:{border};border:none;max-height:1px;}}"
            )
        for lab in self._form_labs:
            lab.setStyleSheet(
                f"color:{muted};font-size:12px;background:transparent;border:none;"
            )
        for unit in (
            self._pct_unit, self._week_unit, self._day_unit,
            self._win_day_unit, self._win_span_unit, self._win_min_unit,
            self._win_month_unit, self._win_dom_unit,
            self._week_day_unit, self._week_span_unit, self._week_span_min_unit,
            self._week_month_unit, self._week_dom_unit,
            self._pts_day_unit, self._pts_span_unit,
        ):
            unit.setStyleSheet(
                f"color:{muted};font-size:12px;background:transparent;border:none;"
            )
        self.lbl_week_day.setStyleSheet(
            f"color:{ink};font-size:13px;background:transparent;border:none;"
        )
        self._week_colon.setStyleSheet(
            f"color:{ink};font-size:13px;background:transparent;border:none;"
        )
        for edit in (self.edit_points, self.edit_monthly, self.edit_renew,
                     self.edit_pts_days, self.edit_pts_span):
            edit.setStyleSheet(_progress_edit_qss())
        self._paint_display_button()
        self._paint_window_frozen(
            self._current is not None and not window_on(self._current.item)
        )
        self._match_reset_label_width()

    def _paint_display_button(self):
        used = self._display == "forward"
        color = _set_direction_icon(self.btn_display, used)
        tint = "55, 132, 221" if used else "38, 164, 123"
        self.btn_display.setStyleSheet(
            "QPushButton{"
            f"background:rgba({tint},25);color:{color};border:1px solid rgba({tint},75);"
            "border-radius:8px;padding:0 6px;font-size:13px;font-weight:600;}"
            f"QPushButton:hover{{background:rgba({tint},45);border-color:{color};}}"
            f"QPushButton:pressed{{background:rgba({tint},65);}}"
            f"QPushButton:disabled{{color:{tk('text_faint')};background:transparent;}}"
        )

    def _sync_usage_labels(self):
        """正向时百分比是已用，反向时是剩余。本周同一读法。"""
        word = _usage_word(self._display)
        self._lab_current.setText(word)
        self._lab_week.setText(word)
        self._lab_points.setText(word)

    def _watch_commit(self, widget):
        widget.installEventFilter(self)
        for child in widget.findChildren(QWidget):
            child.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            focus = QApplication.focusWidget()
            editor = getattr(self, "_editor", None)
            if (
                isinstance(focus, QLineEdit)
                and editor is not None
                and editor.isAncestorOf(focus)
                and obj is not focus
                and not focus.isAncestorOf(obj)
            ):
                focus.clearFocus()
        return super().eventFilter(obj, event)

    def set_prefs_dirty_callback(self, callback):
        self._dirty_cb = callback

    def _dirty(self):
        if self._loading:
            return
        cb = self._dirty_cb
        if callable(cb):
            try:
                cb()
            except Exception:
                log.exception("订阅用量保存通知失败")

    def export_settings(self):
        return {
            "display": self._display_default,
            "items": [dict(card.item) for card in self._cards],
        }

    def apply_settings(self, data):
        items = []
        display = "forward"
        if isinstance(data, dict):
            if isinstance(data.get("items"), list):
                items = [dict(row) for row in data.get("items") if isinstance(row, dict)]
            raw = data.get("display") or "forward"
            if raw in ("forward", "reverse"):
                display = raw
        self._display_default = display
        self._loading = True
        try:
            self._paint_editor_dir(display)
            self._rebuild(items)
        finally:
            self._loading = False

    def _paint_editor_dir(self, display):
        """只改右边按钮和「已用 / 剩余」。不写进记录。"""
        if display not in ("forward", "reverse"):
            display = "forward"
        self._display = display
        self.btn_display.setText(_usage_word(display))
        self._paint_display_button()
        self._sync_usage_labels()

    def _toggle_display(self, card=None):
        card = self._current if card is None else card
        if card not in self._cards:
            return
        current = editor_dir(card.item, self._display_default)
        card.item["editor_dir"] = "reverse" if current == "forward" else "forward"
        card.sync_from_item()
        if card is self._current:
            self._fill_editor(card)
        else:
            self._select(card)
        self._dirty()

    def shutdown(self):
        self._clear_drag_visual()
        try:
            self._timer.stop()
        except Exception:
            pass

    def _rebuild(self, items):
        keep = self._current.item.get("id") if self._current is not None else None
        self._current = None
        while self._cards:
            card = self._cards.pop()
            card.setParent(None)
            card.deleteLater()
        self._relayout_cards()
        now = datetime.now()
        for raw in items:
            item = dict(raw)
            roll_item(item, now)
            self._append_card(item)
        chosen = None
        for card in self._cards:
            if keep is not None and card.item.get("id") == keep:
                chosen = card
                break
        if chosen is None and self._cards:
            chosen = self._cards[0]
        self._select(chosen)

    def _append_card(self, item):
        card = _RecordRow(item, self._host, display_dir=self._display_default)
        self._watch_commit(card)
        card.picked.connect(self._select)
        card.direction_requested.connect(self._toggle_display)
        card.remove_requested.connect(self._remove_card)
        card.reorder_started.connect(self._reorder_begin)
        card.reorder_moved.connect(self._reorder_move)
        card.reorder_finished.connect(self._reorder_finish)
        self._cards.append(card)
        self._relayout_cards()
        return card

    def _relayout_cards(self):
        """三列各自往下排。每列间距一样，都从顶上开始。"""
        for lay in self._columns:
            while lay.count():
                lay.takeAt(0)
        for index, card in enumerate(self._cards):
            self._columns[index % _CARD_COLS].addWidget(card)
        for lay in self._columns:
            lay.addStretch(1)

    def _drop_index(self, gpos):
        """落在最近那张卡的左半插到它前面，右半插到它后面。"""
        cards = self._cards
        if not cards:
            return 0
        best = None
        for index, card in enumerate(cards):
            origin = card.mapToGlobal(QPoint(0, 0))
            center_x = origin.x() + card.width() / 2.0
            center_y = origin.y() + card.height() / 2.0
            dx = gpos.x() - center_x
            dy = (gpos.y() - center_y) * 3
            dist = dx * dx + dy * dy
            if best is None or dist < best[0]:
                best = (dist, index, gpos.x() >= center_x)
        index, after = best[1], best[2]
        return index + (1 if after else 0)

    def _place_drop_guide(self, insert):
        guide = self._drag_guide
        cards = self._cards
        if guide is None or not cards:
            return
        if guide.parent() is not self._host:
            guide.setParent(self._host)
        if insert >= len(cards):
            anchor = cards[-1]
            origin = anchor.mapTo(self._host, QPoint(0, 0))
            x = origin.x() + anchor.width() - 1
            y = origin.y()
            height = anchor.height()
        else:
            anchor = cards[min(max(insert, 0), len(cards) - 1)]
            origin = anchor.mapTo(self._host, QPoint(0, 0))
            x = origin.x() - 11
            y = origin.y()
            height = anchor.height()
        guide.setFixedSize(12, max(24, height))
        guide.move(max(0, int(x)), int(y))
        guide.show()
        guide.raise_()

    def _clear_drag_visual(self):
        card = getattr(self, "_drag_card", None)
        if card is not None:
            try:
                card.releaseMouse()
            except Exception:
                pass
            card.setCursor(Qt.OpenHandCursor)
        preview = getattr(self, "_drag_preview", None)
        self._drag_preview = None
        if preview is not None:
            preview.hide()
            preview.setParent(None)
            preview.deleteLater()
        guide = getattr(self, "_drag_guide", None)
        self._drag_guide = None
        if guide is not None:
            guide.hide()
            guide.setParent(None)
            guide.deleteLater()
        self._drag_card = None
        self._drag_grab = None
        self._drag_insert = None

    def _reorder_begin(self, card, gpos):
        if card not in self._cards:
            return
        if self._drag_card is card and self._drag_preview is not None:
            return
        self._clear_drag_visual()
        self._drag_card = card
        self._drag_grab = card.mapFromGlobal(gpos)
        self._drag_insert = self._cards.index(card)
        shot = card.grab()
        guide = _DropGuide(self._host)
        self._drag_guide = guide
        self._place_drop_guide(self._drag_insert)
        preview = _DragPreview(shot, self)
        self._drag_preview = preview
        origin = self.mapFromGlobal(card.mapToGlobal(QPoint(0, 0)))
        preview.move(origin)
        preview.show()
        preview.raise_()
        try:
            card.grabMouse()
        except Exception:
            pass

    def _reorder_move(self, card, gpos):
        if self._drag_card is not card:
            self._reorder_begin(card, gpos)
        preview = self._drag_preview
        if preview is not None:
            grab = self._drag_grab or QPoint(card.width() // 2, card.height() // 2)
            preview.move(self.mapFromGlobal(gpos) - grab)
            preview.show()
            preview.raise_()
        vp = self._scroll.viewport()
        local_y = vp.mapFromGlobal(gpos).y()
        bar = self._scroll.verticalScrollBar()
        if local_y < 28:
            bar.setValue(bar.value() - 16)
        elif local_y > vp.height() - 28:
            bar.setValue(bar.value() + 16)
        dest = self._drop_index(gpos)
        if dest != self._drag_insert:
            self._drag_insert = dest
            self._place_drop_guide(dest)

    def _reorder_finish(self, card):
        dest = self._drag_insert
        src = self._cards.index(card) if card in self._cards else -1
        self._clear_drag_visual()
        if src < 0 or dest is None:
            return
        if dest > src:
            dest -= 1
        dest = max(0, min(dest, len(self._cards) - 1))
        if dest == src:
            return
        self._cards.pop(src)
        self._cards.insert(dest, card)
        self._relayout_cards()
        self._dirty()

    def _edit_subscription(self, card=None):
        """只在确认后写入订阅，已有用量、重置时间和排序保持原样。"""
        if card is not None and card not in self._cards:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("修改订阅" if card else "新建订阅")
        dialog.setMinimumWidth(340)
        form = QFormLayout(dialog)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        platform = QComboBox()
        platform.setEditable(True)
        platform.setInsertPolicy(QComboBox.NoInsert)
        names = [(c.item.get("name") or "").strip() for c in self._cards]
        platform.addItems(list(dict.fromkeys(n for n in names if n)))
        platform.setCurrentIndex(-1)
        platform.setMinimumHeight(_EDIT_H)
        platform.lineEdit().setPlaceholderText("选择已有平台或输入新名称")
        platform.setEditText((card.item.get("name") or "") if card else "")
        form.addRow("平台名称", platform)

        meter = QComboBox()
        meter.setMinimumHeight(_EDIT_H)
        meter.addItem("进度", "progress")
        meter.addItem("积分", "points")
        if card:
            meter.setCurrentIndex(meter.findData(meter_of(card.item)))
        form.addRow("用量方式", meter)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = apply_medium_button(QPushButton("取消"))
        save = apply_medium_button(QPushButton("保存" if card else "新建"))
        save.setDefault(True)
        save.setEnabled(bool(platform.currentText().strip()))
        platform.editTextChanged.connect(lambda text: save.setEnabled(bool(text.strip())))
        cancel.clicked.connect(dialog.reject)
        save.clicked.connect(dialog.accept)
        cancel.setAutoDefault(False)
        actions.addWidget(cancel)
        actions.addWidget(save)
        form.addRow(actions)
        platform.setFocus()
        platform.lineEdit().selectAll()
        accepted = dialog.exec_() == QDialog.Accepted
        name, mode = platform.currentText().strip(), meter.currentData()
        dialog.deleteLater()
        if not accepted or not name:
            return
        if card is None:
            item = blank_item(name, "points")
            item["meter"] = mode
            card = self._append_card(item)
        elif card in self._cards:
            card.item["name"] = name
            if meter_of(card.item) != mode:
                card.item["meter"] = mode
            if mode == "points":
                card.item.setdefault("points_remain", full_mark(record_dir(card.item)))
            card.sync_from_item()
        else:
            return
        self._select(card)
        self._dirty()
        QTimer.singleShot(0, lambda: self._scroll.ensureWidgetVisible(card) if card in self._cards else None)

    def _update_usage_summary(self):
        count = len(self._cards)
        self._usage_count.setText(f"订阅   ·   {count} 项")
        self._empty_usage.setVisible(count == 0)
        self._scroll.setVisible(count > 0)

    def _select(self, card):
        self._update_usage_summary()
        if card is not None and card not in self._cards:
            card = None
        if self._current is not card:
            if self._current is not None:
                self._current.set_selected(False)
            self._current = card
            if card is not None:
                card.set_selected(True)
        self._fill_editor(card)

    def _fill_editor(self, card):
        self._filling = True
        try:
            enabled = card is not None
            self.btn_modify.setEnabled(enabled)
            self.btn_display.setEnabled(enabled)
            self._form.setVisible(enabled)
            self._empty.setVisible(not enabled)
            for widget in self._editor_widgets:
                widget.setEnabled(enabled)
            if card is None:
                self.platform_name.clear()
                self.edit_window_pct.clear()
                self.edit_win_days.clear()
                self.edit_win_span.clear()
                self.edit_win_min.clear()
                self.edit_win_month.clear()
                self.edit_win_dom.clear()
                self.edit_win_hour.clear()
                self.edit_win_clock_min.clear()
                self.lbl_win_day.setText("周一")
                self.edit_week_pct.clear()
                self.edit_week_hour.clear()
                self.edit_week_min.clear()
                self.edit_week_days.clear()
                self.edit_week_span.clear()
                self.edit_week_span_min.clear()
                self.edit_week_month.clear()
                self.edit_week_dom.clear()
                self.edit_points.clear()
                self.edit_monthly.clear()
                self.edit_renew.clear()
                self.edit_pts_days.clear()
                self.edit_pts_span.clear()
                self.chk_window.blockSignals(True)
                self.chk_window.setChecked(True)
                self.chk_window.blockSignals(False)
                self.lbl_week_day.setText("周一")
                self._sync_mode_panels(None)
                self._sync_meter_radios(None)
                self._paint_editor_dir(self._display_default)
                return
            name = card.item.get("name") or "未命名"
            self.platform_name.setText(name)
            self.platform_name.setToolTip(name)
            direction = record_dir(card.item)
            shown_dir = editor_dir(card.item, self._display_default)
            self._paint_editor_dir(shown_dir)
            sense = _editor_sense(shown_dir)
            window_shown = as_display(
                card.item.get("window_remain", full_mark(direction)),
                direction,
                sense,
            )
            week_shown = as_display(
                card.item.get("week_remain", full_mark(direction)),
                direction,
                sense,
            )
            if not self.edit_window_pct.hasFocus():
                self.edit_window_pct.setText(str(window_shown))
            now = datetime.now()
            reset = _parse_dt(card.item.get("window_reset"))
            self._fill_window_span(reset, now)
            self._fill_window_date(reset)
            self._fill_window_clock(reset)
            self.lbl_win_day.setText(_WEEKDAYS[reset.weekday()] if reset is not None else "周一")
            if not self.edit_week_pct.hasFocus():
                self.edit_week_pct.setText(str(week_shown))
            self._fill_week_clock(card.item)
            week_reset = _parse_dt(card.item.get("week_reset"))
            if week_reset is not None:
                weekday = week_reset.weekday()
            else:
                try:
                    weekday = int(card.item.get("week_weekday") or 0) % 7
                except (TypeError, ValueError):
                    weekday = 0
            self.lbl_week_day.setText(_WEEKDAYS[weekday])
            self._fill_week_span(week_reset, now)
            self._fill_week_date(week_reset)
            if not self.edit_points.hasFocus():
                total = _points_total(card.item)
                left = _points_left(card.item)
                used = shown_dir == "forward"
                self.edit_points.setText(str(max(0, total - left) if used else left))
                self.edit_points.setReadOnly(used and not total)
                self.edit_points.setToolTip("请先填写总分，或切换到剩余" if used and not total else "")
            if not self.edit_monthly.hasFocus():
                self.edit_monthly.setText(str(_points_total(card.item) or ""))
            if not self.edit_renew.hasFocus():
                self.edit_renew.setText(str(_renew_day(card.item)))
            points_reset = _parse_dt(card.item.get("points_reset"))
            self._fill_span(points_reset, self.edit_pts_days, self.edit_pts_span, now)
            self._sync_mode_panels(card)
            self._sync_meter_radios(card)
        finally:
            self._filling = False

    def _fill_week_date(self, reset):
        if self.edit_week_month.hasFocus() or self.edit_week_dom.hasFocus():
            return
        if reset is None:
            self.edit_week_month.clear()
            self.edit_week_dom.clear()
            return
        self.edit_week_month.setText(str(reset.month))
        self.edit_week_dom.setText(str(reset.day))

    def _editor_week_date(self):
        """周重置的月、日两个框。时刻沿用原来的，周几跟着这一天。没改不保存。"""
        card = self._editor_card()
        if card is None:
            return
        existing = _parse_dt(card.item.get("week_reset"))
        month_text = (self.edit_week_month.text() or "").strip()
        day_text = (self.edit_week_dom.text() or "").strip()
        if not month_text and not day_text and existing is None:
            return
        hour, minute = _parse_hhmm(card.item.get("week_time") or "08:00")
        try:
            month = int(month_text)
            day = int(day_text)
        except ValueError:
            self._fill_editor(card)
            return
        typed = _compose_month_day(month, day, hour, minute, existing, datetime.now())
        if typed is None:
            self._fill_editor(card)
            return
        try:
            stored_weekday = int(card.item.get("week_weekday"))
        except (TypeError, ValueError):
            stored_weekday = -1
        same = (
            existing is not None
            and _fmt_dt(existing) == _fmt_dt(typed)
            and stored_weekday % 7 == typed.weekday()
        )
        if same:
            return
        card.item["week_reset"] = _fmt_dt(typed)
        card.item["week_weekday"] = typed.weekday()
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _fill_span(self, reset, day_edit, hour_edit, now):
        days, hours = _split_span(reset, now)
        if not day_edit.hasFocus():
            day_edit.setText(str(days))
        if not hour_edit.hasFocus():
            hour_edit.setText(str(hours))

    def _commit_span(self, card, key, day_edit, hour_edit):
        days, hours = _read_pair(day_edit.text(), hour_edit.text())
        now = datetime.now()
        reset = _parse_dt(card.item.get(key))
        if (days, hours) == _split_span(reset, now):
            return None
        if days == 0 and hours == 0 and reset is None:
            return None
        when = _span_reset(now, days, hours)
        card.item[key] = _fmt_dt(when)
        return when

    def _fill_window_span(self, reset, now):
        days, hours, minutes = _split_span_min(reset, now)
        if not self.edit_win_days.hasFocus():
            self.edit_win_days.setText(str(days))
        if not self.edit_win_span.hasFocus():
            self.edit_win_span.setText(str(hours))
        if not self.edit_win_min.hasFocus():
            self.edit_win_min.setText(str(minutes))

    def _commit_window_span(self, card):
        """只改日重置的到点时刻，不动 window_hours。没改返回空。"""
        days, hours, minutes = _read_span3(
            self.edit_win_days.text(), self.edit_win_span.text(), self.edit_win_min.text(),
        )
        now = datetime.now()
        reset = _parse_dt(card.item.get("window_reset"))
        if (days, hours, minutes) == _split_span_min(reset, now):
            return None
        if (days, hours, minutes) == (0, 0, 0) and reset is None:
            return None
        when = _span_reset_min(now, days, hours, minutes)
        card.item["window_reset"] = _fmt_dt(when)
        return when

    def _editor_win_span(self):
        card = self._editor_card()
        if card is None:
            return
        if self._commit_window_span(card) is None:
            return
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _fill_window_date(self, reset):
        if self.edit_win_month.hasFocus() or self.edit_win_dom.hasFocus():
            return
        if reset is None:
            self.edit_win_month.clear()
            self.edit_win_dom.clear()
            return
        self.edit_win_month.setText(str(reset.month))
        self.edit_win_dom.setText(str(reset.day))

    def _fill_window_clock(self, reset):
        if reset is None:
            if not self.edit_win_hour.hasFocus():
                self.edit_win_hour.clear()
            if not self.edit_win_clock_min.hasFocus():
                self.edit_win_clock_min.clear()
            return
        if not self.edit_win_hour.hasFocus():
            self.edit_win_hour.setText(str(reset.hour))
        if not self.edit_win_clock_min.hasFocus():
            self.edit_win_clock_min.setText(str(reset.minute))

    def _editor_win_date(self):
        """日重置的月、日。时刻沿用原来的到点时间。没改不保存。"""
        card = self._editor_card()
        if card is None:
            return
        existing = _parse_dt(card.item.get("window_reset"))
        month_text = (self.edit_win_month.text() or "").strip()
        day_text = (self.edit_win_dom.text() or "").strip()
        if not month_text and not day_text and existing is None:
            return
        if existing is not None:
            hour, minute = existing.hour, existing.minute
        else:
            hour, minute = _parse_hhmm(
                "%s:%s" % (
                    (self.edit_win_hour.text() or "").strip(),
                    (self.edit_win_clock_min.text() or "").strip(),
                ),
            )
        try:
            month = int(month_text)
            day = int(day_text)
        except ValueError:
            self._fill_editor(card)
            return
        typed = _compose_month_day(month, day, hour, minute, existing, datetime.now())
        if typed is None:
            self._fill_editor(card)
            return
        if existing is not None and _fmt_dt(existing) == _fmt_dt(typed):
            return
        card.item["window_reset"] = _fmt_dt(typed)
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_win_time(self):
        """时、分两个框。只改已选日期上的时刻。没改不保存。"""
        card = self._editor_card()
        if card is None:
            return
        parsed = _parse_hhmm(
            "%s:%s" % (
                (self.edit_win_hour.text() or "").strip(),
                (self.edit_win_clock_min.text() or "").strip(),
            ),
            fallback=(-1, -1),
        )
        if parsed == (-1, -1):
            self._fill_editor(card)
            return
        existing = _parse_dt(card.item.get("window_reset"))
        if existing is None:
            try:
                month = int((self.edit_win_month.text() or "").strip())
                day = int((self.edit_win_dom.text() or "").strip())
            except ValueError:
                self._fill_editor(card)
                return
            candidate = _compose_month_day(
                month, day, parsed[0], parsed[1], None, datetime.now(),
            )
            if candidate is None:
                self._fill_editor(card)
                return
        else:
            candidate = existing.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
        if existing is not None and _fmt_dt(existing) == _fmt_dt(candidate):
            return
        card.item["window_reset"] = _fmt_dt(candidate)
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _fill_week_span(self, reset, now):
        days, hours, minutes = _split_span_min(reset, now)
        if not self.edit_week_days.hasFocus():
            self.edit_week_days.setText(str(days))
        if not self.edit_week_span.hasFocus():
            self.edit_week_span.setText(str(hours))
        if not self.edit_week_span_min.hasFocus():
            self.edit_week_span_min.setText(str(minutes))

    def _commit_week_span(self, card):
        """只改周重置的到点时刻。没改返回空，不推到下一个周几。"""
        days, hours, minutes = _read_span3(
            self.edit_week_days.text(),
            self.edit_week_span.text(),
            self.edit_week_span_min.text(),
        )
        now = datetime.now()
        reset = _parse_dt(card.item.get("week_reset"))
        if (days, hours, minutes) == _split_span_min(reset, now):
            return None
        if (days, hours, minutes) == (0, 0, 0) and reset is None:
            return None
        when = _span_reset_min(now, days, hours, minutes)
        card.item["week_reset"] = _fmt_dt(when)
        return when

    def _editor_week_span(self):
        card = self._editor_card()
        if card is None:
            return
        when = self._commit_week_span(card)
        if when is None:
            return
        card.item["week_weekday"] = when.weekday()
        card.item["week_time"] = when.strftime("%H:%M")
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_pts_span(self):
        card = self._editor_card()
        if card is None:
            return
        when = self._commit_span(card, "points_reset", self.edit_pts_days, self.edit_pts_span)
        if when is None:
            return
        card.item["renew_day"] = when.day
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_card(self):
        if self._filling or self._current is None or self._current not in self._cards:
            return None
        return self._current

    def _editor_window_on(self, checked):
        card = self._editor_card()
        if card is None:
            return
        checked = bool(checked)
        if window_on(card.item) == checked:
            return
        card.item["window_on"] = checked
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _sync_mode_panels(self, card):
        points = card is not None and meter_of(card.item) == "points"
        self._mode_stack.setCurrentIndex(int(points))
        opened = card is None or window_on(card.item)
        self.chk_window.blockSignals(True)
        self.chk_window.setChecked(opened)
        self.chk_window.blockSignals(False)
        # 关掉只是不能改、也不滚动。行还在，高度不变，文字改成深灰。
        # 勾选留在外面，始终可点。已用和百分比与还剩一起冻住。
        self._window_box.setVisible(True)
        frozen = card is not None and not opened
        alive = card is not None and not frozen
        self.chk_window.setEnabled(card is not None)
        self._window_box.setEnabled(alive)
        self.edit_window_pct.setEnabled(alive)
        self._paint_window_frozen(frozen)

    def _paint_window_frozen(self, frozen):
        """日重置关掉时，这一段的字是深灰，输入框也不能改。勾选本身不灰。"""
        try:
            muted = tk("text_mut")
        except Exception:
            muted = "#94a3b8"
        color = tk("text_faint") if frozen else muted
        label_sheet = (
            f"QLabel{{color:{color};font-size:12px;background:transparent;border:none;}}"
            f"QLabel:disabled{{color:{color};background:transparent;border:none;}}"
        )
        skip = {self.lbl_win_day, self._win_colon}
        labels = [
            lab for lab in self._window_box.findChildren(QLabel) if lab not in skip
        ]
        labels.extend((self._lab_current, self._pct_unit))
        for lab in labels:
            lab.setStyleSheet(label_sheet)
        try:
            ink = tk("text")
        except Exception:
            ink = "#e8eaf0"
        value_color = tk("text_faint") if frozen else ink
        value_sheet = (
            f"QLabel{{color:{value_color};font-size:13px;background:transparent;border:none;}}"
            f"QLabel:disabled{{color:{value_color};background:transparent;border:none;}}"
        )
        self.lbl_win_day.setStyleSheet(value_sheet)
        self._win_colon.setStyleSheet(value_sheet)
        if frozen:
            sheet = (
                "QLineEdit,QLineEdit:disabled{"
                f"background:transparent;color:%s;border:1px solid {tk('border')};"
                "border-radius:6px;padding:4px 2px;font-size:13px;}"
                % tk("text_faint")
            )
        else:
            sheet = _progress_edit_qss()
        daily = {
            self.edit_window_pct,
            self.edit_win_days, self.edit_win_span, self.edit_win_min,
            self.edit_win_month, self.edit_win_dom,
            self.edit_win_hour, self.edit_win_clock_min,
        }
        week = (
            self.edit_week_pct, self.edit_week_days, self.edit_week_span,
            self.edit_week_span_min, self.edit_week_month, self.edit_week_dom,
            self.edit_week_hour, self.edit_week_min,
        )
        for edit in daily:
            edit.setStyleSheet(sheet)
        for edit in week:
            edit.setStyleSheet(_progress_edit_qss())
        self._paint_percent_inks()

    def _paint_percent_inks(self):
        """编辑区的百分比按还剩多少上色，和色条同一档。"""
        card = self._current
        if card is None:
            return
        direction = record_dir(card.item)
        frozen = not window_on(card.item)

        def remain(key):
            return as_display(
                card.item.get(key, full_mark(direction)),
                direction,
                "forward",
            )

        self._tint_percent_edit(self.edit_week_pct, remain("week_remain"), False)
        self._tint_percent_edit(self.edit_window_pct, remain("window_remain"), frozen)
        self._tint_percent_label(self._week_unit, remain("week_remain"))
        self._tint_percent_label(self._pct_unit, remain("window_remain"))

    def _tint_percent_edit(self, edit, value, frozen):
        color = _state_color(value).name()
        if frozen:
            edit.setStyleSheet(
                "QLineEdit,QLineEdit:disabled{"
                f"background:transparent;color:%s;border:1px solid {tk('border')};"
                "border-radius:6px;padding:4px 2px;font-size:13px;}"
                % color
            )
            return
        edit.setStyleSheet(_progress_edit_qss(color))

    def _tint_percent_label(self, label, value):
        color = _state_color(value).name()
        label.setStyleSheet(
            "QLabel{color:%s;font-size:12px;background:transparent;border:none;}"
            "QLabel:disabled{color:%s;background:transparent;border:none;}"
            % (color, color)
        )

    def _match_reset_label_width(self):
        """日重置、周重置左边的字一样宽，下面的输入框才能上下对齐。"""
        labs = (
            self._lab_day_remain, self._lab_day_date, self.lbl_win_day,
            self._lab_week_remain, self._lab_week_date, self.lbl_week_day,
        )
        for lab in labs:
            lab.ensurePolished()
        width = max(lab.fontMetrics().horizontalAdvance("周四") for lab in labs)
        for lab in labs:
            lab.setFixedWidth(width)

    def _sync_meter_radios(self, card):
        mode = meter_of(card.item) if card is not None else "progress"
        radio = self._meter_radios.get(mode)
        if radio is None:
            return
        self._meter_group.blockSignals(True)
        radio.setChecked(True)
        self._meter_group.blockSignals(False)

    def _on_meter_radio(self, *_args):
        checked = self._meter_group.checkedButton()
        mode = "points" if checked is self._meter_radios["points"] else "progress"
        self._set_meter(mode)

    def _set_meter(self, mode):
        card = self._editor_card()
        if card is None:
            return
        if mode not in ("progress", "points"):
            mode = "progress"
        if meter_of(card.item) == mode:
            return
        card.item["meter"] = mode
        if mode == "points" and "points_remain" not in card.item:
            card.item["points_remain"] = full_mark(record_dir(card.item))
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _sync_points_remain(self, card):
        """用剩余积分重算色条。方向翻转不要调用，否则会盖掉对调后的百分比。"""
        item = card.item
        total = _points_total(item)
        left = _points_left(item)
        if total > 0 and left > total:
            left = total
            item["points_left"] = left
        if total > 0:
            shown = int(round(min(left, total) * 100.0 / total))
        else:
            shown = 100 if left > 0 else 0
        item["points_remain"] = as_stored(shown, record_dir(item), "forward")

    def _editor_points(self):
        card = self._editor_card()
        if card is None:
            return
        try:
            left = int((self.edit_points.text() or "0").strip() or "0")
        except ValueError:
            left = 0
        left = max(0, left)
        total = _points_total(card.item)
        if self._display == "forward":
            if total <= 0:
                return
            left = max(0, total - left)
        elif total > 0:
            left = min(left, total)
        card.item["points_left"] = left
        self._sync_points_remain(card)
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_monthly(self):
        card = self._editor_card()
        if card is None:
            return
        try:
            total = int((self.edit_monthly.text() or "0").strip() or "0")
        except ValueError:
            total = 0
        card.item["monthly_points"] = max(0, total)
        self._sync_points_remain(card)
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_renew(self):
        card = self._editor_card()
        if card is None:
            return
        try:
            day = int((self.edit_renew.text() or "1").strip() or "1")
        except ValueError:
            day = 1
        card.item["renew_day"] = min(31, max(1, day))
        preset = _parse_dt(card.item.get("points_reset"))
        if preset is not None:
            moved = _on_month_day(preset, card.item["renew_day"])
            card.item["points_reset"] = _fmt_dt(moved)
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_window_pct(self):
        card = self._editor_card()
        if card is None:
            return
        try:
            shown = int((self.edit_window_pct.text() or "0").strip() or "0")
        except ValueError:
            shown = 0
        card.item["window_remain"] = as_stored(
            shown, record_dir(card.item), _editor_sense(editor_dir(card.item, self._display_default)),
        )
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _editor_week_pct(self):
        card = self._editor_card()
        if card is None:
            return
        try:
            shown = int((self.edit_week_pct.text() or "0").strip() or "0")
        except ValueError:
            shown = 0
        card.item["week_remain"] = as_stored(
            shown, record_dir(card.item), _editor_sense(editor_dir(card.item, self._display_default)),
        )
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _fill_week_clock(self, item):
        hour, minute = _parse_hhmm((item or {}).get("week_time") or "08:00")
        if not self.edit_week_hour.hasFocus():
            self.edit_week_hour.setText(str(hour))
        if not self.edit_week_min.hasFocus():
            self.edit_week_min.setText(str(minute))

    def _editor_week_time(self):
        """时、分两个框。只改已选日期上的时刻，不把日期拉回最近的那个周几。没改不保存。"""
        card = self._editor_card()
        if card is None:
            return
        parsed = _parse_hhmm(
            f"{(self.edit_week_hour.text() or '').strip()}:{(self.edit_week_min.text() or '').strip()}",
            fallback=(-1, -1),
        )
        if parsed == (-1, -1):
            self._fill_editor(card)
            return
        new_time = "%02d:%02d" % parsed
        existing = _parse_dt(card.item.get("week_reset"))
        if existing is None:
            try:
                month = int((self.edit_week_month.text() or "").strip())
                day = int((self.edit_week_dom.text() or "").strip())
            except ValueError:
                self._fill_editor(card)
                return
            candidate = _compose_month_day(
                month, day, parsed[0], parsed[1], None, datetime.now(),
            )
            if candidate is None:
                self._fill_editor(card)
                return
        else:
            candidate = existing.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
        same = (
            (card.item.get("week_time") or "") == new_time
            and existing is not None
            and _fmt_dt(existing) == _fmt_dt(candidate)
        )
        if same:
            return
        card.item["week_time"] = new_time
        card.item["week_reset"] = _fmt_dt(candidate)
        card.item["week_weekday"] = candidate.weekday()
        card.sync_from_item()
        self._fill_editor(card)
        self._dirty()

    def _remove_card(self, card):
        QTimer.singleShot(0, lambda c=card: self._confirm_remove(c))

    def _ask_remove(self, name):
        box = QMessageBox(self.window() or self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("删除记录")
        box.setText("确定删掉「%s」吗？" % name)
        ok = box.addButton("确定", QMessageBox.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec_()
        return box.clickedButton() is ok

    def _confirm_remove(self, card):
        if card not in self._cards:
            return
        name = (card.item.get("name") or "").strip() or "这条记录"
        if not self._ask_remove(name):
            return
        index = self._cards.index(card) if card in self._cards else -1
        if index >= 0:
            self._cards.pop(index)
        self._relayout_cards()
        card.setParent(None)
        card.deleteLater()
        neighbor = None
        if self._cards:
            neighbor = self._cards[min(index, len(self._cards) - 1)]
        if self._current is card:
            self._current = None
            self._select(neighbor)
        else:
            self._update_usage_summary()
        self._dirty()

    def _on_tick(self):
        now = datetime.now()
        dirty = False
        for card in list(self._cards):
            before = (
                card.item.get("record_dir"),
                card.item.get("window_reset"),
                card.item.get("window_remain"),
                card.item.get("week_reset"),
                card.item.get("week_remain"),
                card.item.get("points_reset"),
                card.item.get("points_remain"),
                card.item.get("points_left"),
            )
            roll_item(card.item, now)
            after = (
                card.item.get("record_dir"),
                card.item.get("window_reset"),
                card.item.get("window_remain"),
                card.item.get("week_reset"),
                card.item.get("week_remain"),
                card.item.get("points_reset"),
                card.item.get("points_remain"),
                card.item.get("points_left"),
            )
            if after != before:
                dirty = True
                card.sync_from_item()
            else:
                card.refresh_captions(now)
        if self._current is not None:
            self._fill_editor(self._current)
        if dirty:
            self._dirty()
