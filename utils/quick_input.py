"""Offline Wubi 86 / simplified Pinyin lookup and per-code learning."""
from collections import defaultdict
from bisect import bisect_left, bisect_right
from itertools import chain
from functools import lru_cache
import gzip
import math
from pathlib import Path
import logging
import queue
import re
import sqlite3
import threading

COMMON_TERMS = """相似字	xiang si zi	3000
解决问题	jie jue wen ti	3500
输入法	shu ru fa	3500
日常生活	ri chang sheng huo	2400
工作时间	gong zuo shi jian	2500
收到回复	shou dao hui fu	1800
联系一下	lian xi yi xia	1600
使用方法	shi yong fang fa	2500
注意事项	zhu yi shi xiang	3000
具体情况	ju ti qing kuang	2400
谢谢大家	xie xie da jia	2200
没有问题	mei you wen ti	3000
稍等一下	shao deng yi xia	2000
文本编辑	wen ben bian ji	2200
输入习惯	shu ru xi guan	1800""".splitlines()


# Common visual confusions. Phonetic alternatives come from the full dictionary.
SHAPES = ("园圆团困围囚", "己已巳", "末未朱", "土士干", "日曰目白自",
          "人入八", "木本术禾", "鸟乌鸣", "晴睛清情请精", "辨辩瓣辫",
          "戊戌戍戎", "买卖", "拔拨泼", "候侯", "休体", "刀力",
          "壁璧", "额颠颜", "住往往", "太大犬", "问间闻闷",
          "陪培赔倍", "帐账张", "他她它地池", "持待侍诗", "杨扬场汤",
          "历厉励", "戴载裁栽", "讯迅汛", "仓苍沧", "像象橡")


def fuzzy_key(code):
    return code.replace("zh", "z").replace("ch", "c").replace("sh", "s")


def matches_reading(code, reading, fuzzy):
    if fuzzy:
        code, reading = fuzzy_key(code), fuzzy_key(reading)
    positions = {0}
    for syllable in reading.split():
        positions = {start + n for start in positions for n in range(1, len(syllable) + 1)
                     if code.startswith(syllable[:n], start)}
        if not positions:
            return False
    return len(code) in positions


_WORD_SPLIT = re.compile(r"[\s,，、;；|/]+")
_WORD_LIST_BYTES = 2 * 1024 * 1024


def _brief_word(word):
    word = "".join(word.split())
    return word if len(word) <= 12 else word[:12] + "…"


def is_word_list_text(text):
    """多行，或顿号、逗号分开的多个词。单行「词 编码」仍算一个词。"""
    if not text or not str(text).strip():
        return False
    lines = []
    for raw in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if line and not line.startswith("#") and not line.startswith("//"):
            lines.append(line)
    if len(lines) >= 2:
        return True
    if len(lines) != 1:
        return False
    parts = [part for part in _WORD_SPLIT.split(lines[0]) if part]
    if len(parts) < 2:
        return False
    if (not parts[0].isascii()
            and all(part.isascii() and part.isalpha() for part in parts[1:])):
        return False
    return True


def word_list_entries(text):
    """逐条给出 (行号, 词, 编码或 None)。None 表示交给输入法生成编码。"""
    if text.startswith("\ufeff"):
        text = text[1:]
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if "\t" in line:
            left, right = line.split("\t", 1)
            word = left.strip()
            codes = [part.lower() for part in right.split() if part.strip()]
            if word:
                yield line_no, word, codes or None
            continue
        parts = line.split()
        if (len(parts) >= 2 and not parts[0].isascii()
                and all(part.isascii() and part.isalpha() for part in parts[1:])):
            yield line_no, parts[0], [part.lower() for part in parts[1:]]
            continue
        for word in _WORD_SPLIT.split(line):
            word = word.strip()
            if word:
                yield line_no, word, None


def _has_cjk(text):
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def read_word_list(path):
    file = Path(path)
    if file.suffix.lower() != ".txt":
        raise ValueError("请选择 .txt 文本文件。")
    if not file.is_file():
        raise ValueError("找不到这个文件。")
    if file.stat().st_size > _WORD_LIST_BYTES:
        raise ValueError("文件超过 2MB，请分成小一点的词表。")
    data = file.read_bytes()
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        raise ValueError("请把词表存成 UTF-8 或 GBK 的 txt。")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    utf8 = gbk = None
    try:
        utf8 = data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        gbk = data.decode("gbk")
    except UnicodeDecodeError:
        pass
    # 有些 GBK 汉字正好也是合法的双字节 UTF-8，但解出来不是汉字。
    if utf8 is not None and (gbk is None or _has_cjk(utf8) or not _has_cjk(gbk)):
        return utf8
    if gbk is not None:
        return gbk
    raise ValueError("这个文件不是 UTF-8 或 GBK 文本。")


def describe_word_import(filename, result):
    added = result["added"]
    existed = result["existed"]
    failed = result["failed"]
    name = f"「{filename}」"
    if added and existed:
        head = f"已从{name}加入 {added} 个词，另有 {existed} 个已在词库里"
    elif added:
        head = f"已从{name}加入 {added} 个词"
    elif existed and not failed:
        head = f"{name}里的 {existed} 个词都已在词库里"
    elif existed:
        head = f"{name}里有 {existed} 个词已在词库里"
    elif failed:
        head = f"{name}没有加入新词"
    else:
        head = f"{name}里没有词"
    parts = [head]
    if result.get("capped"):
        parts.append(f"这次只处理了前 {result.get('limit', 10000)} 个")
    if failed:
        shown = "；".join(failed[:3])
        more = len(failed) - 3
        if more > 0:
            shown += f"；还有 {more} 条"
        parts.append(f"{len(failed)} 条没加上：{shown}")
    return "。".join(parts) + "。"


def word_import_notice(filename, result):
    """拖入或选中词表后的提示：短句、完整说明、ok/warn/err。"""
    full = describe_word_import(filename, result)
    added = result.get("added") or 0
    existed = result.get("existed") or 0
    failed = len(result.get("failed") or [])
    if failed and not added and not existed:
        kind = "err"
    elif failed or (not added and not existed):
        kind = "warn"
    else:
        kind = "ok"
    if added and not failed and not existed:
        short = f"已加入 {added} 个词"
    elif added and not failed:
        short = f"已加入 {added} 个词，{existed} 个已在词库里"
    elif existed and not failed:
        short = f"{existed} 个词都已在词库里"
    elif added:
        short = f"已加入 {added} 个词，{failed} 条没加上"
    elif existed:
        short = f"{existed} 个已在词库里，{failed} 条没加上"
    elif failed:
        short = f"没有加入新词，{failed} 条没加上"
    else:
        short = "文件里没有词"
    return short, full, kind


class PendingLearn:
    """后台学习句柄：界面线程不等待落盘，需要撤销时可短暂等待结果。"""

    def __init__(self):
        self.done = threading.Event()
        self.result = None
        self.error = None

    def wait(self, timeout=None):
        self.done.wait(timeout)
        return self.result


class InputEngine:
    def __init__(self, resources, memory):
        self.tables = {}
        self.wubi_words = {}
        self.common_reading = {}
        self.readings = defaultdict(list)
        self.word_readings = defaultdict(set)
        self.following = defaultdict(list)
        self.partial_pinyin = defaultdict(list)
        self.pinyin_initials = defaultdict(list)
        self.syllable_tree = {}
        for method in ("wubi", "pinyin"):
            table = defaultdict(list)
            with gzip.open(Path(resources) / (method + ".dict.yaml.gz"), "rt",
                           encoding="utf-8") as stream:
                local_terms = COMMON_TERMS if method == "pinyin" else ()
                for line in chain(stream, local_terms):
                    if line.startswith("#"):
                        continue
                    fields = line.rstrip("\r\n").split("\t")
                    if len(fields) < 2:
                        continue
                    word, code = fields[:2]
                    # The Wubi dictionary includes supplementary-plane historical variants.
                    # Keep these out of automatic suggestions; explicit pins are read separately.
                    if method == "wubi" and any(0x20000 <= ord(c) <= 0x323AF for c in word):
                        continue
                    syllables = code.split() if method == "pinyin" else ()
                    code = code.replace(" ", "")
                    if not code.isascii() or not code.isalpha():
                        continue
                    weight = int(fields[2]) if len(fields) > 2 and fields[2].isdigit() else 0
                    table[code].append((weight, word))
                    if method == "wubi":
                        previous = self.wubi_words.get(word, "")
                        if len(code) > len(previous):
                            self.wubi_words[word] = code
                    elif word not in self.common_reading or weight > self.common_reading[word][0]:
                        self.common_reading[word] = (weight, " ".join(syllables))
                    if method == "pinyin":
                        self.word_readings[word].add(" ".join(syllables))
                        node = self.syllable_tree
                        for syllable in syllables:
                            node = node.setdefault(syllable, {})
                        node.setdefault("", []).append((weight, word))
                        if len(syllables) >= 2:
                            initials = "".join(syllable[0] for syllable in syllables)
                            self.pinyin_initials[initials].append((weight, word))
                            stem = "".join(syllables[:-1])
                            final = syllables[-1]
                            for length in range(1, len(final)):
                                self.partial_pinyin[stem + final[:length]].append((weight, word))
                        if len(word) == 1:
                            self.readings[word].append(code)
                        elif len(word) == 2:
                            self.following[word[0]].append((weight, word[1]))
            for entries in table.values():
                entries.sort(key=lambda entry: -entry[0])
            self.tables[method] = table
        for index in (self.partial_pinyin, self.pinyin_initials):
            for entries in index.values():
                entries.sort(key=lambda entry: -entry[0])
        self.max_code = max(map(len, self.tables["pinyin"]))
        self.fuzzy_codes = defaultdict(list)
        for code in self.tables["pinyin"]:
            if any(initial in code for initial in "zcs"):
                self.fuzzy_codes[fuzzy_key(code)].append(code)
        self.wubi_codes = sorted(self.tables["wubi"])
        # 仅缓存静态字典的展开和排序。个人学习、置顶和词库编辑每次仍然实时读取。
        self._base_words = lru_cache(maxsize=128)(self._dictionary_words)
        # 完整候选结果的内存缓存。任何写入（学习、置顶、自定义词等）都会改变
        # total_changes，缓存随之失效，避免在键盘钩子里反复查询机械硬盘上的 SQLite。
        self._candidate_cache = {}
        self._candidate_stamp = None
        self._memory_path = str(memory)
        self._is_memory_db = self._memory_path == ":memory:"
        self._db_lock = threading.RLock()
        self._write_version = 0
        self._learn_queue = queue.Queue()
        self._learn_thread = None
        self._learn_closed = False
        self._writer_db = None
        self.db = sqlite3.connect(memory, check_same_thread=False, timeout=5.0)
        self._configure_db(self.db)
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS overridden_words(word TEXT PRIMARY KEY)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS custom_words(
                code TEXT, word TEXT, PRIMARY KEY(code,word))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS learned(
                code TEXT, word TEXT, hits INTEGER DEFAULT 0, pinned INTEGER DEFAULT 0,
                PRIMARY KEY(code, word))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS candidate_order(
                code TEXT, mode TEXT, word TEXT, position INTEGER NOT NULL,
                PRIMARY KEY(code, mode, word))""")
            self.db.execute("CREATE TABLE IF NOT EXISTS options(name TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS recent_choices(context TEXT PRIMARY KEY, word TEXT NOT NULL)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS shared_pinyin(
                initial TEXT, reading TEXT, word TEXT, PRIMARY KEY(reading, word))""")
            self.db.execute("CREATE INDEX IF NOT EXISTS shared_initial ON shared_pinyin(initial)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS phrases(
                initial TEXT, reading TEXT, word TEXT, hits INTEGER, last_run TEXT,
                PRIMARY KEY(word, reading))""")
            self.db.execute("CREATE INDEX IF NOT EXISTS phrase_initial ON phrases(initial,hits)")
            if not self.option("shared_pinyin_migrated", False):
                rows = self.db.execute("""SELECT l.code,l.word FROM learned l LEFT JOIN recent_choices r
                    ON r.context=l.code AND r.word=l.word WHERE l.hits>0
                    ORDER BY COALESCE(r.rowid,0),l.rowid""").fetchall()
                for code, word in rows:
                    self._share(code, word, True)
                self.db.execute("INSERT INTO options VALUES('shared_pinyin_migrated',1)")

        from utils.english_completion import EnglishLexicon
        self.english = EnglishLexicon(self.db)

    def suggested_codes(self, word):
        if not word or len(word) > 32:
            return []
        if word.isascii() and word.isalpha():
            return [word.lower()]
        # Prefer the pronunciation of known phrases for polyphonic characters.
        syllables = []
        pos = 0
        while pos < len(word):
            for end in range(len(word), pos, -1):
                entry = self.common_reading.get(word[pos:end])
                if entry:
                    syllables.extend(entry[1].split())
                    pos = end
                    break
            else:
                if word[pos].isascii() and word[pos].isalpha():
                    syllables.append(word[pos].lower())
                    pos += 1
                    continue
                syllables = []
                break
        codes = ["".join(syllables), "".join(s[0] for s in syllables)]
        wubi = self.wubi_words.get(word)
        if not wubi and len(word) >= 2:
            indices = (0, 1) if len(word)==2 else (0, 1, 2) if len(word)==3 else (0, 1, 2, -1)
            lengths = {2: (2, 2), 3: (1, 1, 2), 4: (1, 1, 1, 1)}[len(indices)]
            keys = [self.wubi_words.get(word[index], "")[:n] for index,n in zip(indices,lengths)]
            if all(keys):
                wubi = "".join(keys)
        codes.append(wubi)
        codes = list(dict.fromkeys(c for c in codes if c and len(c)<=64))
        # 单字母简拼会占掉整个按键，比如「夯」变成打 h 的首选。有更长编码时不保留它。
        if any(len(code) > 1 for code in codes):
            codes = [code for code in codes if len(code) > 1]
        return codes

    def _store_word(self, word, codes):
        if not word or len(word)>32 or any(c.isspace() or not c.isprintable() for c in word):
            raise ValueError("请输入一个词，最多 32 个字符，不含空格或换行。")
        if not codes or not all(c.isascii() and c.isalpha() and c.islower() and len(c)<=64 for c in codes):
            raise ValueError("请填写小写字母编码，多个编码用空格分开，每个最多 64 个字母。")
        inserted = 0
        for code in dict.fromkeys(codes):
            cursor = self.db.execute("INSERT OR IGNORE INTO custom_words VALUES(?,?)", (code, word))
            inserted += cursor.rowcount
            # 录入和重复保存都直接移到首位，不增加学习次数，也不永久置顶。
            # 与词条写入共用事务，后续正常选词仍能调整顺序。
            self.db.execute("""INSERT OR REPLACE INTO candidate_order(code,mode,word,position)
                SELECT ?, '混输', ?, COALESCE(MIN(position), 0) - 1
                FROM candidate_order WHERE code=? AND mode='混输'""", (code, word, code))
            self.db.execute("DELETE FROM options WHERE name=?", ("forget/"+code+"/"+word,))
        self.english.add(word, custom=True)
        return inserted

    def custom_codes(self, word):
        return [code for code, in self.db.execute(
            "SELECT code FROM custom_words WHERE word=? ORDER BY rowid", (word,))]

    def add_custom_word(self, word, codes):
        with self.db:
            return self._store_word(word, codes)

    def import_custom_text(self, text, limit=10000):
        """把词表正文写入自定义词。编码省略时按全拼、简拼和五笔生成。"""
        added = existed = 0
        failed = []
        seen = 0
        capped = False
        limit = max(1, int(limit))
        with self.db:
            for line_no, word, codes in word_list_entries(text):
                if seen >= limit:
                    capped = True
                    break
                seen += 1
                if codes is None:
                    codes = self.suggested_codes(word)
                    if not codes:
                        failed.append(f"第 {line_no} 行「{_brief_word(word)}」生成不了编码")
                        continue
                try:
                    inserted = self._store_word(word, codes)
                except ValueError as error:
                    failed.append(f"第 {line_no} 行「{_brief_word(word)}」{error}")
                    continue
                if inserted:
                    added += 1
                else:
                    existed += 1
        return {"added": added, "existed": existed, "failed": failed,
                "capped": capped, "limit": limit}

    def entry_codes(self, word):
        if not word:
            return []
        custom = self.custom_codes(word)
        if self.db.execute("SELECT 1 FROM overridden_words WHERE word=?", (word,)).fetchone():
            return custom
        learned = [code for code, in self.db.execute("SELECT code FROM learned WHERE word=?", (word,))]
        readings = sorted(self.readings_for(word))
        dictionary = self.suggested_codes(word) if readings or word in self.wubi_words else []
        for reading in readings:
            dictionary.extend((reading.replace(" ", ""), "".join(part[0] for part in reading.split())))
        return list(dict.fromkeys(custom + learned + dictionary))

    def update_word_codes(self, word, codes):
        with self.db:
            if not self.entry_codes(word):
                raise ValueError("没有找到这个词，请确认词语。")
            self.db.execute("INSERT OR IGNORE INTO overridden_words VALUES(?)", (word,))
            self.db.execute("DELETE FROM custom_words WHERE word=?", (word,))
            self.db.execute("DELETE FROM candidate_order WHERE word=?", (word,))
            self._store_word(word, codes)

    def _configure_db(self, conn):
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            if not self._is_memory_db:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass

    def _share(self, code, word, fuzzy, *, conn=None):
        db = conn or self.db
        for reading in self.readings_for(word, conn=db):
            if matches_reading(code, reading, fuzzy):
                db.execute("INSERT OR REPLACE INTO shared_pinyin VALUES(?,?,?)",
                           (reading[0], reading, word))

    def readings_for(self, word, *, conn=None):
        db = conn or self.db
        personal = db.execute("SELECT reading FROM phrases WHERE word=? AND hits>=2", (word,))
        return self.word_readings.get(word, set()).union(r for r, in personal)

    def reading_for_input(self, code, word):
        readings = sorted(self.readings_for(word))
        for reading in readings:
            if reading.replace(" ", "") == code:
                return reading
        for reading in readings:
            if code and matches_reading(code, reading, True):
                return reading
        return readings[0] if len(readings) == 1 else None

    def observe(self, phrases, run):
        changes = []
        with self.db:
            for word, reading in phrases:
                if reading in self.word_readings.get(word, ()):
                    continue
                old = self.db.execute("SELECT hits,last_run FROM phrases WHERE word=? AND reading=?",
                                      (word, reading)).fetchone()
                if old and old[1] == run:
                    continue
                self.db.execute("INSERT OR REPLACE INTO phrases VALUES(?,?,?,?,?)",
                                (reading[0], reading, word, (old[0] if old else 0)+1, run))
                changes.append((word, reading, old))
        return changes

    def undo_observations(self, changes, run):
        with self.db:
            for word, reading, old in changes:
                if old:
                    self.db.execute("UPDATE phrases SET hits=?,last_run=? WHERE word=? AND reading=? AND last_run=?",
                                    (*old, word, reading, run))
                else:
                    self.db.execute("DELETE FROM phrases WHERE word=? AND reading=? AND last_run=?",
                                    (word, reading, run))

    def delete_phrase(self, word):
        with self.db:
            self.db.execute("DELETE FROM phrases WHERE word=?", (word,))
            self.db.execute("DELETE FROM candidate_order WHERE word=?", (word,))
            self.db.execute("DELETE FROM shared_pinyin WHERE word=?", (word,))
            self.db.execute("DELETE FROM learned WHERE word=? AND pinned=0", (word,))

    def predictions(self, word):
        last_char = word[-1:]
        entries = sorted(self.following.get(last_char, ()), reverse=True)
        words = list(dict.fromkeys(suffix for _, suffix in entries))
        recent = self.recent("next/" + last_char)
        if recent in words:
            words.remove(recent)
            words.insert(0, recent)
        return words

    def recent(self, context, default=None, *, conn=None):
        db = conn or self.db
        row = db.execute("SELECT word FROM recent_choices WHERE context=?", (context,)).fetchone()
        return row[0] if row else default

    def remember(self, context, word):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO recent_choices VALUES(?,?)", (context, word))

    def option(self, name, default):
        row = self.db.execute("SELECT enabled FROM options WHERE name=?", (name,)).fetchone()
        return bool(row[0]) if row else default

    def set_option(self, name, enabled):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO options VALUES(?,?)", (name, int(enabled)))

    def wubi_completions(self, prefix):
        if len(prefix) >= 4:
            return []
        start = bisect_right(self.wubi_codes, prefix)
        stop = bisect_left(self.wubi_codes, prefix + "{", start)
        matches = [entry for code in self.wubi_codes[start:stop]
                   for entry in self.tables["wubi"][code]]
        matches.sort(key=lambda entry: -entry[0])
        return [word for _, word in matches]

    def phrase(self, code):
        # Best full segmentation, favoring frequent complete words over single syllables.
        paths = {0: (0.0, "")}
        table = self.tables["pinyin"]
        for start in range(len(code)):
            if start not in paths:
                continue
            score, prefix = paths[start]
            for end in range(start + 1, min(len(code), start + self.max_code) + 1):
                entries = table.get(code[start:end])
                if entries:
                    weight, word = entries[0]
                    value = score + math.log(1 + weight) - 17
                    if end not in paths or value > paths[end][0]:
                        paths[end] = value, prefix + word
        return paths.get(len(code), (0, ""))[1]

    def mixed_spellings(self, code, fuzzy):
        """Consume one or more initial letters of each syllable in a dictionary entry."""
        query = fuzzy_key(code) if fuzzy else code
        pending = [(self.syllable_tree, 0)]
        visited = set()
        results = []
        while pending:
            node, start = pending.pop()
            state = (id(node), start)
            if state in visited:
                continue
            visited.add(state)
            if start == len(query):
                results.extend(node.get("", ()))
                continue
            for syllable, child in node.items():
                if not syllable or syllable[0] != query[start]:
                    continue
                spelling = fuzzy_key(syllable) if fuzzy else syllable
                for end, letter in enumerate(spelling, start):
                    if end >= len(query) or letter != query[end]:
                        break
                    pending.append((child, end + 1))
        results.sort(key=lambda entry: -entry[0])
        return [word for _, word in results]

    def _dictionary_words(self, code, mode, fuzzy):
        methods = {"混输": ("wubi", "pinyin"), "五笔": ("wubi",),
                   "拼音": ("pinyin",)}.get(mode, ())
        wubi = [w for _, w in self.tables["wubi"].get(code, ())] if "wubi" in methods else []
        pinyin = [w for _, w in self.tables["pinyin"].get(code, ())] if "pinyin" in methods else []
        if "pinyin" in methods and code not in self.tables["pinyin"]:
            composed = self.phrase(code)
            if composed:
                pinyin.append(composed)
        completions = self.wubi_completions(code) if "wubi" in methods else []
        # Reserve first-page space for prefix matches even for a valid Pinyin syllable.
        words = wubi + pinyin[:3] + completions[:5] + pinyin[3:] + completions[5:]
        if "pinyin" in methods:
            partial = [word for _, word in self.partial_pinyin.get(code, ())]
            words = words[:3] + partial[:3] + words[3:] + partial[3:]
            initials = [word for _, word in self.pinyin_initials.get(code, ())]
            position = 9 if pinyin or partial else len(wubi)
            words = words[:position] + initials[:3] + words[position:] + initials[3:]
        if fuzzy and "pinyin" in methods:
            alternatives = [entry for variant in self.fuzzy_codes.get(fuzzy_key(code), ())
                            if variant != code for entry in self.tables["pinyin"][variant]]
            alternatives.sort(key=lambda entry: -entry[0])
            extra = [word for _, word in alternatives]
            # Retain the familiar top choices and surface frequent fuzzy results early.
            words = words[:3] + extra[:3] + words[3:] + extra[3:]
        if "pinyin" in methods:
            mixed = self.mixed_spellings(code, fuzzy)
            position = 9 if len(code) <= 2 else 3
            words = words[:position] + mixed[:3] + words[position:] + mixed[3:]
        return words

    def candidates(self, code, mode="混输", fuzzy=False):
        if not code:
            return []
        with self._db_lock:
            return self._candidates_cached(code, mode, fuzzy)

    def _candidates_cached(self, code, mode, fuzzy):
        stamp = (self.db.total_changes, self._write_version)
        if stamp != self._candidate_stamp:
            self._candidate_cache.clear()
            self._candidate_stamp = stamp
        key = (code, mode, bool(fuzzy))
        cached = self._candidate_cache.get(key)
        if cached is not None:
            self._candidate_cache.pop(key)
            self._candidate_cache[key] = cached
            return list(cached)
        result = self._candidates_uncached(code, mode, fuzzy)
        # 计算过程中若写入了数据库，不缓存这次结果。
        if (self.db.total_changes, self._write_version) == stamp:
            self._candidate_cache[key] = tuple(result)
            while len(self._candidate_cache) > 256:
                self._candidate_cache.pop(next(iter(self._candidate_cache)))
        return result

    def _candidates_uncached(self, code, mode="混输", fuzzy=False, *, conn=None):
        db = conn or self.db
        words = self._base_words(code, mode, fuzzy)
        use_pinyin = mode in ("混输", "拼音")
        if use_pinyin:
            rows = db.execute("SELECT reading,word FROM phrases WHERE initial=? AND hits>=2 ORDER BY hits DESC,rowid DESC", (code[0],))
            personal = [word for reading, word in rows if matches_reading(code, reading, fuzzy)]
            if personal:
                words = [word for word in words if word not in personal]
                words = (words[:1] or [code]) + personal + words[1:]
        learned = db.execute("""SELECT word,pinned,hits FROM learned
            WHERE code=? ORDER BY pinned DESC,hits DESC, rowid""", (code,)).fetchall()
        preferred = [w for w, pin, hits in learned if (pin or hits >= 1)
                     and (mode == "混输" or w in words or pin)]
        pinned = [w for w, pin, _ in learned if pin]
        mode_recent = self.recent("mode/"+mode+"/"+code, conn=db)
        recent = mode_recent or self.recent(code, conn=db)
        latest = [recent] if recent in preferred else []
        shared = []
        if use_pinyin:
            rows = db.execute("""SELECT reading,word FROM shared_pinyin WHERE initial=?
                AND NOT EXISTS(SELECT 1 FROM options WHERE name=? || shared_pinyin.word)
                ORDER BY rowid DESC""", (code[0], "forget/"+code+"/"))
            shared = [word for reading, word in rows if matches_reading(code, reading, fuzzy)]
        exact, prefix = self._custom_matches(code, conn=db)
        overridden = {w for w, in db.execute("SELECT word FROM overridden_words")}
        allowed = set(exact) | set(prefix)
        ordered = [w for w in dict.fromkeys(pinned + exact + latest + shared + preferred + words)
                   if w not in overridden or w in allowed]
        ordered = self._place_custom_prefix(ordered, pinned + exact, prefix, len(code))
        # 自定义编码和拼音共享只决定初始位置。最终排序按当前编码独立学习。
        saved = self._saved_order(code, mode, conn=db)
        if not saved:
            # 旧词库中被自定义编码压住的最近选择，按原始顺序补一次。
            # 不写库，反复展开候选不会累加。
            if latest and mode_recent and recent in ordered:
                # 旧的普通候选不能挤掉精确自定义编码。自定义词间仍保留学习顺序。
                fixed = len(set(pinned)) if recent in allowed else len(set(pinned + exact))
                self._advance(ordered, recent, fixed)
            return ordered
        available = set(ordered)
        # 旧排序还没包含新加的精确编码时，先展示新词，后续仍按用户的选词顺序学习。
        missing = [] if set(exact).intersection(saved) else exact
        head = dict.fromkeys(w for w in pinned + missing + saved if w in available)
        return list(head) + [w for w in ordered if w not in head]

    def _saved_order(self, code, mode, *, conn=None):
        db = conn or self.db
        return [w for w, in db.execute(
            "SELECT word FROM candidate_order WHERE code=? AND mode=? ORDER BY position",
            (code, mode))]

    def _save_order(self, code, mode, words, *, conn=None):
        db = conn or self.db
        db.execute("DELETE FROM candidate_order WHERE code=? AND mode=?", (code, mode))
        db.executemany("INSERT INTO candidate_order(code,mode,word,position) VALUES(?,?,?,?)",
                       ((code, mode, word, i) for i, word in enumerate(words)))

    @staticmethod
    def _advance(words, word, fixed):
        index = words.index(word)
        if index > fixed:
            words[index - 1], words[index] = words[index], words[index - 1]
        return index

    def _custom_matches(self, code, *, conn=None):
        """精确编码在前。打到两个字母后，编码以已输入内容开头的词也算上。"""
        db = conn or self.db
        # 自定义编码只含小写英文字母，按主键范围查前缀，避免每次按键扫描整表。
        if len(code) == 1:
            rows = db.execute(
                "SELECT word,code FROM custom_words WHERE code=? ORDER BY rowid DESC", (code,))
        else:
            rows = db.execute(
                """SELECT word,code FROM custom_words WHERE code>=? AND code<?
                   ORDER BY length(code), rowid DESC""", (code, code + "{"))
        exact, prefix, seen = [], [], set()
        for word, stored in rows:
            if word in seen:
                continue
            seen.add(word)
            bucket = exact if stored == code else prefix
            if bucket is exact or len(prefix) < 6:
                bucket.append(word)
        return exact, prefix

    def _place_custom_prefix(self, ordered, lead, prefix, typed):
        if not prefix:
            return ordered
        lead = set(lead)
        prefix = [word for word in prefix if word not in lead]
        if not prefix:
            return ordered
        tail = [word for word in ordered if word not in prefix]
        if typed >= 4:
            head = 0
            for word in tail:
                if word not in lead:
                    break
                head += 1
            return tail[:head] + prefix + tail[head:]
        return tail[:1] + prefix + tail[1:]

    def _learn_on(self, conn, code, word, mode="混输", fuzzy=False):
        with conn:
            # 必须先读选择前的顺序，再更新命中次数及共享拼音，否则会跳到首位。
            old_order = self._saved_order(code, mode, conn=conn)
            words = self._candidates_uncached(code, mode, fuzzy, conn=conn)
            if word in words:
                pin = conn.execute("SELECT word FROM learned WHERE code=? AND pinned=1", (code,)).fetchone()
                fixed = int(bool(pin and words[0] == pin[0]))
                index = self._advance(words, word, fixed)
                # 只记受影响的前段；保留以前从后页逐次移上来的候选进度。
                end = max(index + 1, len(old_order))
                order = words[:end]
                if order != old_order:
                    self._save_order(code, mode, order, conn=conn)
            previous = self.recent(code, conn=conn)
            context = "mode/"+mode+"/"+code
            previous_mode = self.recent(context, conn=conn)
            old_hits = conn.execute("SELECT hits FROM learned WHERE code=? AND word=?", (code, word)).fetchone()
            old_shared = list(conn.execute("SELECT rowid,* FROM shared_pinyin WHERE word=?", (word,)))
            conn.execute("DELETE FROM options WHERE name=?", ("forget/"+code+"/"+word,))
            conn.execute("""INSERT INTO learned(code,word,hits) VALUES(?,?,1)
                ON CONFLICT(code,word) DO UPDATE SET hits=hits+1""", (code, word))
            conn.execute("INSERT OR REPLACE INTO recent_choices VALUES(?,?)", (code, word))
            conn.execute("INSERT OR REPLACE INTO recent_choices VALUES(?,?)", (context, word))
            if mode in ("混输", "拼音"):
                self._share(code, word, fuzzy, conn=conn)
        self._write_version += 1
        return code, word, previous, old_hits, old_shared, context, previous_mode, mode, old_order

    def learn(self, code, word, mode="混输", fuzzy=False):
        if self._learn_thread is not None and self._learn_thread.is_alive():
            self.flush_learning(timeout=2.0)
        with self._db_lock:
            return self._learn_on(self.db, code, word, mode, fuzzy)

    def _ensure_learn_worker(self):
        with self._db_lock:
            if self._learn_closed:
                return False
            if self._learn_thread is None or not self._learn_thread.is_alive():
                self._learn_thread = threading.Thread(
                    target=self._learn_worker_loop,
                    name="quick-input-learn",
                    daemon=True,
                )
                self._learn_thread.start()
            return True

    def _learn_worker_loop(self):
        while True:
            item = self._learn_queue.get()
            try:
                kind = item[0]
                if kind == "stop":
                    ev = item[1]
                    if ev is not None:
                        ev.set()
                    return
                if kind == "flush":
                    item[1].set()
                    continue
                _, code, word, mode, fuzzy, pending = item
                try:
                    with self._db_lock:
                        pending.result = self._learn_on(self.db, code, word, mode, fuzzy)
                except Exception as exc:
                    pending.error = exc
                    logging.exception("急速输入法后台学习写入失败")
                finally:
                    pending.done.set()
            finally:
                self._learn_queue.task_done()

    def learn_async(self, code, word, mode="混输", fuzzy=False):
        """把学习写库放进单一后台线程顺序执行，不阻塞界面线程。"""
        pending = PendingLearn()
        if not self._ensure_learn_worker():
            try:
                pending.result = self.learn(code, word, mode, fuzzy)
            except Exception as exc:
                pending.error = exc
            finally:
                pending.done.set()
            return pending
        self._learn_queue.put(("learn", code, word, mode, fuzzy, pending))
        return pending

    def flush_learning(self, timeout=2.0):
        """等待所有已排队的后台学习写盘完成。"""
        t = self._learn_thread
        if t is None or not t.is_alive():
            return True
        ev = threading.Event()
        self._learn_queue.put(("flush", ev))
        return bool(ev.wait(timeout))

    def close(self):
        """停掉后台学习线程并关闭数据库连接。"""
        with self._db_lock:
            self._learn_closed = True
            t = self._learn_thread
        if t is not None and t.is_alive():
            ev = threading.Event()
            self._learn_queue.put(("stop", ev))
            ev.wait(2.0)
            t.join(timeout=1.0)
        try:
            self.db.close()
        except Exception:
            pass

    def undo_choice(self, change):
        code, word, previous, old_hits, old_shared, context, previous_mode, mode, old_order = change
        with self.db:
            if self.recent(code) != word:
                return
            self._save_order(code, mode, old_order)
            if old_hits:
                self.db.execute("UPDATE learned SET hits=? WHERE code=? AND word=?", (*old_hits, code, word))
            else:
                self.db.execute("DELETE FROM learned WHERE code=? AND word=? AND pinned=0", (code, word))
            self.db.execute("DELETE FROM recent_choices WHERE context=?", (code,))
            if previous:
                self.db.execute("INSERT INTO recent_choices VALUES(?,?)", (code, previous))
            self.db.execute("DELETE FROM recent_choices WHERE context=?", (context,))
            if previous_mode:
                self.db.execute("INSERT INTO recent_choices VALUES(?,?)", (context, previous_mode))
            self.db.execute("DELETE FROM shared_pinyin WHERE word=?", (word,))
            self.db.executemany("INSERT OR IGNORE INTO shared_pinyin(rowid,initial,reading,word) VALUES(?,?,?,?)", old_shared)

    def pin(self, code, word):
        with self.db:
            self.db.execute("UPDATE learned SET pinned=0 WHERE code=?", (code,))
            self.db.execute("""INSERT INTO learned(code,word,pinned) VALUES(?,?,1)
                ON CONFLICT(code,word) DO UPDATE SET pinned=1""", (code, word))

    def forget(self, code, word):
        with self.db:
            self.db.execute("DELETE FROM custom_words WHERE code=? AND word=?", (code, word))
            self.db.execute("DELETE FROM learned WHERE code=? AND word=?", (code, word))
            self.db.execute("INSERT OR REPLACE INTO options VALUES(?,1)", ("forget/"+code+"/"+word,))
            self.db.execute("DELETE FROM candidate_order WHERE code=? AND word=?", (code, word))
            self.db.execute("DELETE FROM recent_choices WHERE (context=? OR context GLOB ?) AND word=?",
                            (code, "mode/*/"+code, word))

    def similar(self, char):
        shape = list(dict.fromkeys(c for group in SHAPES if char in group
                                   for c in group if c != char))
        sounds = sorted((entry for reading in self.readings.get(char, ())
                         for entry in self.tables["pinyin"][reading]
                         if len(entry[1]) == 1 and entry[1] != char), reverse=True)
        return shape, list(dict.fromkeys(word for _, word in sounds))
