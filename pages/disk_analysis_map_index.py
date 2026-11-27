"""Byte and file-count summaries for treemap cells too small to draw individually."""
from collections import defaultdict

from pages.disk_analysis_model import extension


def _merge(target, ext, size, count):
    item = target[ext]
    item[0] += size
    item[1] += count


class MapIndex:
    def __init__(self):
        self.large = {}

    def accumulate(self, node, target):
        pending = [node]
        while pending:
            item = pending.pop()
            if item.children is None:
                _merge(target, extension(item.name), item.size, 1)
            elif item in self.large:
                for ext, (size, count) in self.large[item].items():
                    _merge(target, ext, size, count)
            else:
                pending.extend(item.children)

    def prepare(self, root, interrupted=lambda: False):
        # Small folders need no permanent dictionary. Visit large folders in
        # postorder, so a parent only reads a child's cached extension totals.
        pending = [(root, False)]
        while pending:
            if interrupted():
                return False
            folder, visited = pending.pop()
            if folder.count < 64:
                continue
            if visited:
                totals = defaultdict(lambda: [0, 0])
                for i, child in enumerate(folder.children):
                    if i % 2048 == 0 and interrupted():
                        return False
                    self.accumulate(child, totals)
                self.large[folder] = dict(totals)
            else:
                pending.append((folder, True))
                pending.extend((n, False) for n in folder.children if n.children is not None and n.count >= 64)
        return True

    def tail(self, folder, start):
        """Subtract the short prefix when a folder has thousands of tiny children."""
        children = folder.children
        totals = defaultdict(lambda: [0, 0])
        if folder in self.large and start < len(children) // 2:
            for i in range(start):
                self.accumulate(children[i], totals)
            return [(ext, size - totals[ext][0], count - totals[ext][1])
                    for ext, (size, count) in self.large[folder].items() if size > totals[ext][0]]
        for i in range(start, len(children)):
            self.accumulate(children[i], totals)
        return [(ext, size, count) for ext, (size, count) in totals.items() if size]
