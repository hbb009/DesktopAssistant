from math import ceil

from styles.style_all import tk
from PyQt5.QtCore import QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QGradient, QPainter, QPen, QPixmap, QRadialGradient
from PyQt5.QtWidgets import QWidget

from pages.disk_analysis_map_index import MapIndex
from pages.disk_analysis_model import extension, size_text


PALETTE = ("#e27614", "#b9c618", "#20ae42", "#aa32d5", "#2983e8", "#1eb5cb",
           "#d42ead", "#8758e2", "#d84840", "#42c29a", "#d39a26", "#6781ec")


def type_colors(totals):
    kinds = sorted(totals, key=lambda ext: (-totals[ext][0], ext))
    return {ext: QColor(PALETTE[i]) if i < len(PALETTE)
            else QColor.fromHsv((i * 137) % 360, 174, 203)
            for i, ext in enumerate(kinds)}


class FileGroup:
    __slots__ = ("folder", "ext", "size", "count")

    def __init__(self, folder, ext, size, count):
        self.folder, self.ext, self.size, self.count = folder, ext, size, count


def visible_items(folder, pixels, index):
    if not folder.size or pixels <= 0:
        return []
    threshold = 3 * folder.size / pixels
    stop = 0
    items = []
    for node in folder.children:
        if node.size < threshold or not node.size:
            break
        items.append(node)
        stop += 1
    if stop < len(folder.children) and folder.children[stop].size:
        items.extend(FileGroup(folder, *group) for group in index.tail(folder, stop))
        items.sort(key=lambda item: item.size, reverse=True)
    return items


def layout(items, bounds, size):
    """Use common integer boundaries; the final row consumes the remaining pixels."""
    box = QRectF(bounds)
    remaining = size
    start = 0
    while start < len(items) and remaining and not box.isEmpty():
        short = min(box.width(), box.height())
        scale = box.width() * box.height() / remaining
        short_factor = short * short / scale
        largest = total = items[start].size
        end = start + 1
        score = max(short_factor / largest, largest / short_factor)
        while end < len(items):
            smallest = items[end].size
            squared = (total + smallest) ** 2
            candidate = max(short_factor * largest / squared, squared / (short_factor * smallest))
            if candidate > score:
                break
            total += smallest
            score = candidate
            end += 1
        vertical = box.width() >= box.height()
        cross = box.width() if vertical else box.height()
        origin = box.left() if vertical else box.top()
        edge = round(origin + cross * total / remaining)
        low = box.top() if vertical else box.left()
        pos = low
        used = 0
        for i in range(start, end):
            item = items[i]
            used += item.size
            next_pos = round(low + short * used / total)
            if edge > origin and next_pos > pos:
                rect = (QRectF(origin, pos, edge - origin, next_pos - pos) if vertical
                        else QRectF(pos, origin, next_pos - pos, edge - origin))
                yield item, rect
            pos = next_pos
        if vertical:
            box.setLeft(edge)
        else:
            box.setTop(edge)
        remaining -= total
        start = end


class SpaceMap(QWidget):
    activated = pyqtSignal(object)
    hovered = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(90)
        self.setMouseTracking(True)
        self.folder = self.selected = self.hot = None
        self.regions = []
        self.positions = {}
        self.buckets = {}
        self.colors = {}
        self.brushes = {}
        self.index = MapIndex()
        self.highlight = None
        self.cache = None

    def set_types(self, colors, index=None):
        self.colors = colors
        self.index = index or MapIndex()
        self.highlight = None
        self.brushes.clear()
        self.invalidate()

    def invalidate(self):
        self.hot = None
        self.cache = None
        self.update()

    def display(self, folder, selected=None):
        if self.folder is not folder:
            self.folder = folder
            self.invalidate()
        self.hot = None
        self.selected = selected
        self.update()

    def _brush(self, ext, shaded):
        key = ext if self.highlight is None or self.highlight == ext else None
        color = self.colors.get(key)
        if color is None:
            color = QColor("#555555")
        if not shaded:
            return color
        if key not in self.brushes:
            grad = QRadialGradient(.47, .43, .84)
            grad.setCoordinateMode(QGradient.ObjectBoundingMode)
            grad.setColorAt(0, color.lighter(132))
            grad.setColorAt(.45, color)
            grad.setColorAt(1, color.darker(320))
            self.brushes[key] = grad
        return self.brushes[key]

    def _register(self, rect, item):
        i = len(self.regions)
        self.regions.append((rect, item))
        self.positions[item] = rect
        for y in range(int(rect.top()) // 32, ceil(rect.bottom() / 32)):
            for x in range(int(rect.left()) // 32, ceil(rect.right() / 32)):
                self.buckets.setdefault((x, y), []).append(i)

    @staticmethod
    def _label(p, rect, text):
        fm = p.fontMetrics()
        text = fm.elidedText(text, Qt.ElideMiddle, int(rect.width()) - 4)
        p.setPen(Qt.white)
        p.drawText(rect.adjusted(2, 0, -1, 0), Qt.AlignVCenter | Qt.AlignLeft, text)

    def _draw_folder(self, p, folder, area, pending):
        items = visible_items(folder, area.width() * area.height(), self.index)
        line = p.fontMetrics().height()
        for item, rect in layout(items, area, folder.size):
            self._register(rect, item)
            group = isinstance(item, FileGroup)
            if group or item.children is None:
                ext = item.ext if group else extension(item.name)
                self._draw_files(p, rect, ext, item, line, group)
                continue

            # A unary chain shares one label strip. The tree still contains
            # each original folder; hover and navigation use real paths.
            deepest = item
            names = [item.name]
            while len(deepest.children) == 1 and deepest.children[0].children is not None:
                deepest = deepest.children[0]
                names.append(deepest.name)
            inner = QRectF(rect)
            if rect.width() >= 66 and rect.height() >= max(42, line * 5):
                header = QRectF(rect.left(), rect.top(), rect.width(), line)
                p.fillRect(header, QColor("#393939"))
                self._label(p, header, " / ".join(names))
                inner.setTop(header.bottom())
            pending.append((deepest, inner))

    def _draw_files(self, p, rect, ext, item, line, group):
        shortest = min(rect.width(), rect.height())
        p.fillRect(rect, self._brush(ext, shortest >= 4))
        if shortest >= 16:
            p.fillRect(QRectF(rect.right() - 1, rect.top(), 1, rect.height()), QColor(0, 0, 0, 65))
        if rect.width() >= 100 and rect.height() >= line * 3:
            text = f"{ext or '无扩展名'} · {item.count:,} 个文件" if group else item.name
            self._label(p, QRectF(rect.left(), rect.top(), rect.width(), line), text)

    def _render(self):
        ratio = self.devicePixelRatioF()
        self.cache = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
        self.cache.setDevicePixelRatio(ratio)
        self.cache.fill(QColor(tk("panel_deep")))
        self.regions.clear()
        self.positions.clear()
        self.buckets.clear()
        p = QPainter(self.cache)
        if self.folder and self.folder.size:
            font = self.font()
            font.setPixelSize(10)
            p.setFont(font)
            pending = [(self.folder, QRectF(self.rect()).adjusted(2, 2, -2, -2))]
            while pending:
                folder, area = pending.pop()
                self._draw_folder(p, folder, area, pending)
        else:
            p.setPen(QColor(tk("text_mut")))
            p.drawText(self.rect(), Qt.AlignCenter, "扫描后显示空间分布" if not self.folder else "目录为空或文件大小为零")
        p.end()

    def resizeEvent(self, event):
        self.invalidate()
        super().resizeEvent(event)

    def paintEvent(self, event):
        if self.cache is None:
            self._render()
        p = QPainter(self)
        p.drawPixmap(0, 0, self.cache)
        for item, color in ((self.selected, "#ffdb92"), (self.hot, "#ffffff")):
            rect = self.positions.get(item)
            if rect is not None:
                p.setPen(QPen(QColor(color), 1))
                p.drawRect(rect.adjusted(.5, .5, -.5, -.5))

    def _hit(self, point):
        bucket = self.buckets.get((point.x() // 32, point.y() // 32), ())
        for i in reversed(bucket):
            rect, item = self.regions[i]
            if rect.contains(point):
                return item

    def mouseMoveEvent(self, event):
        node = self._hit(event.pos())
        if node is self.hot:
            return
        old = self.positions.get(self.hot)
        self.hot = node
        self.setCursor(Qt.PointingHandCursor if node else Qt.ArrowCursor)
        label = ""
        if isinstance(node, FileGroup):
            label = f"{node.folder.path()}　·　{node.ext or '无扩展名'} 汇总　·　{node.count:,} 个文件　·　{size_text(node.size)}"
        elif node:
            label = f"{node.path()}　·　{size_text(node.size)}"
        self.hovered.emit(label)
        for rect in (old, self.positions.get(node)):
            if rect is not None:
                self.update(rect.toAlignedRect().adjusted(-1, -1, 1, 1))

    def leaveEvent(self, event):
        self.hot = None
        self.hovered.emit("")
        self.update()

    def mouseDoubleClickEvent(self, event):
        node = self._hit(event.pos())
        if event.button() == Qt.LeftButton and node is not None:
            self.activated.emit(node.folder if isinstance(node, FileGroup) else node)
