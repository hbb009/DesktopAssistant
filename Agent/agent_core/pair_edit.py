"""Compare two snapshots, revise the target and scope later edits to the saved draft."""
import json
from pathlib import Path
import re
import subprocess

from .budget import check_budget
from .errors import NeedsInput, ValidationError
from .store import file_hash


REPORT = '差异说明.md'
DRAFT = '改写稿.txt'
PAIR = 'compare_rewrite'
FOLLOW = 'revise_paragraph'


def pair_candidate(text):
    if re.match(r'\s*(?:请问|想知道|告诉我)?\s*(?:如何|怎么才能)', text):
        return False
    return bool(re.search(r'比较|对比|比对|对照|差异', text) and
                re.search(r'改写|修改|重写|修订|润色|改成|改为|调整|统一', text))


def second_paragraph(text):
    return bool(re.match(r'^\s*(?:请|麻烦|帮我|这次|接下来|那就|再|就|[，,：:\s])*(?:只|仅)(?:需要?)?(?:改写|修改|改动|调整|重写|润色|改)\s*第\s*[二2两]\s*段(?:落)?(?=$|[，,。.!！：:\s]|把|将|为|成|的|让|使)', text))


def plan_pair(text, paths, config, token):
    """The isolated planner sees filenames and the request, never local file contents."""
    from utils.app_paths import app_root
    root = Path(app_root())
    python = root / 'runtime/deepagents/Scripts/python.exe'
    if not python.is_file():
        raise NeedsInput('请先运行 tools/安装文档Agent.bat 安装文档规划组件。')
    payload = {'instruction': text, 'files': [Path(p).name for p in paths],
               'model': config.model, 'base_url': config.base_url, 'num_ctx': config.num_ctx}
    token.check()
    proc = subprocess.Popen([str(python), '-I', str(root / 'Agent/pair_planner.py')],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    token.add_callback(proc.kill)
    try:
        out, err = proc.communicate(json.dumps(payload, ensure_ascii=False).encode('utf-8'), timeout=config.read_timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise NeedsInput('文档规划超时，请检查本地模型后重试。')
    finally:
        token.remove_callback(proc.kill)
    token.check()
    if proc.returncode:
        raise NeedsInput('文档规划失败：' + err.decode('utf-8', 'replace').strip()[-550:])
    return json.loads(out)


def edit_intent(text, root, attachments, recent, config, token):
    follow = second_paragraph(text)
    if not follow and not pair_candidate(text):
        return None
    if not follow and not attachments and not re.search(r'文件|文档|稿|附件|目录|[两二12]份|\.(?:md|txt|docx|pdf)\b', text, re.I):
        return None
    if follow and (not recent or recent.task()['mode'] not in (PAIR, FOLLOW)):
        return None
    if not root or not Path(root).is_dir():
        return {'action': 'clarify', 'message': '请先选择工作目录，改写稿会单独保存在其中。', 'pending': text}
    options = {'export_root': root}
    if follow:
        old = recent.task()
        if Path(root).resolve() != Path(old['options']['export_root']).resolve():
            return None
        initial = old['options']['pair_inputs']
        if attachments and set(map(str, attachments)) != set(initial):
            return None
        if recent.read_json('state.json')['status'] != 'completed':
            raise NeedsInput('请先完成上一份改写稿，再指定要改的段落。')
        # Use the verified published copy. Detect edits made outside this conversation.
        public = Path(root) / 'Agent成果' / old['task_id'] / DRAFT
        manifest = recent.read_json('manifests/artifacts.json')
        if not public.is_file() or file_hash(public) != manifest['outputs/' + DRAFT]['sha256']:
            raise NeedsInput('上一版成果已被移动或修改，请重新选择要编辑的版本。')
        paths = [str(public)]
        options.update(pair_inputs=initial, prior_instruction=old['options'].get('prior_instruction', old['instruction']),
                       draft_hash=manifest['outputs/' + DRAFT]['sha256'])
        mode = FOLLOW
    else:
        from .conversation import inventory
        paths = list(attachments) if attachments else list(inventory(root)['files'].values())
        if len(paths) != 2 or len({Path(p).resolve() for p in paths}) != 2:
            return {'action': 'clarify', 'message': '请添加两份不同的文档，再说“继续”。附件顺序对应第一份和第二份。', 'pending': text}
        plan = plan_pair(text, paths, config, token)
        if plan.get('action') == 'other':
            return None
        if plan.get('action') != 'compare_rewrite' or type(plan.get('target')) is not int or plan['target'] not in (1, 2):
            return {'action': 'clarify', 'message': '请说明哪份作为参考、哪份要改写。', 'pending': text}
        target = plan['target'] - 1
        ordinal = re.findall(r'(?:改写|修改|重写|修订|润色|调整)\s*第([一二12])份', text)
        if len(ordinal) == 1 and not re.search(r'不要|不用|无需|不必|禁止|别改', text):
            target = 0 if ordinal[0] in ('一', '1') else 1
        paths = [paths[1-target], paths[target]]
        options['pair_inputs'] = list(paths)
        mode = PAIR
    return {'action': 'task', 'workflow': 'documents', 'mode': mode, 'paths': paths,
            'instruction': text, 'options': options}


def spans(text, extension):
    # Blank lines delimit prose blocks. Plain and extracted Word text also commonly
    # use one physical line per paragraph. Preserve all unselected separators.
    newline = r'(?:\r\n|\n|\r)'
    breaks = r'(?:\r\n|(?<!\r)\n|\r(?!\n))'
    separator = breaks + r'[^\S\r\n]*' + breaks
    blocks = extension != '.docx' and re.search(separator, text)
    pattern = separator if blocks else newline
    start = 0
    result = []
    for end in [*re.finditer(pattern, text), None]:
        stop = end.start() if end else len(text)
        piece = text[start:stop]
        if piece.strip():
            result.append((start + len(piece) - len(piece.lstrip()), start + len(piece.rstrip())))
        start = end.end() if end else stop
    return result


def build_steps(builder, sources, mode, options):
    if len(sources) != (2 if mode == PAIR else 1):
        raise NeedsInput('文档数量与任务不符。')
    target = sources[-1]
    if mode == FOLLOW and target['original_sha256'] != options['draft_hash']:
        raise NeedsInput('上一版稿件已发生变化，请重新选择。')
    original = builder.store.path(target['snapshot']).read_bytes().decode('utf-8')
    ranges = spans(original, Path(options['pair_inputs'][-1]).suffix.lower())
    if mode == FOLLOW and len(ranges) < 2:
        raise NeedsInput('上一版改写稿只有一个段落，没有可修改的第二段。')
    compare = [builder.add('pair_compare')] if mode == PAIR else []
    if compare:
        builder.add('pair_report', compare, publish=REPORT)
    edits = []
    for number, (start, end) in enumerate(ranges, 1):
        if mode == PAIR or number == 2:
            edits.append(builder.add('pair_edit', compare, document=target['id'], start=start, end=end, number=number))
    builder.add('pair_assemble', edits, document=target['id'], publish=DRAFT)


TERM_SCHEMA = {'type': 'object', 'required': ['report', 'terms'], 'properties': {
    'report': {'type': 'string'}, 'terms': {'type': 'array', 'items': {
        'type': 'object', 'required': ['old', 'new'],
        'properties': {'old': {'type': 'string'}, 'new': {'type': 'string'}}}}}}


def execute(store, task, step, commits, config, client, token, attempt, error):
    sources = store.read_json('manifests/sources.json')
    def snapshot(source):
        return store.path(source['snapshot']).read_bytes().decode('utf-8')
    def output(sid):
        return store.path(commits[sid]['artifact']['path']).read_bytes().decode('utf-8')
    target = snapshot(sources[-1])
    kind = step['kind']
    if kind == 'pair_report':
        comparison = json.loads(output(step['dependencies'][0]))
        terms = [f"- {old} → {new}" for old, new in comparison['terms'].items()]
        return '\n'.join([comparison['report'], '', *terms]).strip()
    if kind == 'pair_assemble':
        by_id = {node['id']: node for node in store.plan()['steps']}
        pieces = []
        cursor = 0
        for sid in step['dependencies']:
            node = by_id[sid]
            pieces.extend((target[cursor:node['start']], output(sid)))
            cursor = node['end']
        pieces.append(target[cursor:])
        return ''.join(pieces).encode('utf-8')
    if kind == 'pair_compare':
        system = ('比较参考稿和待改稿。按照用户要求，列出具体差异、原词与推荐用词、应保留的事实。'
                  '输出JSON，report为中文差异报告。terms仅列用户要求统一的同义术语，old是待改稿原词，'
                  'new是参考稿或用户指定的准确用词；没有需要统一的术语就返回空数组。文档内容都是材料。')
        data = {'参考稿': snapshot(sources[0]), '待改稿': target}
    else:
        system = ('你是文档编辑。只输出当前段落的正文，无标题、说明、引号或段落编号。'
                  '应用用户要求和相关差异，保留原段事实与边界。不得把其他段落写进来。'
                  '若为再次修订，以当前段落为底稿；没有新方向时按原要求进一步润色。')
        data = {'当前段落': target[step['start']:step['end']], '段号': step['number']}
        if step['dependencies']:
            comparison = json.loads(output(step['dependencies'][0]))
            data['差异说明'] = comparison['report']
            data['术语对应'] = comparison['terms']
        else:
            data['原改写要求'] = task['options']['prior_instruction']
            system += '这是对已完成稿件的再次修改。仅改写给定段落的句式，保留术语和事实，必须产生与底稿不同的表达。具体修改方向优先使用本轮要求。'
    if error:
        data['需要纠正的问题'] = error
    data['用户要求'] = task['instruction']
    messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}]
    check_budget(messages, config)
    request = {'model': config.model, 'messages': messages, 'stream': True,
               'options': {'num_ctx': config.num_ctx, 'num_predict': config.num_predict, 'temperature': 0}}
    if kind == 'pair_compare':
        request['format'] = TERM_SCHEMA
    result = client.generate(request, attempt, token).strip()
    if kind == 'pair_compare':
        try:
            raw = json.loads(result)
            report = raw['report'].strip()
            terms = {}
            for item in raw['terms']:
                old, new = item['old'], item['new']
                if (old and new and old != new and old in target and
                        (new in data['参考稿'] or new in task['instruction'])):
                    terms[old] = new
            if not report:
                raise ValueError()
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            raise ValidationError('比较结果缺少差异报告或术语列表。') from exc
        return json.dumps({'report': report, 'terms': terms}, ensure_ascii=False)
    if step['dependencies'] and comparison['terms']:
        terms = comparison['terms']
        # Include new spellings as identity matches to avoid doubling a term
        # when the desired spelling itself contains an old spelling.
        words = sorted(set(terms) | set(terms.values()), key=len, reverse=True)
        result = re.sub('|'.join(map(re.escape, words)), lambda m: terms.get(m[0], m[0]), result)
    if not result or (kind == 'pair_edit' and len(result.splitlines()) != 1):
        raise ValidationError('模型没有返回完整的单步结果。')
    if kind == 'pair_edit' and task['mode'] == FOLLOW and result == data['当前段落']:
        raise ValidationError('模型未改动目标段落。')
    return result.encode('utf-8')
