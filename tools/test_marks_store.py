# 网站收藏夹：网址、导入导出、侧栏补位。不创建主窗口。
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.marks_store import (
    MarksStore,
    import_status_line,
    normalize_http_url,
    read_chrome_profile,
    read_import_file,
    url_key,
)
from utils.user_prefs import fill_missing_side_keys


def _store(folder):
    return MarksStore(os.path.join(folder, "marks.json"))


class TestNormalize(unittest.TestCase):
    def test_rejects_schemes_before_prefix(self):
        for raw in (
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,hi",
            "https://user:pass@example.com/",
            "https://javascript:alert(1)",
            "file:///C:/a",
            "",
            "   ",
        ):
            self.assertEqual(normalize_http_url(raw), "", raw)

    def test_accepts_plain_host_and_localhost(self):
        self.assertEqual(normalize_http_url("example.com/a"), "https://example.com/a")
        self.assertEqual(normalize_http_url("http://localhost:8080/a"), "http://localhost:8080/a")
        kept = normalize_http_url("https://example.com/javascript")
        self.assertEqual(kept, "https://example.com/javascript")

    def test_url_key_drops_fragment_default_port_and_slash(self):
        self.assertEqual(
            url_key("https://Example.com:443/a/#x"),
            url_key("https://example.com/a"),
        )
        self.assertNotEqual(url_key("https://example.com/a"), url_key("https://example.com/b"))


class TestLibrary(unittest.TestCase):
    def test_roundtrip_keeps_identity_and_note(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            mark = store.add_bookmark("", "B站", "https://www.bilibili.com/", "看视频")
            folder_node = store.add_folder("", "工作")
            store.move([mark["id"]], folder_node["id"], None)
            text = json.dumps(store.export_document(), ensure_ascii=False)
            other = _store(folder)
            parsed = read_import_file(store.path)
            self.assertTrue(parsed.ok)
            other.load()
            result = other.commit_import(parsed, "replace", "", "")
            self.assertTrue(result.wrote)
            got = {n["title"]: n for n in other.export_document()["nodes"]}
            self.assertEqual(got["B站"]["id"], mark["id"])
            self.assertEqual(got["B站"]["parent"], folder_node["id"])
            self.assertEqual(got["B站"]["note"], "看视频")
            self.assertIn("B站", text)

    def test_same_folder_skips_other_folder_keeps(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            work = store.add_folder("", "工作")
            read = store.add_folder("", "待读")
            store.add_bookmark(work["id"], "示例", "https://example.com/")
            parsed = read_import_file(_write(folder, "one.html", _html("工作", "https://example.com/")))
            again = store.commit_import(parsed, "into_current", "", "")
            self.assertEqual(again.added, 0)
            self.assertGreaterEqual(again.skipped, 1)
            parsed2 = read_import_file(_write(folder, "two.html", _html("待读", "https://example.com/")))
            # 文件里的文件夹叫「待读」，和已有「待读」合并，网址放进待读而不是跳过。
            moved = store.commit_import(parsed2, "into_current", "", "")
            self.assertEqual(moved.added, 1)
            titles = [n["title"] for n in store.direct_bookmarks(read["id"])]
            self.assertIn("示例", titles)

    def test_reload_then_flush_keeps_replaced_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "marks.json")
            store = MarksStore(path)
            store.load()
            mark = store.add_bookmark("", "甲", "https://a.example/")
            store.set_note(mark["id"], "还没写盘的备注")
            other = MarksStore(os.path.join(folder, "b.json"))
            other.load()
            other.add_bookmark("", "乙", "https://b.example/")
            with open(other.path, "rb") as handle:
                blob = handle.read()
            with open(path, "wb") as handle:
                handle.write(blob)
            store.reload()
            store.flush_if_dirty()
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), blob)

    def test_schema_newer_is_quarantined_without_empty_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "marks.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"schema": 2, "nodes": [{"id": "abcd1234", "kind": "folder", "title": "新"}]}, handle)
            store = MarksStore(path)
            store.load()
            self.assertEqual(store.bookmark_count(), 0)
            self.assertFalse(os.path.isfile(path))
            quarantined = [name for name in os.listdir(folder) if name.startswith("marks.invalid.schema.")]
            self.assertEqual(len(quarantined), 1)
            store.flush_if_dirty()
            self.assertFalse(os.path.isfile(path))

    def test_undo_writes_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            store.add_bookmark("", "甲", "https://a.example/")
            store.add_bookmark("", "乙", "https://b.example/")
            self.assertTrue(store.undo())
            titles = [n["title"] for n in store.direct_bookmarks("")]
            self.assertEqual(titles, ["甲"])
            with open(store.path, "r", encoding="utf-8") as handle:
                text = handle.read()
            self.assertNotIn("b.example", text)

    def test_boot_wrapped_javascript_is_a_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            result = store.import_boot_sites(
                [{"name": "坏", "url": "https://javascript:alert(1)"}, {"name": "好", "url": "example.com/a"}],
                "",
            )
            self.assertEqual(result.added, 1)
            self.assertEqual(result.failed, 1)
            self.assertEqual(store.bookmark_count(), 1)

    def test_icon_heavy_html_imports_links_only(self):
        icon = "A" * 4000
        html = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<DL><p>
<DT><A HREF="https://example.com/one" ICON="%s">一</A>
<DT><A HREF="https://example.com/two">二</A>
<HR>
</DL><p>
""" % icon
        with tempfile.TemporaryDirectory() as folder:
            path = _write(folder, "icons.html", html)
            parsed = read_import_file(path)
            self.assertTrue(parsed.ok)
            store = _store(folder)
            store.load()
            result = store.commit_import(parsed, "into_current", "", "")
            self.assertEqual(result.added, 2)
            self.assertGreaterEqual(result.skipped, 1)
            blob = json.dumps(store.export_document(), ensure_ascii=False)
            self.assertNotIn(icon, blob)
            titles = sorted(n["title"] for n in store.direct_bookmarks(""))
            self.assertEqual(titles, ["一", "二"])

    def test_chrome_children(self):
        doc = {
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
                            ],
                        }
                    ],
                }
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            path = _write(folder, "Bookmarks", json.dumps(doc))
            parsed = read_import_file(path)
            self.assertTrue(parsed.ok)
            store = _store(folder)
            store.load()
            result = store.commit_import(parsed, "replace", "", "")
            self.assertEqual(result.added, 1)
            self.assertEqual(result.folders_new, 2)
            bar = store.child_folders("")[0]
            self.assertEqual(bar["title"], "书签栏")
            work = store.child_folders(bar["id"])[0]
            self.assertEqual(work["title"], "工作")
            self.assertEqual(store.direct_bookmarks(work["id"])[0]["url"], "https://example.com/")

    def test_chrome_drops_folders_without_links(self):
        doc = {
            "version": 1,
            "roots": {
                "bookmark_bar": {"name": "书签栏", "type": "folder", "children": []},
                "other": {
                    "name": "其他书签",
                    "type": "folder",
                    "children": [{
                        "name": "工作",
                        "type": "folder",
                        "children": [
                            {"name": "示例", "type": "url", "url": "https://example.com/a"},
                        ],
                    }],
                },
                "synced": {"name": "移动设备书签", "type": "folder", "children": []},
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            path = _write(folder, "Bookmarks", json.dumps(doc))
            parsed = read_import_file(path)
            self.assertTrue(parsed.ok)
            store = _store(folder)
            store.load()
            result = store.commit_import(parsed, "into_current", "", "")
            self.assertTrue(result.wrote)
            self.assertEqual(result.added, 1)
            titles = [item["title"] for item in store.child_folders("")]
            self.assertEqual(titles, ["其他书签"])
            work = store.child_folders(store.child_folders("")[0]["id"])[0]
            self.assertEqual(work["title"], "工作")
            self.assertEqual(store.direct_bookmarks(work["id"])[0]["title"], "示例")

    def test_chrome_profile_merges_account_and_local(self):
        account = {
            "roots": {
                "bookmark_bar": {
                    "name": "书签栏",
                    "type": "folder",
                    "children": [
                        {"name": "甲", "type": "url", "url": "https://a.example/"},
                        {"name": "丙", "type": "url", "url": "https://c.example/"},
                    ],
                },
                "other": {"name": "其他书签", "type": "folder", "children": []},
            }
        }
        local = {
            "roots": {
                "bookmark_bar": {
                    "name": "书签栏",
                    "type": "folder",
                    "children": [
                        {"name": "甲的副本", "type": "url", "url": "https://a.example/"},
                    ],
                },
                "other": {
                    "name": "其他书签",
                    "type": "folder",
                    "children": [{
                        "name": "工作",
                        "type": "folder",
                        "children": [
                            {"name": "乙", "type": "url", "url": "https://b.example/"},
                        ],
                    }],
                },
            }
        }
        with tempfile.TemporaryDirectory() as folder:
            _write(folder, "AccountBookmarks", json.dumps(account))
            _write(folder, "Bookmarks", json.dumps(local))
            _write(folder, "Bookmarks.bak", json.dumps({
                "roots": {
                    "bookmark_bar": {
                        "name": "书签栏",
                        "type": "folder",
                        "children": [
                            {"name": "旧", "type": "url", "url": "https://old.example/"},
                        ],
                    }
                }
            }))
            parsed = read_chrome_profile(folder)
            self.assertTrue(parsed.ok)
            found = _flat_marks(parsed.items)
            self.assertEqual(found, [
                (("书签栏", "甲"), "https://a.example/"),
                (("书签栏", "丙"), "https://c.example/"),
                (("其他书签", "工作", "乙"), "https://b.example/"),
            ])
            self.assertNotIn("https://old.example/", [url for _path, url in found])

    def test_chrome_profile_uses_bak_only_when_both_stores_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(read_chrome_profile(os.path.join(folder, "missing")).error, "chrome_missing")
            _write(folder, "Bookmarks.bak", json.dumps({
                "roots": {
                    "other": {
                        "name": "其他书签",
                        "type": "folder",
                        "children": [
                            {"name": "乙", "type": "url", "url": "https://b.example/"},
                        ],
                    }
                }
            }))
            parsed = read_chrome_profile(folder)
            self.assertEqual(_flat_marks(parsed.items), [
                (("其他书签", "乙"), "https://b.example/"),
            ])

    def test_paste_copies_skips_same_folder_url_and_keeps_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            work = store.add_folder("", "工作")
            store.add_bookmark(work["id"], "甲", "https://a.example/", "备注")
            other = store.add_folder("", "其他")
            store.add_bookmark(other["id"], "甲", "https://a.example/", "")
            added, skipped, folders = store.paste_copies(other["id"], [
                {"kind": "bookmark", "title": "甲", "url": "https://a.example/", "note": ""},
                {"kind": "bookmark", "title": "乙", "url": "https://b.example/", "note": "记"},
            ])
            self.assertEqual((added, skipped, folders), (1, 1, 0))
            titles = {item["title"]: item for item in store.direct_bookmarks(other["id"])}
            self.assertEqual(set(titles), {"甲", "乙"})
            self.assertEqual(titles["乙"]["note"], "记")
            added, skipped, folders = store.paste_copies("", [{
                "kind": "folder",
                "title": "工作",
                "children": [
                    {"kind": "bookmark", "title": "甲", "url": "https://a.example/", "note": "备注"},
                ],
            }])
            self.assertEqual((added, skipped, folders), (1, 0, 1))
            names = [item["title"] for item in store.child_folders("")]
            self.assertIn("工作 (2)", names)
            copied = next(item for item in store.child_folders("") if item["title"] == "工作 (2)")
            self.assertEqual(store.direct_bookmarks(copied["id"])[0]["note"], "备注")

    def test_empty_file_status_and_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            path = _write(folder, "empty.json", "\ufeff\n{\"schema\": 1, \"nodes\": []}\n")
            parsed = read_import_file(path)
            self.assertTrue(parsed.ok)
            self.assertFalse(parsed.has_nodes)
            line = import_status_line(
                mode="into_current", wrapper="", added=0, skipped=0, failed=0,
                folders_new=0, capped=False, empty=True,
            )
            self.assertEqual(line, "加入 0，跳过 0，失败 0。文件里没有收藏。")

    def test_too_big_and_status_folder_count(self):
        with tempfile.TemporaryDirectory() as folder:
            path = _write(folder, "big.html", "<html></html>")
            parsed = read_import_file(path, max_bytes=4)
            self.assertEqual(parsed.error, "too_big")
            line = import_status_line(
                mode="new_folder", wrapper="导入 2026-12-07 15-04",
                added=12, skipped=3, failed=1, folders_new=4, capped=False, empty=False,
            )
            self.assertEqual(
                line,
                "已放入「导入 2026-12-07 15-04」：加入 12，跳过 3，失败 1，新建文件夹 4。",
            )

    def test_html_roundtrip_keeps_note_not_id(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            group = store.add_folder("", "工作")
            mark = store.add_bookmark(group["id"], "示例", "https://example.com/", "备注")
            html = store.export_html()
            self.assertIn("NETSCAPE-Bookmark-file-1", html)
            self.assertNotIn("ICON", html)
            other = _store(folder)
            other.load()
            parsed = read_import_file(_write(folder, "out.html", html))
            other.commit_import(parsed, "replace", "", "")
            got = other.direct_bookmarks(other.child_folders("")[0]["id"])[0]
            self.assertEqual(got["title"], "示例")
            self.assertEqual(got["note"], "备注")
            self.assertNotEqual(got["id"], mark["id"])
            self.assertEqual(got["created"], mark["created"])

    def test_update_item_is_one_undo_and_skips_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            store = _store(folder)
            store.load()
            group = store.add_folder("", "工作")
            mark = store.add_bookmark(group["id"], "示例", "https://example.com/a", "备注")
            other = store.add_bookmark(group["id"], "另一个", "https://example.com/c", "")
            self.assertTrue(store.update_item(mark["id"], "新名字", "https://example.com/b", "改过"))
            node = store.get(mark["id"])
            self.assertEqual(node["title"], "新名字")
            self.assertEqual(node["url"], "https://example.com/b")
            self.assertEqual(node["note"], "改过")
            self.assertFalse(store.update_item(mark["id"], "新名字", "https://example.com/b", "改过"))
            self.assertTrue(store.undo())
            node = store.get(mark["id"])
            self.assertEqual(node["title"], "示例")
            self.assertEqual(node["note"], "备注")
            with self.assertRaises(ValueError):
                store.update_item(mark["id"], "  ")
            with self.assertRaises(ValueError):
                store.update_item(mark["id"], "示例", "javascript:alert(1)")
            with self.assertRaises(ValueError):
                store.update_item(mark["id"], "示例", "https://example.com/c")
            self.assertEqual(store.get(mark["id"])["url"], "https://example.com/a")
            self.assertEqual(store.get(other["id"])["title"], "另一个")
            self.assertTrue(store.update_item(group["id"], "项目"))
            self.assertEqual(store.get(group["id"])["title"], "项目")
            self.assertFalse(store.update_item(group["id"], "项目"))


class TestSideOrder(unittest.TestCase):
    def test_marks_lands_under_boot_even_if_paste_moved(self):
        valid = ["@hdr:assistant", "boot", "img_proc", "paste"]
        default = ["@hdr:assistant", "boot", "marks", "paste", "img_proc"]
        got = fill_missing_side_keys(valid, default, {"ben3": "ollama"})
        self.assertEqual(got[got.index("boot") + 1], "marks")
        self.assertLess(got.index("img_proc"), got.index("paste"))

    def test_existing_marks_stays_put(self):
        valid = ["paste", "boot", "marks"]
        default = ["boot", "marks", "paste"]
        self.assertEqual(fill_missing_side_keys(valid, default, {"ben3": "ollama"}), valid)

    def test_ben3_still_inserts_before_ollama(self):
        valid = ["ollama", "boot"]
        default = ["boot", "marks", "ben3", "ollama"]
        got = fill_missing_side_keys(valid, default, {"ben3": "ollama"})
        self.assertLess(got.index("ben3"), got.index("ollama"))
        self.assertEqual(got[got.index("boot") + 1], "marks")

    def test_factory_menu_order(self):
        from utils.user_prefs import DEFAULT_SIDE_ORDER, default_prefs
        expected = [
            "quick_input", "download", "fast", "shot", "region_rec",
            "@hdr:assistant", "boot", "paste", "img_proc", "media", "points", "ratio", "text_edit", "google_translate", "custom_keys",
            "@hdr:tool", "yun", "tz_fx", "prompt", "sub_usage",
        ]
        self.assertEqual(list(DEFAULT_SIDE_ORDER), expected)
        self.assertEqual(default_prefs()["ui"]["side_order"], expected)
        marks = default_prefs()["marks"]
        self.assertEqual(set(marks), {"last_folder", "import_mode", "expanded"})
        self.assertEqual(marks["import_mode"], "into_current")
        self.assertEqual(marks["expanded"], [])


def _flat_marks(items):
    found = []

    def walk(nodes, prefix):
        for node in nodes:
            path = prefix + (node.title,)
            if node.kind == "bookmark":
                found.append((path, node.url))
            else:
                walk(node.children, path)

    walk(items, ())
    return found


def _write(folder, name, text):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _html(folder_name, url):
    return (
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>\n<DL><p>\n"
        "<DT><H3>%s</H3>\n<DL><p>\n"
        "<DT><A HREF=\"%s\">示例</A>\n"
        "</DL><p>\n</DL><p>\n" % (folder_name, url)
    )


if __name__ == "__main__":
    unittest.main()
