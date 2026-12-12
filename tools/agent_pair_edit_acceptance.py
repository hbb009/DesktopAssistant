"""Run the two-turn Agent chat against a real local Ollama model."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PyQt5.QtWidgets import QApplication, QWidget
from Agent.agent_chat_panel import AgentChatPanel
from Agent.agent_core.pair_edit import DRAFT, REPORT, spans


def send(app, panel, text):
    previous = panel.store.root if panel.store else None
    panel.composer.setPlainText(text)
    panel.send_button.click()
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        app.processEvents()
        if not panel.busy and not panel.after:
            if panel.store and panel.store.root != previous:
                state = panel.store.read_json('state.json')
                assert state['status'] == 'completed', state
                return panel.store
            raise AssertionError(panel.messages[-1]['text'])
        time.sleep(.02)
    raise TimeoutError(text)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--base', default='http://127.0.0.1:11434')
    parser.add_argument('--work', type=Path)
    args = parser.parse_args()
    app = QApplication([])
    with tempfile.TemporaryDirectory(dir=args.work) as directory:
        root = Path(directory)
        materials = root / '文档'
        materials.mkdir()
        a, b = materials / 'Z参考稿.txt', materials / 'A待改稿.txt'
        a.write_bytes('统一术语为“服务台”。\r\n\r\n服务台每天九点开放。'.encode())
        b.write_bytes('欢迎来到咨询处。\r\n\r\n咨询处每天九点开放。\r\n\r\n请保管好票据。\r\n'.encode())
        before = [p.read_bytes() for p in (a, b)]
        host = QWidget()
        host._article_dir = lambda: str(materials)
        host._model_name = lambda: args.model
        host._base = lambda: args.base
        host._using_api = lambda: False
        host._chat_worker = None
        panel = AgentChatPanel(host, root / 'tasks')
        try:
            panel.append_files([a, b])
            first = send(app, panel, '比较两份文档，按第一份的术语改写第二份，将咨询处统一称为服务台，另存一份。')
            report = first.path('outputs/' + REPORT).read_text(encoding='utf-8')
            draft = first.path('outputs/' + DRAFT).read_bytes()
            assert '咨询处' in report and '服务台' in report, report
            assert '服务台' in draft.decode() and '咨询处' not in draft.decode(), draft
            assert [Path(s['original']) for s in first.read_json('manifests/sources.json')] == [a, b]
            print('PASS comparison, terminology, attachment order and separate draft', flush=True)
            panel.reload_from_disk()
            second = send(app, panel, '只改第二段')
            revised = second.path('outputs/' + DRAFT).read_bytes()
            old = draft.decode()
            new = revised.decode()
            left, right = spans(old, '.txt')[1]
            a2, b2 = spans(new, '.txt')[1]
            assert old[:left] == new[:a2] and old[right:] == new[b2:]
            assert old[left:right] != new[a2:b2]
            assert len(spans(old, '.txt')) == len(spans(new, '.txt')) == 3
            assert [p.read_bytes() for p in (a, b)] == before
            for task, expected in [(first, draft), (second, revised)]:
                assert (materials / 'Agent成果' / task.root.name / DRAFT).read_bytes() == expected
            print('PASS restored chat, second paragraph changed, other bytes and both originals preserved', flush=True)
        finally:
            panel.shutdown()
            panel.close()


if __name__ == '__main__':
    main()
