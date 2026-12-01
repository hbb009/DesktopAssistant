"""Recognize explicit web lookups and reuse the user's own search clues."""
import re


ASK_CLUES = '你记得哪些线索？可以直接发剧情、作品名、人名或关键词。'
_LOCAL = re.compile(r'https?://|工作目录|(?:当前|这个|该)目录|目录[中里内]|文件夹|附件|本地文件|(?:文件|文档|正文)[中里内]|搜索替换|\.(?:txt|md|docx?|pdf)\b|[A-Za-z]:[\\/]', re.I)
_NEGATED = re.compile(r'(?:不要|不用|不想|不许|别|禁止|无需)(?:再|去)?(?:上网|联网|网上|搜索|搜|查找)|(?:不要|不用|别)找')
_ONLINE = re.compile(r'(?:上网|联网|网上|全网|网络上|用必应|用百度)(?:帮我)?(?:搜索|查找|找|搜|查)|^(?:请|你|帮我|给我|再|能不能|可以)*(?:搜索|搜一下|搜搜)')
_WORK = r'(?:漫画|动漫|动画|电影|电视剧|小说|书名|歌名|游戏|作品)'
_IDENTIFY = re.compile(r'(?:找|查|搜|哪部|哪本|叫什[么麼]).{0,16}' + _WORK + '|' + _WORK + r'.{0,12}(?:叫什[么麼]|叫什么名字|是哪[部本])', re.S)
_REFERENCE = re.compile(
    r'(?:请|你|帮我|再|就|继续)*(?:按照?|根据|照着)(?:我说的|刚才的?|上面的?|这个|这些|那[个些])?'
    r'(?:情节|剧情|描述|线索|关键词)(?:帮我|再|去|来|上网|联网)*'
    r'(?:搜|找|查)(?:一[找搜查]|一下|找|搜|看)?(?:这[部本个]' + _WORK + r')?[啊吧呢。！？?!\s]*')
_SUBJECT = re.compile(r'(?:日本|国产|韩国|美国|中国)?' + _WORK)
_FILLER = re.compile(r'你|可以|能不能|能|请|帮我|给我|上网|联网|网上|想|要|找找|找一下|搜索|搜一下|查找|找|搜|一?[个部本首款]|这[个部本]|的')


def needs_clues(text):
    subject = _SUBJECT.search(text)
    if not subject:
        return False
    prefix = _FILLER.sub('', text[:subject.start()]).strip()
    return not prefix and not text[subject.end():].strip('么吗呢吧？?。！! ')


def allows_search(text):
    return not (_LOCAL.search(text) or _NEGATED.search(text))


def with_subject(clue, history):
    if len(history) >= 2 and history[-1]['text'] == ASK_CLUES:
        subject = _SUBJECT.search(history[-2]['text'])
        if subject and subject[0] not in clue:
            return subject[0] + ' ' + clue
    return clue


def search_intent(text, history):
    """Return a chat action for explicit lookups. Other requests use the model router."""
    text = text.strip()
    if not allows_search(text):
        return None
    if _REFERENCE.fullmatch(text):
        for index in range(len(history)-1, -1, -1):
            turn = history[index]
            if turn['role'] != 'user':
                continue
            clue = turn['text'].strip()
            if _REFERENCE.fullmatch(clue):
                continue
            if not allows_search(clue) or needs_clues(clue):
                break
            if (_ONLINE.search(clue) or _IDENTIFY.search(clue) or re.search(r'剧情|情节|讲的是|故事里',clue) or
                    (index and history[index-1].get('text') == ASK_CLUES)):
                return {'action': 'search', 'query': with_subject(clue, history[:index])}
            break
        return {'action': 'search_clues', 'message': ASK_CLUES}
    if re.search(r'^(?:请|帮我|给我|你)*(?:为什么|怎么知道|怎么找到|如何找到|换个|另外|不找|算了|写|改写|创作|翻译|总结|保存|优化)', text):
        return None
    if not (_ONLINE.search(text) or _IDENTIFY.search(text)):
        return None
    if needs_clues(text):
        return {'action': 'search_clues', 'message': ASK_CLUES}
    query = re.sub(r'^(?:请|你|可以|能不能|能|麻烦|帮我|给我)*(?:上网|联网|在网上|网上|全网)?(?:搜索|搜一下|查一下|找一下|搜搜|找找|查找)\s*[:：]?\s*', '', text)
    return {'action': 'search', 'query': with_subject(query or text, history)}
