"""Chat with the selected Ollama model using only the user's conversation."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from Agent.agent_chat_bubbles import BubbleTranscript
from Agent.agent_chat_panel import AttachmentDropButton, Composer
from Agent.agent_task_panel import TaskWorker
from Agent.agent_core.adapters.documents import read_document
from Agent.agent_core.errors import Cancelled
from Agent.agent_core.image_prompts import DOCUMENT_EXTENSIONS, IMAGE_EXTENSIONS, encode_image
from Agent.agent_core.transport import network_events
from styles.style_all import apply_btn_download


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
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.model_label = QLabel()
        self.model_label.setTextFormat(Qt.PlainText)
        header.addWidget(self.model_label, 1)
        self.new_button = QPushButton('新对话')
        self.new_button.clicked.connect(self.new_chat)
        header.addWidget(self.new_button)
        self.clear_button = QPushButton('清屏')
        self.clear_button.setToolTip('清空显示，保留本次对话上下文')
        self.clear_button.clicked.connect(self.clear_screen)
        header.addWidget(self.clear_button)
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
        for widget in (self.new_button,self.clear_button,self.attach,self.remove,self.send):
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
        self.composer.clear()
        self.clear_files()
        self.status.setText('已停止，已生成的回复已保留。' if self.worker.token.event.is_set() else '')

    def fail_reply(self, error):
        if self.closing:
            return
        self.repaint_timer.stop()
        del self.messages[-2:]
        self.chat.set_messages(self.messages[self.visible_from:])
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
