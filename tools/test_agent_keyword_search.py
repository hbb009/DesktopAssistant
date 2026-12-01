import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt5.QtWidgets import QApplication, QWidget
from PyQt5 import sip

from Agent.agent_chat_panel import AgentChatPanel
from Agent.agent_core.search import ASK_CLUES, search_intent
from Agent.agent_core.dialogue import SEARCH, TASK, CONTINUE_TASK
from utils.ollama_chat import web_search


class SearchProviderTests(unittest.TestCase):
    @patch('utils.ollama_chat.requests.get')
    def test_chinese_results_and_bing_fallback(self, get):
        first = Mock(content='<li class="res-list"><h3><a href="https://example.org/a">作品名</a></h3><div class="res-desc">剧情线索</div></li>'.encode())
        get.return_value = first
        self.assertEqual('1. 作品名\nhttps://example.org/a\n剧情线索', web_search('剧情关键词'))
        self.assertEqual('https://www.so.com/s', get.call_args.args[0])
        empty = Mock(content=b'<html></html>')
        bing = Mock(text='<li class="b_algo"><h2><a href="https://example.org/b">候选</a></h2><p>说明</p></li>')
        get.side_effect = [empty, bing]
        self.assertIn('https://example.org/b', web_search('剧情关键词'))
        self.assertEqual('https://www.bing.com/search', get.call_args.args[0])


class SearchChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.host = QWidget()
        self.addCleanup(sip.delete,self.host)
        self.host._article_dir = lambda: ''
        self.host._base = lambda: 'http://localhost:11434'
        self.host._model_name = lambda: 'test'
        self.host._using_api = lambda: False
        self.host._chat_worker = None
        self.client = Mock()
        self.client.generate.return_value='第一条只是题材相似，现有摘要不足以确认。'
        self.panel = AgentChatPanel(self.host, Path(self.temp.name)/'tasks', lambda config: self.client)
        self.addCleanup(self.panel.shutdown)
        self.search = self.enter_search_mock()

    def enter_search_mock(self):
        stub = patch('utils.ollama_chat.web_search', return_value='1. 候选作品\nhttps://example.org/book\n这是一段搜索摘要。')
        self.addCleanup(stub.stop)
        return stub.start()

    def send(self, text):
        self.panel.composer.setPlainText(text)
        self.panel.send_button.click()
        deadline = time.monotonic() + 5
        while self.panel.busy:
            self.app.processEvents()
            if time.monotonic() >= deadline:
                self.fail('Agent worker did not finish')
            time.sleep(.005)
        return self.panel.messages[-1]['text']

    def test_lookup_without_directory_and_with_stale_pending(self):
        self.panel.pending = '帮我优化提示词'
        self.assertIn('不足以确认', self.send('帮我上网搜索 蓝色机器猫 道具口袋'))
        self.search.assert_called_once_with('蓝色机器猫 道具口袋')
        self.assertEqual('', self.panel.pending)
        self.client.generate.assert_called_once()
        self.assertIn('这是一段搜索摘要',self.client.generate.call_args.args[0]['messages'][-1]['content'])
        self.assertEqual(self.panel.messages[-1]['sources'][0]['url'],'https://example.org/book')

    def test_clues_and_reference(self):
        self.assertEqual(ASK_CLUES, self.send('你可以帮我上网找一个日本漫画么'))
        reply=self.client.generate.return_value
        self.client.generate.side_effect=[SEARCH,reply,reply]
        self.assertIn('不足以确认', self.send('蓝色机器猫从未来来，有一个装道具的口袋'))
        self.assertIn('不足以确认', self.send('你按这个情节找'))
        self.assertEqual(['日本漫画 蓝色机器猫从未来来，有一个装道具的口袋']*2,
                         [call.args[0] for call in self.search.call_args_list])

    def test_existing_chat_after_old_url_prompt(self):
        clue = '一个机器人照顾小学生的故事，你帮我找找这个漫画'
        self.panel.add_message('user', clue)
        self.panel.add_message('assistant', '把要保存的网站网址发给我，我会读取并保存到工作目录。')
        self.panel.pending = '不相关的旧任务\n补充：' + clue
        self.assertIn('不足以确认', self.send('按这个情节找'))
        self.search.assert_called_once_with(clue)

    def test_semantic_lookup_and_service_failure(self):
        self.client.generate.return_value = SEARCH
        self.search.return_value = '搜索失败：连接超时'
        self.assertEqual(self.search.return_value, self.send('蓝色机器猫最早出自哪一本连载？'))
        self.search.assert_called_once()
        self.client.generate.assert_called_once()

    def test_local_search_and_web_export(self):
        self.assertIsNone(search_intent('在工作目录中搜索漫画名', []))
        self.assertIsNone(search_intent('不要联网搜索这部漫画', []))
        self.assertIsNone(search_intent('把 https://example.org/a 保存成文本文件', []))
        value = {'action':'task','workflow':'web','mode':'page','urls':['https://example.org/a'],
                 'instruction':'保存正文','options':{'format':'txt'}}
        self.client.generate.side_effect = [TASK,json.dumps(value),json.dumps(value)]
        text = '把 https://example.org/a 保存成文本文件'
        self.assertIn('工作目录', self.send(text))
        self.panel.directory.setText(self.temp.name)
        with patch.object(self.panel, 'routed') as routed:
            self.send('继续')
        intent = routed.call_args.args[0]
        self.assertEqual(('web','page','txt'),(intent['workflow'],intent['mode'],intent['options']['format']))
        self.search.assert_not_called()

    def test_chat_uses_previous_answer_and_skips_directory_scan(self):
        self.panel.directory.setText(self.temp.name)
        self.client.generate.side_effect=['橙色是红色和黄色的混合。','Red and yellow make orange.']
        with patch('Agent.agent_chat_panel.inventory',side_effect=AssertionError('普通问答扫描了磁盘')):
            self.send('红色和黄色混合是什么颜色？')
            self.assertEqual('Red and yellow make orange.',self.send('把刚才的回答翻成英文。'))
        payload=self.client.generate.call_args.args[0]
        self.assertNotIn('format',payload)
        self.assertEqual([m['role'] for m in payload['messages']],['system','user','assistant','user'])
        self.assertIn('红色和黄色',payload['messages'][-2]['content'])
        self.search.assert_not_called()

    def test_topic_switch_and_task_supplement(self):
        self.panel.pending='保存这个网址'
        self.client.generate.return_value='12'
        self.assertEqual('12',self.send('7+5 等于多少？'))
        self.assertFalse(self.panel.pending)
        self.panel.pending='把 https://example.org/a 保存到工作目录'
        self.client.generate.side_effect=[CONTINUE_TASK,json.dumps({'action':'task','workflow':'web','mode':'page'})]
        self.assertIn('工作目录',self.send('用纯文本'))
        self.assertIn('https://example.org/a',self.panel.pending)
        self.assertIn('用纯文本',self.panel.pending)

    def test_new_question_after_search_clarification(self):
        self.assertEqual(ASK_CLUES,self.send('帮我找一部日本漫画'))
        self.client.generate.return_value='56'
        self.assertEqual('56',self.send('七乘以八等于几？'))
        self.search.assert_not_called()

    def test_long_description_yields_short_query_and_keeps_original_for_answer(self):
        text='帮我上网搜索一部动画。'+'一位邮差骑自行车穿过沙漠，把最后一封信送给灯塔管理员。'*3
        self.client.generate.side_effect=['动画 邮差 自行车 沙漠 灯塔','摘要里没有提到邮差，无法确定。']
        self.assertIn('无法确定',self.send(text))
        self.search.assert_called_once_with('动画 邮差 自行车 沙漠 灯塔')
        self.assertIn(text,self.client.generate.call_args.args[0]['messages'][-1]['content'])

    def test_fallback_preserves_sources(self):
        from Agent.agent_core.errors import RetryableError
        self.client.generate.side_effect=RetryableError('模型连接失败')
        self.assertIn('模型连接失败',self.send('上网搜索 蓝色机器猫'))
        self.assertEqual('候选作品',self.panel.messages[-1]['sources'][0]['title'])


if __name__ == '__main__':
    unittest.main()
