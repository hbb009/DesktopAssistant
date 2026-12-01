import base64
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PIL import Image
from PyQt5.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PyQt5.QtGui import QDragEnterEvent, QDropEvent
from PyQt5.QtWidgets import QApplication, QWidget

from Agent.agent_chat_panel import AgentChatPanel


class ImagePromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host = QWidget()
        self.host._article_dir = lambda: ''
        self.host._model_name = lambda: 'test-vision'
        self.host._base = lambda: 'http://localhost:11434'
        self.host._using_api = lambda: False
        self.host._chat_worker = None
        self.client = Mock()
        self.client.generate.return_value = '图片提示词'
        self.panel = AgentChatPanel(self.host, self.root/'tasks', lambda config: self.client)
        self.addCleanup(self.panel.shutdown)
        show = patch('Agent.agent_core.image_prompts.fetch_json', return_value={'capabilities':['vision']})
        self.show = show.start()
        self.addCleanup(show.stop)

    def image(self, name, color):
        path = self.root/name
        Image.new('RGB', (48,32), color).save(path)
        return path

    def send(self, text=''):
        self.panel.composer.setPlainText(text)
        self.panel.send_button.click()
        deadline = time.monotonic()+5
        while self.panel.busy:
            self.app.processEvents()
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.005)

    def test_drop_batch_and_language(self):
        red = self.image('红图.png', 'red')
        blue = self.image('另一张.webp', 'blue')
        doc = self.root/'笔记.txt'
        doc.write_text('笔记',encoding='utf-8')
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in (red, blue, red, doc)])
        button = self.panel.attach_button
        enter = QDragEnterEvent(QPoint(10,10),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)
        self.app.sendEvent(button,enter)
        self.assertTrue(enter.isAccepted())
        drop = QDropEvent(QPointF(10,10),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)
        self.app.sendEvent(button,drop)
        self.assertTrue(drop.isAccepted())
        self.assertEqual(3,self.panel.files.count())
        self.panel.prompt_language.setCurrentText('英文')
        self.send()
        self.assertEqual(2,self.client.generate.call_count)
        for call,channel in zip(self.client.generate.call_args_list,(0,2)):
            system,user=call.args[0]['messages']
            self.assertIn('英文',system['content'])
            self.assertIn('英文',user['content'])
            self.assertEqual(1,len(user['images']))
            with Image.open(io.BytesIO(base64.b64decode(user['images'][0]))) as img:
                self.assertGreater(img.getpixel((10,10))[channel],240)
        self.assertEqual([doc.name],[Path(self.panel.files.item(i).text()).name for i in range(self.panel.files.count())])
        answers=[m['text'].splitlines()[0] for m in self.panel.messages[-2:]]
        self.assertEqual([red.name,blue.name],answers)

    def test_picker_and_nonvision_retry(self):
        image = self.image('参考图.jpg','white')
        with patch('Agent.agent_chat_panel.QFileDialog.getOpenFileNames',return_value=([str(image)],'')) as picker:
            self.panel.attach_button.click()
        self.assertIn('*.jpg',picker.call_args.args[3])
        self.show.return_value={'capabilities':['completion']}
        self.send()
        self.client.generate.assert_not_called()
        self.assertIn('视觉模型',self.panel.messages[-1]['text'])
        self.assertEqual(self.panel.files.count(),1)
        self.show.return_value={'capabilities':['vision']}
        self.send('只用中文，突出构图')
        system,user=self.client.generate.call_args.args[0]['messages']
        self.assertIn('中英双语',system['content'])
        self.assertEqual('只用中文，突出构图',user['content'])
        self.assertEqual(0,self.panel.files.count())

    def test_bad_file_does_not_hide_next_result(self):
        bad=self.root/'坏图.png'
        bad.write_bytes(b'invalid')
        self.panel.append_files([bad,self.image('正常图.bmp','black')])
        self.send()
        self.assertIn('无法读取图片',self.panel.messages[-2]['text'])
        self.assertIn('正常图.bmp',self.panel.messages[-1]['text'])
        self.assertEqual(bad,Path(self.panel.files.item(0).text()))

if __name__ == '__main__':
    unittest.main()
