"""Isolated Deep Agents planning entry point. Input and output are UTF-8 JSON."""
import json
import sys

from deepagents import create_deep_agent
from langchain.agents.middleware import wrap_model_call
from langchain_core.messages import SystemMessage
from langchain_ollama import ChatOllama


SYSTEM = """根据用户原话和按顺序提供的两个文件名规划文档任务。文件名仅用于识别材料。
要求比较两份稿件并依照比较结果编辑其中一份时，action=compare_rewrite，
target=要改写的文件编号（1或2）。例如“比较两份，按第一份改写第二份”应选2；
“参考第二份修改第一份”应选1。没有说清修改哪份时 action=clarify。
一般讨论、仅比较、禁止改写或仅询问如何操作时 action=other。
只返回包含action和target的JSON对象。clarify和other的target为0。"""

SCHEMA = {'type': 'object', 'properties': {
    'action': {'type': 'string', 'enum': ['compare_rewrite', 'clarify', 'other']},
    'target': {'type': 'integer', 'enum': [0, 1, 2]}},
    'additionalProperties': False, 'required': ['action', 'target']}


@wrap_model_call
def planning_only(request, handler):
    # Execution belongs to the desktop task engine. A structured decision also
    # works on Ollama completion models without native tool calling.
    return handler(request.override(tools=[], system_message=SystemMessage(content=SYSTEM)))


def main():
    data = json.load(sys.stdin.buffer)
    model = ChatOllama(model=data['model'], base_url=data['base_url'], temperature=0,
                       num_ctx=data['num_ctx'], num_predict=256, format=SCHEMA)
    graph = create_deep_agent(model=model, middleware=[planning_only])
    message = json.dumps({'文件1': data['files'][0], '文件2': data['files'][1],
                          '用户要求': data['instruction']}, ensure_ascii=False)
    state = graph.invoke({'messages': [('user', message)]}, {'recursion_limit': 8})
    reply = state['messages'][-1]
    if reply.response_metadata.get('done_reason') == 'length':
        raise ValueError('模型返回了不完整的计划')
    plan = json.loads(reply.text)
    sys.stdout.buffer.write(json.dumps(plan).encode('utf-8'))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.stderr.buffer.write(str(exc).encode('utf-8', 'replace'))
        sys.exit(1)
