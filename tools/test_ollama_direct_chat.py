import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt5 import sip
from PyQt5.QtWidgets import QApplication
from PIL import Image

from pages.page_ollama_chat import PageOllamaChat


class DirectChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with patch('utils.app_paths.app_root',return_value=temp.name):
            self.host = PageOllamaChat()
        self.addCleanup(sip.delete,self.host)
        self.addCleanup(self.host.shutdown)
        self.panel = self.host.direct_chat
        self.host.cb_model.addItem('test-model')
        self.host.cb_model.setCurrentText('test-model')
        self.host.tabs.setCurrentWidget(self.panel)

    def wait(self):
        deadline=time.monotonic()+5
        while self.panel.worker:
            self.app.processEvents()
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.005)

    def send(self,text):
        self.panel.composer.setPlainText(text)
        self.panel.send.click()
        self.wait()

    @staticmethod
    def response(*args):
        for text in ('模型','原文'):
            yield 'line',json.dumps({'message':{'content':text},'done':False})
        yield 'line',json.dumps({'message':{},'done':True})

    @patch('pages.ollama_direct_chat.network_events')
    def test_tab_and_unmodified_turns(self, network):
        self.assertEqual([self.host.tabs.tabText(i) for i in range(self.host.tabs.count())],
                         ['对话','Agent','配置','工作目录'])
        network.side_effect=self.response
        before=list(self.host.agent_panel.messages)
        self.send('  搜索这个词。 ')
        self.panel.clear_button.click()
        self.assertFalse(self.panel.chat.bubbles)
        self.send('继续')
        expected=[{'role':'user','content':'  搜索这个词。 '},{'role':'assistant','content':'模型原文'},
                  {'role':'user','content':'继续'}]
        self.assertEqual(network.call_args.args[2],{'model':'test-model','messages':expected,'stream':True})
        self.assertEqual(self.panel.chat.bubbles[-1].author.text(),'test-model')
        self.assertEqual(before,self.host.agent_panel.messages)
        self.panel.new_button.click()
        self.send('暂停')
        self.assertEqual(network.call_args.args[2]['messages'],[{'role':'user','content':'暂停'}])

    @patch('pages.ollama_direct_chat.network_events')
    def test_files_failure_retry(self,network):
        path=self.root/'说明.txt'
        path.write_text('文档原文',encoding='utf-8')
        image=self.root/'样图.png'
        Image.new('RGB',(12,12),'green').save(image)
        self.panel.add_files([path,image])
        network.return_value=iter([('http_error',(400,'model does not support images'))])
        self.send('看图和说明')
        self.assertFalse(self.panel.history)
        self.assertEqual(self.panel.paths,[path,image])
        self.assertEqual(self.panel.composer.toPlainText(),'看图和说明')
        self.assertIn('400',self.panel.status.text())
        network.side_effect=self.response
        self.panel.send.click()
        self.wait()
        message=network.call_args.args[2]['messages'][-1]
        self.assertEqual(len(message['images']),1)
        self.assertIn('文档原文',message['content'])
        self.assertEqual(self.panel.paths,[])

    @patch('pages.ollama_direct_chat.network_events')
    def test_stop(self,network):
        def wait_for_stop(url,timeout,payload,token):
            token.event.wait(3)
            token.check()
            yield 'line',b''
        network.side_effect=wait_for_stop
        self.panel.composer.setPlainText('保留草稿')
        self.panel.send.click()
        self.panel.stop.click()
        self.wait()
        self.assertIn('已停止',self.panel.status.text())
        self.assertFalse(self.panel.history)
        self.assertEqual(self.panel.composer.toPlainText(),'保留草稿')

    @patch('pages.ollama_direct_chat.network_events')
    def test_stop_mid_reply_keeps_visible_context(self,network):
        def partial(url,timeout,payload,token):
            yield 'line',json.dumps({'message':{'content':'第一段'}})
            token.event.wait(3)
            token.check()
        network.side_effect=partial
        self.panel.composer.setPlainText('写两段')
        self.panel.send.click()
        until=time.monotonic()+2
        while not self.panel.messages[-1]['text']:
            self.app.processEvents()
            self.assertLess(time.monotonic(),until)
            time.sleep(.005)
        self.panel.stop.click()
        self.wait()
        self.assertEqual(self.panel.history[-1]['content'],'第一段')
        self.assertEqual(self.panel.chat.bubbles[-1].body.text(),'第一段')


if __name__=='__main__':
    unittest.main()
