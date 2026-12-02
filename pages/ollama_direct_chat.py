"""Chat with the selected Ollama model using only the user's conversation."""
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from PyQt5.QtCore import QTimer, QUrl, Qt
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)

from Agent.agent_chat_bubbles import BubbleTranscript
from Agent.agent_chat_panel import AttachmentDropButton, Composer
from Agent.agent_task_panel import TaskWorker
from Agent.agent_core.adapters.documents import read_document
from Agent.agent_core.errors import Cancelled
from Agent.agent_core.image_prompts import DOCUMENT_EXTENSIONS, IMAGE_EXTENSIONS, encode_image
from Agent.agent_core.transport import network_events
from styles.style_all import apply_btn_download, apply_medium_button


CHAT_SUBDIR = 'ollama_chat'
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SEP_RE = re.compile(
    r'^-------- (用户|助手) · (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?: · (.+?))? --------\s*$'
)


def ollama_chat_dir(directory=None):
    if directory:
        d = directory
    else:
        from utils.app_paths import userdata_dir
        d = os.path.join(userdata_dir(), CHAT_SUBDIR)
    os.makedirs(d, exist_ok=True)
    return d


def safe_filename_part(text, max_len=24):
    text = (text or '').strip()
    if text:
        text = text.splitlines()[0].strip()
    text = _UNSAFE.sub('-', text)
    text = re.sub(r'\s+', ' ', text).strip(' .')
    if not text:
        return '对话'
    return (text[:max_len].rstrip(' .') or '对话')


def make_chat_filename(started, model, title, directory):
    stamp = started.strftime('%Y%m%d_%H%M%S')
    base = f'{stamp}_{safe_filename_part(model or "model", 32)}_{safe_filename_part(title or "对话", 24)}'
    path = os.path.join(directory, base + '.txt')
    if not os.path.exists(path):
        return path
    n = 2
    while True:
        path = os.path.join(directory, f'{base}_{n}.txt')
        if not os.path.exists(path):
            return path
        n += 1


def _started_text(started):
    if isinstance(started, datetime):
        return started.strftime('%Y-%m-%d %H:%M:%S')
    return started or ''


def format_chat_text(started, model, turns):
    lines = [
        '# Desktop Assistant 对话记录',
        f'# 开始：{_started_text(started)}',
        f'# 模型：{model or ""}',
        '',
    ]
    for turn in turns:
        role = '用户' if turn.get('role') == 'user' else '助手'
        when = turn.get('time') or ''
        author = (turn.get('author') or '').strip()
        if role == '助手' and author:
            header = f'-------- {role} · {when} · {author} --------'
        else:
            header = f'-------- {role} · {when} --------'
        lines.append(header)
        lines.append(turn.get('content') or '')
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def parse_chat_text(text):
    started, model = '', ''
    lines = text.splitlines()
    i = 0
    while i < len(lines) and (lines[i].startswith('#') or not lines[i].strip()):
        line = lines[i]
        if line.startswith('# 开始：'):
            started = line.split('：', 1)[1].strip()
        elif line.startswith('# 模型：'):
            model = line.split('：', 1)[1].strip()
        i += 1
    turns, current, body = [], None, []

    def flush():
        if current is None:
            return
        current['content'] = '\n'.join(body).rstrip('\n')
        turns.append(current)

    for line in lines[i:]:
        match = _SEP_RE.match(line)
        if match:
            flush()
            current = {
                'role': 'user' if match.group(1) == '用户' else 'assistant',
                'time': match.group(2),
                'author': (match.group(3) or '').strip(),
            }
            body = []
        elif current is not None:
            body.append(line)
    flush()
    return {'started': started, 'model': model, 'turns': turns}


def atomic_write_text(path, text):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.tmp_ollama_chat_', suffix='.txt', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def save_chat(path, started, model, turns):
    atomic_write_text(path, format_chat_text(started, model, turns))
    return path


def load_chat(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return parse_chat_text(fh.read())


def list_chat_files(directory=None):
    folder = ollama_chat_dir(directory)
    files = []
    for name in os.listdir(folder):
        if not name.endswith('.txt') or name.startswith('.'):
            continue
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            files.append(path)
    files.sort(key=lambda item: os.path.getmtime(item), reverse=True)
    return files


def chat_list_label(path):
    try:
        data = load_chat(path)
        title = ''
        for turn in data['turns']:
            if turn['role'] == 'user' and (turn.get('content') or '').strip():
                title = turn['content'].strip().splitlines()[0]
                if len(title) > 36:
                    title = title[:36] + '…'
                break
        parts = [part for part in (data.get('started') or '', data.get('model') or '', title) if part]
        return '  ·  '.join(parts) if parts else os.path.basename(path)
    except Exception:
        return os.path.basename(path)


def parse_started(text):
    try:
        return datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
    except Exception:
        return None


def send_turn(base, model, history, text, paths, token, emit):
    parts = [text] if text else []
    images = []
    for path in paths:
        token.check()
        if path.suffix.lower() in IMAGE_EXTENSIONS:
            images.append(encode_image(path))
        else:
            _, _, body = read_document(path, cancellation=token)
            parts.append(f'【附件：{path.name}】\n{body}')
    user = {'role':'user', 'content':'\n\n'.join(parts)}
    if images:
        user['images'] = images
    request = {'model':model, 'messages':[*history, user], 'stream':True}
    has_content = False
    try:
        for kind, value in network_events(urlsplit(base), 300, request, token):
            if kind == 'http_error':
                status, detail = value
                raise ValueError(f'Ollama HTTP {status}：{detail}')
            if kind != 'line':
                continue
            data = json.loads(value)
            if data.get('error'):
                raise ValueError(data['error'])
            message = data.get('message', {})
            if message.get('content'):
                emit(message['content'])
                has_content = True
            if data.get('done'):
                return user
    except Cancelled:
        if has_content:
            return user
        raise
    raise ValueError('Ollama 连接已中断，本轮可以重新发送。')


class ChatHistoryDialog(QDialog):
    def __init__(self, parent, directory):
        super().__init__(parent)
        self.directory = directory
        self.selected = None
        self.setWindowTitle('对话记录')
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self.accept_item)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.open_button = apply_medium_button(QPushButton('打开'))
        self.open_button.clicked.connect(self.accept_item)
        self.folder_button = apply_medium_button(QPushButton('打开目录'))
        self.folder_button.clicked.connect(self.open_folder)
        close_button = apply_medium_button(QPushButton('关闭'))
        close_button.clicked.connect(self.reject)
        row.addWidget(self.open_button)
        row.addWidget(self.folder_button)
        row.addStretch(1)
        row.addWidget(close_button)
        layout.addLayout(row)
        self.reload()

    def reload(self):
        self.list.clear()
        files = list_chat_files(self.directory)
        if not files:
            item = QListWidgetItem('暂无对话记录')
            item.setFlags(Qt.NoItemFlags)
            self.list.addItem(item)
            self.open_button.setEnabled(False)
            return
        self.open_button.setEnabled(True)
        for path in files:
            item = QListWidgetItem(chat_list_label(path))
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)
            self.list.addItem(item)
        self.list.setCurrentRow(0)

    def current_path(self):
        item = self.list.currentItem()
        if item is None:
            return None
        return item.data(Qt.UserRole)

    def accept_item(self, *_):
        path = self.current_path()
        if not path:
            return
        self.selected = path
        self.accept()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.directory))


class DirectChatPanel(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.history = []
        self.messages = []
        self.visible_from = 0
        self.paths = []
        self.worker = None
        self.closing = False
        self.chat_path = None
        self.chat_started = None
        self.chat_model = ''
        self.chat_turns = []
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.model_label = QLabel()
        self.model_label.setTextFormat(Qt.PlainText)
        header.addWidget(self.model_label, 1)
        self.new_button = apply_medium_button(QPushButton('新对话'))
        self.new_button.clicked.connect(self.new_chat)
        header.addWidget(self.new_button)
        self.clear_button = apply_medium_button(QPushButton('清屏'))
        self.clear_button.setToolTip('清空显示，保留本次对话上下文')
        self.clear_button.clicked.connect(self.clear_screen)
        header.addWidget(self.clear_button)
        self.history_button = apply_medium_button(QPushButton('历史'))
        self.history_button.setToolTip('查看并打开以往对话记录')
        self.history_button.clicked.connect(self.show_history)
        header.addWidget(self.history_button)
        layout.addLayout(header)
        self.chat = BubbleTranscript(self)
        layout.addWidget(self.chat, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.attach = AttachmentDropButton()
        self.attach.clicked.connect(self.choose_files)
        self.attach.files_dropped.connect(self.add_files)
        layout.addWidget(self.attach)
        row = QHBoxLayout()
        self.remove = QPushButton('清除附件')
        self.remove.clicked.connect(self.clear_files)
        row.addWidget(self.remove)
        self.files_label = QLabel()
        self.files_label.setTextFormat(Qt.PlainText)
        row.addWidget(self.files_label, 1)
        self.stop = QPushButton('停止')
        self.stop.clicked.connect(self.stop_reply)
        row.addWidget(self.stop)
        self.send = QPushButton('发送')
        self.send.clicked.connect(self.send_message)
        apply_btn_download(self.send)
        row.addWidget(self.send)
        layout.addLayout(row)
        self.composer = Composer(self)
        self.composer.setMinimumHeight(75)
        self.composer.setMaximumHeight(110)
        self.composer.setPlaceholderText('直接与 Ollama 对话。Enter 发送，Shift+Enter 换行。')
        layout.addWidget(self.composer)
        self.repaint_timer = QTimer(self)
        self.repaint_timer.setSingleShot(True)
        self.repaint_timer.timeout.connect(self.flush_reply)
        self.clear_files()
        self.sync_controls()
        host.cb_model.currentTextChanged.connect(self.show_model)
        host.rb_api.toggled.connect(self.show_model)
        self.show_model()

    def show_model(self, *_):
        name = '请在配置中选择本地 Ollama' if self.host._using_api() else self.host._model_name() or '未选择模型'
        self.model_label.setText(f'Ollama · {name}')

    def showEvent(self, event):
        super().showEvent(event)
        self.show_model()

    def sync_controls(self):
        idle = self.worker is None and not self.closing
        for widget in (self.new_button,self.clear_button,self.history_button,self.attach,self.remove,self.send):
            widget.setEnabled(idle)
        self.composer.setReadOnly(not idle)
        self.stop.setEnabled(not idle and not self.closing)

    def clear_screen(self):
        self.visible_from = len(self.messages)
        self.chat.set_messages([])

    def new_chat(self):
        self.history.clear()
        self.messages.clear()
        self.clear_screen()
        self.clear_files()
        self.composer.clear()
        self.status.clear()
        self.chat_path = None
        self.chat_started = None
        self.chat_model = ''
        self.chat_turns = []

    def choose_files(self):
        extensions = ' '.join('*'+ext for ext in sorted(DOCUMENT_EXTENSIONS | IMAGE_EXTENSIONS))
        paths,_ = QFileDialog.getOpenFileNames(self,'添加图片或文档','',f'图片和文档 ({extensions})')
        self.add_files(paths)

    def add_files(self, paths):
        skipped = []
        for name in paths:
            path = Path(name)
            if not path.is_file() or path.suffix.lower() not in DOCUMENT_EXTENSIONS | IMAGE_EXTENSIONS:
                skipped.append(path.name)
            elif path not in self.paths:
                self.paths.append(path)
        self.files_label.setText(f'已添加 {len(self.paths)} 个文件' if self.paths else '')
        self.files_label.setToolTip('\n'.join(map(str,self.paths)))
        self.remove.setVisible(bool(self.paths))
        if skipped:
            self.status.setText('无法添加：'+'、'.join(skipped))

    def clear_files(self):
        self.paths.clear()
        self.add_files([])

    def _now_text(self):
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    def _ensure_chat_file(self, model, title):
        if self.chat_path:
            return
        self.chat_started = datetime.now()
        self.chat_model = model or ''
        self.chat_path = make_chat_filename(self.chat_started, self.chat_model, title, ollama_chat_dir())

    def _save_chat(self):
        if not self.chat_path:
            return
        try:
            save_chat(self.chat_path, self.chat_started, self.chat_model, self.chat_turns)
        except Exception:
            self.status.setText('对话记录保存失败。')

    def _discard_pending_user(self):
        if self.chat_turns and self.chat_turns[-1]['role'] == 'user':
            self.chat_turns.pop()
        if not self.chat_path:
            return
        if self.chat_turns:
            self._save_chat()
            return
        try:
            os.remove(self.chat_path)
        except OSError:
            pass
        self.chat_path = None
        self.chat_started = None
        self.chat_model = ''

    def show_history(self):
        if self.worker or self.closing:
            return
        dialog = ChatHistoryDialog(self, ollama_chat_dir())
        if dialog.exec_() != QDialog.Accepted or not dialog.selected:
            return
        self.load_history(dialog.selected)

    def load_history(self, path):
        try:
            data = load_chat(path)
        except Exception as exc:
            self.status.setText(f'打开记录失败：{exc}')
            return
        turns = data.get('turns') or []
        self.chat_path = path
        self.chat_started = parse_started(data.get('started') or '') or datetime.now()
        self.chat_model = data.get('model') or ''
        self.chat_turns = list(turns)
        self.history = [{'role': turn['role'], 'content': turn.get('content') or ''} for turn in turns]
        self.messages = []
        for turn in turns:
            if turn['role'] == 'user':
                self.messages.append({'role': 'user', 'text': turn.get('content') or ''})
            else:
                self.messages.append({
                    'role': 'assistant',
                    'text': turn.get('content') or '',
                    'author': turn.get('author') or self.chat_model,
                })
        self.visible_from = 0
        self.chat.set_messages(self.messages)
        self.status.setText('已打开记录：' + chat_list_label(path))

    def send_message(self):
        text = self.composer.toPlainText()
        if self.worker or self.closing or (not text.strip() and not self.paths):
            return
        if self.host._using_api() or not self.host._model_name():
            self.status.setText('请先在配置中选择 Ollama 和本地模型。')
            return
        model, base = self.host._model_name(), self.host._base()
        paths, history = list(self.paths), list(self.history)
        shown = '\n'.join(filter(None,[text, '、'.join(p.name for p in paths)]))
        self.messages.extend([{'role':'user','text':shown},{'role':'assistant','text':'','author':model}])
        self.chat.set_messages(self.messages[self.visible_from:])
        self.status.setText('正在等待 Ollama 回复…')
        self._ensure_chat_file(model, shown)
        self.chat_turns.append({'role':'user', 'time': self._now_text(), 'content': shown})
        self._save_chat()
        self.worker = TaskWorker(lambda token,emit:send_turn(base,model,history,text,paths,token,emit),self)
        self.worker.event.connect(self.receive_piece)
        self.worker.result.connect(self.complete_reply)
        self.worker.error.connect(self.fail_reply)
        self.worker.finished.connect(self.finished)
        self.sync_controls()
        self.worker.start()

    def receive_piece(self, piece):
        if self.closing:
            return
        self.messages[-1]['text'] += piece
        if not self.repaint_timer.isActive():
            self.repaint_timer.start(60)

    def flush_reply(self):
        if self.messages and self.messages[-1]['role']=='assistant' and self.chat.bubbles:
            self.chat.update_last_text(self.messages[-1]['text'])

    def complete_reply(self, user):
        if self.closing:
            return
        answer = self.messages[-1]['text']
        if not answer:
            self.fail_reply('模型返回了空回复，可以重新发送。')
            return
        self.flush_reply()
        self.history.extend([user, {'role':'assistant','content':answer}])
        if self.chat_turns and self.chat_turns[-1]['role'] == 'user':
            content = user.get('content') if isinstance(user, dict) else None
            if content:
                self.chat_turns[-1]['content'] = content
        self.chat_turns.append({
            'role': 'assistant',
            'time': self._now_text(),
            'content': answer,
            'author': self.messages[-1].get('author') or self.chat_model,
        })
        self._save_chat()
        self.composer.clear()
        self.clear_files()
        self.status.setText('已停止，已生成的回复已保留。' if self.worker.token.event.is_set() else '')

    def fail_reply(self, error):
        if self.closing:
            return
        self.repaint_timer.stop()
        del self.messages[-2:]
        self.chat.set_messages(self.messages[self.visible_from:])
        self._discard_pending_user()
        self.status.setText('已停止，本轮输入已保留。' if self.worker.token.event.is_set() else str(error))

    def finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.sync_controls()
        if not self.closing:
            self.composer.setFocus()

    def stop_reply(self):
        if self.worker:
            self.worker.token.cancel()
            self.stop.setEnabled(False)

    def shutdown(self):
        self.closing = True
        self.repaint_timer.stop()
        if self.worker:
            self.worker.token.cancel()
            self.worker.wait()
        if self.chat_path and self.chat_turns:
            self._save_chat()
