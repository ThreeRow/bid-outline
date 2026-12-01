"""Position rules and local signals; marker meaning is deliberately undecided."""
import re
from unicodedata import normalize

VERSION = 'complete-section-rules-7'
POSITIONS = {
    'A': re.compile(r'(?:投标|响应)文件(?:的)?(?:相关|内容及)?(?:格式|编制|组成|构成)|投标资料表|须知|前附表|模板|附件|技术标部分|商务技术文件'),
    'B': re.compile(r'评标|评审|评分|评定标|定标办法'),
    'C': re.compile(r'技术条款|技术(?:和服务)?要求|(?:项目|采购|服务)需求|招标内容|需求书|技术规范|投标资料表|须知|前附表|商务(?:要求|条款)|合同|附件'),
}
LOCAL = {
    'A': re.compile(r'技术(?:标|部分|文件)|方案|计划|预案|施工组织设计|服务承诺|其他(?:技术)?资料|编制说明|格式自拟|内容自拟|偏离表|(?:必须|应|至少)包括|包括但不限于|文件组成|文件构成'),
    'B': re.compile(r'技术|服务|方案|评分|得分|评审|优良中差|完整性|先进性'),
    'C': re.compile(r'[★☆▲△■]|负偏离|实质性|必须|至少包括|包括但不限于|应包括|需涵盖|投标人承诺|书面明确|(?:提交|提供).{0,18}(?:方案|计划|预案|说明|清单|证明|证书|报告|截图|承诺)|(?:投标文件|响应文件).{0,50}(?:提供|提交|列出|说明|承诺)'),
}
WEAK = re.compile(r'[★☆▲△■]|至少包括|包括但不限于|应包括|需涵盖')

GENERIC_C_SIGNAL = re.compile(r'必须|书面明确|(?:提交|提供).{0,18}(?:证明|证书|报告|截图)')

BID_SUBMISSION = r'投标文件|响应文件|投标时|响应时|随投标|随响应'
TECHNICAL_SUBMISSION = (
    r'(?:技术|施工组织|施工|培训|系统集成|实施|部署|交付|服务|售后|运维|应急|维护|测试|验收|迁移|安装|二次设计|深化设计)'
    r'(?:及实施)?(?:方案|计划|预案|组织设计)|(?:部署|拓扑|交付)图(?:纸)?|(?:技术|交付|实施)?文档清单')
MANDATORY = r'应当?|须|必须|需|要求|规定'
COMPILATION = re.compile(
    rf'(?:(?:{MANDATORY}).{{0,12}}(?:{BID_SUBMISSION}).{{0,10}}|'
    rf'(?:{BID_SUBMISSION}).{{0,16}}(?:{MANDATORY}).{{0,8}})'
    r'(?:编制|提供|提交|列出|附上|包括|包含|制定|编写)'
    rf'.{{0,18}}(?:{TECHNICAL_SUBMISSION})'
    rf'|(?:投标|响应)文件(?:的技术部分)?(?:至少)?(?:包括|包含).{{0,18}}(?:{TECHNICAL_SUBMISSION})'
    rf'|(?:投标人|供应商|响应人)(?:须|应当?|必须)?编制(?:的)?[^，,|<>]{{0,12}}'
    rf'(?:{TECHNICAL_SUBMISSION}).{{0,16}}(?:须包括|应包括|至少包括|包括但不限于|需涵盖)')
BID_DESIGN_FOR_EVALUATION = re.compile(
    r'(?:须|应当?|必须|需).{0,45}(?:进行)?(?:二次|深化)设计[，,]'
    r'.{0,15}(?:投标|响应)文件中(?:所)?(?:提供|提交)的(?:设计)?方案'
    r'.{0,10}(?:为|作为|用于)(?:本次)?(?:招标)?评审')
BID_TECHNICAL_DISCLOSURE = re.compile(
    r'(?:应当?|须|必须|需)(?:在|于)(?:投标|响应)文件中'
    r'(?:明确|说明|列明|写明|载明)[^，,。；;|]{1,45}'
    r'(?:检测|测试|验证|测量|检验)(?:方法|方案|步骤)'
    r'(?:和|及|与|、)(?:数值|指标|参数|标准)')
BID_TECHNICAL_FORM = re.compile(
    rf'(?:{BID_SUBMISSION})[^。；;|]{{0,24}}(?:提供|提交|附上|列出|编制)[^。；;|]{{0,30}}'
    r'(?:表格格式|现场记录表|技术(?:响应|偏离|参数)表|(?:设备|供货)清单|'
    r'(?:质量保证|技术|售后服务|培训|运维服务)承诺(?:书|函))')
BID_TECHNICAL_ITEM = re.compile(
    r'(?:[（(]技术部分[）)]|(?:投标|响应)文件技术部分[：:])\s*(?:<br\s*/?>|\n)\s*'
    r'(?:[（(]?\d+[）).、]\s*)?[^<\n]{0,40}(?:偏离表|响应表|技术参数评价|技术方案|实施方案)')
TECHNICAL_TIE_BREAK = re.compile(
    r'(?:得分|分数)(?:和|与|且)(?:投标)?报价(?:均)?相同[^。；;\n]{0,55}'
    r'按(?:技术|技术规格)[^。；;，,\n]{0,28}(?:得分|评分)[^。；;\n]{0,10}(?:排序|顺序排列|排列|高低)')
TECHNICAL_SELECTION_FACTORS = re.compile(
    r'定标要素[：:][\s\S]{0,1200}现场答辩[。\n<][\s\S]{0,65}(?:技术负责人|项目负责人)')

PERFORMANCE_POSITION = re.compile(
    r'合同|采购公告|招标公告|磋商公告|谈判公告|询价公告|采购邀请|投标邀请|'
    r'投标资料表|须知前附表|履约时间|合同履行期限|工期要求|交[货付]期限|交[货付]时间')
ADMINISTRATIVE_SECTION = re.compile(
    r'(?:^|[、.．条])(?:询问|质疑|投诉|(?:合同)?款项支付|付款(?:方式|条件|条款)?|(?:竣工|最终)结算|'
    r'(?:履约|投标)保证金|(?:违约|误期)赔偿|违约责任|争议解决)')
SECTION_NUMBER = re.compile(
    r'^(?:第[\d一二三四五六七八九十百]+(?:部分|[条章节款篇卷])\s*|'
    r'\([\d一二三四五六七八九十百]+\)\s*|[一二三四五六七八九十百]+[、.]\s*|'
    r'\d+(?:\.\d+)+(?:\s+|[、.](?!\d)\s*|(?=[\u4e00-\u9fff]))|\d+[、.](?!\d)\s*)')
PERFORMANCE_SECTION = re.compile(
    r'(?:交[货付](?:时间|期限|方式|要求)?|合同履行期限|施工工期|工期要求|'
    r'(?:工程|项目|货物|合同|竣工|履约)?验收(?:[与及和、](?:交付|工程接收|工程试车))?(?:要求|标准|程序|条件|方式)?|'
    r'质量标准和检验方式|工程质量|质量保证(?:期|与售后服务)?|缺陷责任期(?:与保修)?|'
    r'隐蔽工程检查|试验[与及和、]检验|进度计划|暂停(?:施工|工作)|复工|'
    r'(?:安全文明施工(?:与环境保护)?|环境保护文明施工)|'
    r'(?:[\u4e00-\u9fff]{0,45}(?:维修维护(?:管理)?|运维|履约))?(?:绩效|履约)考核(?:办法|要求|标准)|'
    r'(?:货物的?)?包装(?:和|与|、|及)(?:运输|发运及运输|标记)|'
    r'(?:售后|技术)服务(?:(?:及|和|与)(?:质量责任|保修责任|质保|技术培训))?|'
    r'质保(?:期|要求)?|保修(?:期|责任|要求)?|工程质量保修书)'
    r'(?::.*|\([^)]*\))?')
PERFORMANCE_SECTION_BODY = re.compile(
    r'(?:承包人|承包方|发包人|监理人|工程师|供应商|中标人|成交供应商|采购人|甲方|乙方|买方|卖方)'
    r'[^。；;]{0,90}(?:应|须|必须|负责|不得|有权)|'
    r'(?:完好率|亮灯率|合格率|达标率)[^。；;]{0,18}(?:\d|百分点)|'
    r'(?:提前|不得超过|不少于|限于)[^。；;]{0,18}\d+\s*(?:小时|日|天|年)|'
    r'(?:完成|组织|通过|进行|签署|申请|现场|重新|整体验收|验收合格)[^。；;]{0,22}'
    r'(?:验收|报验|试车|复验|试验|交付|复工|检查)')
PERFORMANCE_TIME = (
    r'(?:\d+(?:\.\d+)?|[一二三四五六七八九十两]+)(?:个)?(?:工作日|日历天|自然日|小时|分钟|天|日|月|年)'
    r'|(?:约定|规定)(?:的)?(?:时间|期限)|立即|第一时间')
TIMED_PERFORMANCE = re.compile(
    rf'(?:{PERFORMANCE_TIME}).{{0,22}}(?:交货(?!不合格)|到货|竣工(?!付款|结算)|完工|完成(?:交付|安装|调试|维修|更换|验收)|'
    r'安装调试|试运行|响应|抵达现场|到达(?:工程)?现场|现场维修|书面通知(?:监理|发包人)|应急抢修)'
    rf'|(?:交货|交付|安装调试|试运行|应急抢修|缺陷责任期|质保期|保修期|现场服务|维修响应)'
    rf'[^，,：:]{{0,8}}[:：]?.{{0,10}}(?:{PERFORMANCE_TIME})')
TECHNICAL_PERFORMANCE = re.compile(
    r'(?:按|依据|根据).{0,22}(?:标准|技术指标|招标文件).{0,15}(?:进行)?(?:检验|验收)|'
    r'(?:对|检查|检验).{0,28}(?:品种|规格|性能|外观|数量|配置|功能).{0,24}(?:检验|验收)|'
    r'(?:隐蔽工程|中间验收).{0,35}(?:验收书面确认|验收合格后|方可继续施工)|'
    r'(?:免费|同一型号).{0,15}(?:维修|更换|更新|备用设备|备用货物)|'
    r'(?:质保期|保修期|缺陷责任期).{0,35}(?:延长|之日起(?:算|计算)|起算)|'
    r'(?:编制|提交|出具).{0,10}(?:验收报告|验收测试数据|验收测试报告)')
TECHNICAL_CONTEXT = re.compile(
    r'履约时间|合同履行期限|工期|交货|交付|到货|竣工|完工|安装|调试|试运行|验收|检验|检测|'
    r'售后|保修|质保|故障|报修|应急抢修|维修|工程现场|缺陷责任期|监理|技术服务')
WARRANTY_START = re.compile(
    rf'验收(?:合格|通过)(?:之日起|后|起).{{0,30}}(?:{PERFORMANCE_TIME}).{{0,6}}(?:质量保证期|质保期|保修期)')
SPECIFIC_PERFORMANCE = re.compile(
    r'(?:发生|遇到)[^。；;]{0,32}(?:事故|险情)[^。；;]{0,65}(?:停止施工|停工|保护现场|立即上报)|'
    r'(?:整改|修复)[^。；;]{0,40}(?:验收|检查)合格后(?:方可|方能|方准|才能)(?:复工|恢复施工)|'
    r'(?:包装|装箱)[^。；;]{0,65}(?:防潮|防震|防锈|装箱明细单)|'
    r'(?:送达|交付|发运)[^。；;]{0,45}(?:装箱明细单|质量检验证明|质量合格证)|'
    r'(?:合同标的|货物|设备)[^。；;]{0,20}(?:随附|同时交付)[^。；;]{0,20}技术资料|'
    r'技术资料[^。；;]{0,24}随(?:合同标的|货物|设备)[^。；;]{0,18}(?:交付|移交)|'
    rf'验收(?:合格|通过)(?:后|之日起){PERFORMANCE_TIME}内[^。；;]{{0,8}}签署(?:项目)?验收书')
MIXED_DELIVERY = re.compile(
    r'(?:提交|交付).{0,55}(?:月报|监测报告|研究报告|技术成果)|'
    r'(?:报告|成果).{0,30}(?:通过专家评审|经(?:考核)?验收)')


def section_title(title):
    return compact(SECTION_NUMBER.sub('', normalize('NFKC', title).strip(), count=1))


def performance_section(title):
    return bool(PERFORMANCE_SECTION.fullmatch(section_title(title)))


def compilation_evidence(text):
    for clause in re.split(r'[。；;|]', text):
        match = (COMPILATION.search(clause) or BID_TECHNICAL_FORM.search(clause) or BID_DESIGN_FOR_EVALUATION.search(clause)
                 or BID_TECHNICAL_DISCLOSURE.search(clause))
        if match:
            return match[0]
    return None


def performance_evidence(text, path):
    location = compact(' / '.join(path))
    if not PERFORMANCE_POSITION.search(location):
        return None
    mixed = ADMINISTRATIVE_SECTION.search(section_title(path[-1]))
    for clause in re.split(r'[。；;]', text):
        match = SPECIFIC_PERFORMANCE.search(clause) or (MIXED_DELIVERY if mixed else TECHNICAL_PERFORMANCE).search(clause)
        if not mixed and not match:
            match = WARRANTY_START.search(clause)
        if not mixed and not match and TECHNICAL_CONTEXT.search(clause + location):
            match = TIMED_PERFORMANCE.search(clause)
        if match:
            return match[0]
    return None

TECHNICAL_SCORE_TITLE = re.compile(
    r'(?:附表[\d一二三四五六七八九十]+[、.：:]?)?技术(?:标|部分)?(?:评审|评标|评分)'
    r'(?:标准|办法|细则|项目)?表(?:[（(][^（）()]{1,25}[）)])?[：:]?')
GENERAL_SCORE_TITLE = re.compile(r'评分细则|评分标准|(?:综合|技术及商务|商务和技术)评分(?:标准)?表')
SCORE_GUIDE_TITLE = re.compile(r'评分导读表|评分索引表|自评分表')
SCORE_RULE = re.compile(r'(?:得|扣|最高|满分|计)\s*\d+(?:\.\d+)?\s*分|'
                        r'得标准分值|得满分|不得分|进行评审|分值|评分指标')
TECHNICAL_SCORE_OBJECT = re.compile(
    r'技术(?:方案|指标|参数|响应|力量|能力|性能|要求|评分)|项目(?:实施|服务|团队|人员)|'
    r'(?:服务|实施|运维|售后|施工|培训|应急|设计|测试)(?:方案|计划|能力|措施)|'
    r'项目经理|研发工程师|交付方案|施工组织设计|施工进度计划|质量保证措施')

SCORE_POINTS = re.compile(r'(?:得|扣|最高|计)\s*[1-9]\d*(?:\.\d+)?\s*分|'
                          r'得标准分值|[（(]\s*[1-9]\d*(?:\.\d+)?\s*分\s*[）)]|'
                          r'分值\s*[:：]\s*[1-9]\d*(?:\.\d+)?')


def technical_score_evidence(text):
    """Identify concrete technical scoring rows, including mixed scoring tables."""
    lines = text.splitlines()
    score_table = any('|' in line and re.search(r'分值|评分内容|评分指标|评标因素', line) for line in lines)
    for line in lines:
        if not TECHNICAL_SCORE_OBJECT.search(line) or not SCORE_RULE.search(line):
            continue
        positive_cell = score_table and re.search(r'\|\s*[1-9]\d*(?:\.\d+)?\s*\|', line)
        explicit_score = re.search(r'(?:得|扣|最高|计)\s*[1-9]\d*(?:\.\d+)?\s*分|得标准分值', line)
        if positive_cell or explicit_score:
            return True
    return False


def scoring_table_evidence(table):
    if technical_score_evidence(table.text):
        return True
    rows = table.metadata.get('table_rows', [])
    groups = [row.get('inherited_text', '') + '\n' + row['text'] for row in rows if not row.get('header')]
    # Reader-expanded tables label item starts separately from criteria and scores.
    groups.extend(re.split(r'(?m)(?=^\s*(?:序号|项目|评审项目|评分项目)\s*[:：])', table.text)[1:])
    return any(TECHNICAL_SCORE_OBJECT.search(group) and SCORE_POINTS.search(group) for group in groups)


def compact(text):
    # Do not concatenate paragraphs: matching runs on an individual unit/line.
    return re.sub(r'[^\S\n]+', '', text)


def position_categories(path):
    return [category for category, pattern in POSITIONS.items() if pattern.search(compact(' / '.join(path)))]


# Clear chapter titles directly establish a complete candidate. Generic locations
# such as instructions, contracts and appendices still need local signals.
DIRECT = {
    'A': re.compile(r'(?:投标|响应)文件(?:的)?(?:相关|内容及)?(?:格式|编制|组成|构成)|技术(?:标部分|文件)|编制说明|模板'),
    'B': re.compile(r'评标|评审|评分|评定标|定标办法'),
    'C': re.compile(r'技术条款|技术(?:和服务)?要求|(?:项目|采购|服务)需求|需求书|技术规范'),
}
