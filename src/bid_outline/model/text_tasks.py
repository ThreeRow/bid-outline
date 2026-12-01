"""Self-contained plain-text instructions and small output conventions."""
from dataclasses import dataclass, replace
from pathlib import Path
import re

REPLY_MARKER = re.compile(r'(?m)^[ \t]*【回复】[ \t]*[：:]?[ \t]*')

WRITEUP_TASK = 'G07-C-WRITEUP'
WRITEUP_PROTECTED_INSTRUCTION = ('资料列出的独立表单和须由投标人提供的材料栏目只保留标题。'
                                 '涉及这些材料的证明要求写到原文能够明确对应的技术章节下。')

TASKS = {
    'G01': ('形成评审框架依据', '03_framework'),
    'G02': ('融合格式与评审框架', '03_framework'),
    'G03': ('一级技术范围判断', '04_technical_scope'),
    'G04-B': ('详细分析技术评审要求', '05_requirement_analysis'),
    'G04-C': ('详细分析技术响应要求', '05_requirement_analysis'),
    'G06-B': ('按评审分析展开完整目录', '06_whole_generation'),
    'G07-C': ('按技术分析补充完整目录', '07_whole_supplement'),
    'G07-C-INIT': ('按技术分析形成初始目录', '07_whole_supplement'),
    WRITEUP_TASK: ('按招标原文补写目录节点', '07_whole_supplement'),
    'G08': ('选择有原文依据的主观评价维度', '08_dimensions'),
    'G09-SCOPE': ('核对末端待定技术范围', '08_dimensions'),
    'R01': ('目录章节结构分析', '00_structure_repair'),
    'R02': ('根据结构分析恢复目录', '00_structure_repair'),
    'R02-B-MD': ('对照原目录直接修复B展开层级', '00_structure_repair'),
    'E01': ('目录辅助定位', '00_location'),
    'E00': ('局部相关性判断', '00_screening'),
    'E02': ('多点锚定提取', '01_organization'),
    'E03-A': ('格式目录草稿合并', '02_summary'),
    'E03-B': ('评审内容汇总整理', '02_summary'),
    'E03-C': ('技术约束汇总整理', '02_summary'),
    'E03-D': ('目录片段接续整合', '02_summary'),
    'E04': ('目录子树归属', '03_routing'),
    'N01-A': ('识别格式并生成目录', '01_organization'),
    'N01-B': ('整理技术评审内容', '01_organization'),
    'N01-C': ('整理技术要求与响应项', '01_organization'),
    'N02-A': ('生成格式目录', '02_drafts'),
    'N02-B': ('展开评审目录', '02_drafts'),
    'N03': ('融合目录', '03_merge'),
    'N04': ('补充目录', '04_supplement'),
    'N05': ('润色输出', '05_final'),
    'F01': ('目录范围清理', '05_scope'),
    'F02': ('响应表达整理', '06_response'),
    'F03': ('目录结构整理', '07_structure'),
    'F04': ('标题与格式整理', '08_final'),
}
VERSION = 'two-stage-structure-repair-1'

CATEGORY_CONTENT = {
    'A': '投标文件中明确指定的技术章节和技术表单标题及其目录格式',
    'B': '投标文件技术部分的评审或评分要求，包括技术方案、实施和服务等方面的评价内容',
    'C': ('技术需求和响应要求，包括实质性响应、负偏离限制、必需指标，以及交付、试运行、验收、整改复验、保修等具体技术履约义务。'
          '合同中要求验收不合格后整改并重新报验，应保留。仅约定收到发票后十个工作日付款，可排除。'
          '施工报验、事故整改后才可复工、包装防护、技术资料随货交付、履约进度报告等，也属于具体履约义务。'
          '付款条款中，供应商须提交月报、监测报告或取得成果验收的要求仍应保留，即使这些要求写成付款前提。'),
}
NO_CONTENT_TASKS = frozenset(TASKS) - {'E00', WRITEUP_TASK}


@dataclass(frozen=True)
class TextMaterial:
    """Source body, location metadata and supporting source text are data."""
    body: str
    context: str = ''
    supplement: str = ''
    feedback: str = ''
    protected_paths: str = ''


def input_data(material):
    if isinstance(material, TextMaterial):
        return {'material': material.body, 'material_context': material.context,
                'supplementary_material': material.supplement, 'feedback': material.feedback,
                **({'protected_paths': material.protected_paths} if material.protected_paths else {})}
    return {'material': material}


def with_feedback(material, feedback):
    if not isinstance(material, TextMaterial):
        material = TextMaterial(material)
    return replace(material, feedback=(material.feedback + '\n\n' + feedback).strip())


def no_content(task, text):
    """Only the exact complete answer is a deliberate absence, never substring matching."""
    return task in NO_CONTENT_TASKS and text.strip() == '无'


def reply_body(task, text):
    """Extract the marked answer, retaining support for historical plain replies."""
    if task not in {'N01-A', 'N01-B'}:
        return text
    matches = list(REPLY_MARKER.finditer(text))
    if len(matches) > 1:
        raise ValueError('整理回复含多个【回复】边界')
    return text[matches[0].end():].strip() if matches else text


def render(task, inputs, *, provider='openai'):
    prompt = (Path(__file__).with_name('prompts') / 'text' / f'{task}.txt').read_text(encoding='utf-8').strip()
    if task == WRITEUP_TASK and inputs.get('protected_paths'):
        prompt += '\n\n' + WRITEUP_PROTECTED_INSTRUCTION
        inputs = {**inputs, 'supplementary_material': '\n\n'.join(filter(None, (
            inputs.get('supplementary_material'), '仅保留标题的栏目\n' + inputs['protected_paths'])))}
    return render_prompt(prompt, inputs, provider=provider)


def render_prompt(prompt, inputs, *, provider='openai'):
    """Also renders review-only drafts without registering a runnable task."""
    prompt = prompt.strip()
    role, instructions = prompt.split('\n\n', 1)
    data = []
    if inputs.get('material_context'):
        data.append(inputs['material_context'])
    if inputs.get('feedback'):
        instructions += '\n\n请结合所附上次处理反馈完成本次任务。'
        data.append('上次处理反馈：\n' + inputs['feedback'])
    data.append('本次资料：\n' + inputs['material'])
    if inputs.get('supplementary_material'):
        data.append('补充上下文：\n' + inputs['supplementary_material'])
    user = instructions + '\n\n---\n\n' + '\n\n'.join(data)
    if provider == 'train':
        return [{'role': 'user', 'content': role + '\n\n' + user}]
    return [{'role': 'system', 'content': role}, {'role': 'user', 'content': user}]
