# 当前对话交接上下文

> 2026-11-12 当前实现更新：应用0.16.0，flow collaborative-directory-6、模板staged-refinement-1。按28号计划实现5000/2500阈值、AdaptiveText循环规划、text_directory宽容解析、DirectoryFlow子树更新，以及E03-D/E04/F01—F04；N05退出默认主链。前端ABC筛选暂不调整。新模板为待审阅草稿，未调用真实模型。全离线回归441项通过（20.61秒），9个旧样本31份材料/46片规划保真与预算通过。报告位于reviews/staged_refinement_20261112_v016/验证报告.md。原24份批次不改写、不重跑；无主动commit。以下保留历史交接，当前代码以PROJECT_CONTEXT和CODE_GUIDE为准。


> 2026-11-10侧对话更新：用户确认train max_tokens为总模型窗口。0.15.2已改为发送service_context_tokens；max_tokens=8192仅作本地生成预留/OpenAI输出额度，415项回归通过（29.61秒），无新模型调用。旧24份批次已结束，24份均有最终文本，17 incomplete/7 completed_with_issues。新服务说明为docs/26_模型服务调用说明.md。本文以下0.15.1批次“仍在运行”的描述为历史记录。

> 正在后台真实测试：runs/reading24_directory_c20_v0151_01，PID970318。用户授权24份既有reading全流程生成目录，5文件×每文件4请求上限20，train批2/每文件2批；HTTP600秒、服务任务3600秒、轮询7200秒，温度0、thinking关闭。首批S01—S05已有train票据。代码与prompt已冻结到批次source_snapshot，后续工作区修改不影响本批。用户说启动后结束回复，待其提醒再查结果，不要重复启动。最新离线413项通过（20.80秒）。

> 最新：0.15.0已按用户授权纠正完整章节回取。407项回归通过（21.00秒），本轮0真实模型调用。新SectionBlocks按章节身份取完整正文；明确规则/E01直接选块，宽泛位置关键词/E00定位后选完整小节。旧行筛选/表格行逐字映射退出主选区，flow collaborative-directory-5，规则complete-section-rules-2。详见公共文档、CODE_GUIDE及25号计划第16节，离线产物reviews/complete_section_blocks_24_20261109_v015。此前描述属于历史状态。

> 最新续接：0.14.1已修复prompt资料混入与provider角色；395项回归通过（18.90秒），本轮未新增真实模型调用。当前flow为collaborative-directory-4、模板separated-material-provider-2，详见PROJECT_CONTEXT、CODE_GUIDE第9节、25号计划第15节。此前0.14.0记录属于历史实验。

> 后续进展（2026-11-09）：用户已授权实现阈值感知。当前工作区为0.14.0、flow collaborative-directory-3，9000感知阈值/4000正文拆分目标与按需整合已实现，378项离线回归通过（17.57秒），本轮改动尚未提交。本文下方是23a779d之后的历史交接记录；最新代码与边界请先看PROJECT_CONTEXT.md、CODE_GUIDE.md及25号计划第14节。测试固定temperature=0、thinking关闭；24份规划及有限train长C对照输出位于reviews/long_input_threshold_24_20261109_v014_release，实际执行结论以该目录验证报告为准。

整理日期：2026-11-09，Europe/Berlin。用途：本对话上下文压缩后的接续入口；记录已确认方向、当前代码、验证边界和待办。实际文件与代码优先于本文中的历史描述。

## 1. 接续时先读什么

1. 本文。
2. `PROJECT_CONTEXT.md`：项目公共事实、环境、服务与协作约定。
3. `docs/CODE_GUIDE.md`：后续定位代码的主要入口，按该导引找具体文件和方法。
4. `docs/25_规则与模型协同提取实现计划.md`：协同提取设计；第11节为0.13.0实现，第12节为prompt和阈值计划，第13节为0.13.1实际完成情况。
5. `src/bid_outline/model/prompts/text/README.md`及对应txt：当前prompt及调用产物契约。

根目录README是总体入口。历史编号文档和旧实验结论按其版本日期理解，不能覆盖本会话后续修订。

## 2. 工作区、环境和操作约束

- 工作区：`/groups/g900403/home/share/zxc/ztest/mem/bid-outline`。
- Python：`/home/u2024010436/miniforge3/envs/bid-outline-qwen-runtime-cu128/bin/python`，已有Python 3.11环境及依赖。
- 通常使用`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src`运行本地命令，不重新安装CUDA、模型或依赖。
- 用户明确禁止递归或通配符批量删除；每次仅允许删除一个完整路径明确的单文件，批量删除须停下交用户处理或确认。不要自动清理tests、runs、reviews中的历史文件。
- 如果exec出现bwrap/进程创建沙箱错误，直接对同一必要命令请求require_escalated，并说明当前主机沙箱不可用；不要反复换shell。
- 不主动创建子代理；当前任务没有授权或要求多代理。
- 用户已经授权本项目重构及必要可逆实现；不要为例行实现选择反复请求批准。真实实验仍按具体会话范围执行，不把文档命令当已获授权的新运行。
- 不主动提交commit，除非用户要求。最后一次用户要求已完成，见第3节。
- 面向用户时间使用Europe/Berlin；耗时按单调时钟。执行host时钟曾与客户端当前日期不完全一致，不用主机时区推断面向用户日期。

## 3. Git及当前工作状态

当前分支：`main`。本次用户最新要求先提交commit，已经完成：

```text
23a779d refactor: simplify text prompts and align directory and empty-result handling
```

该commit含0.13.1 prompt修订、必要输入/调用适配、测试及文档，33个文件变更；用户此前的计划文档未提交改动也包含其中。

此前关键commit：

```text
f03226f feat: implement position-first collaborative ABC extraction and train batching
78aa7df refactor: replace directory workflow with text-based ABC generation
7104aa1 chore: initialize project baseline before prompt simplification
```

提交23a779d后才创建本文，所以本文目前不属于该commit；不要误称它已提交。接续前用git status核对是否还有用户新修改。当前用户任务是提交、整理交接文档和压缩上下文，不是继续实现阈值或启动模型。

## 4. 用户认可的总体业务

项目生成投标文件技术部分的目录，不生成投标正文。核心两个问题是找到ABC依据，再据此生成目录。目录检查、自动修正、独立扩展建议暂不进入新主流程。

目录生成方向：

```text
A：根据格式/编制要求形成目录
B：按评审项目、明确列项和评价维度显式展开目录
→ 融合A/B，能合并的一级合并，不能合并的并列保留
→ 根据C补充
→ 单独一次润色，去掉分析并输出目录
```

A多数偏外层模板，但有些确有明确下级，应保留原名称、顺序和层级。B是主要参考。B中的完整性、先进性、思路清晰度等评价维度要显式列为下级标题；不要用自身较强的理解把它们隐去、概括掉或另行重构过度复杂目录。

例如总体技术方案下直接列出原文内容项、主要技术指标、完整性、思路清晰度、先进性、合规性、可扩展性、可操作性等。各档评价可提供具体细节，不能单独生成优/良/中/差四套目录，也不能把优档细节全称为否决门槛。

## 5. ABC的最新定义，尤其不要用旧C口径

- A：技术部分格式、组成、指定栏目、模板和编制说明。常在格式章、编制说明、须知/前附表及附件。
- B：技术部分的评审或评分内容，也包括服务/实施等实质技术评审；不能只搜“技术部分”标签。
- C：技术需求与需要响应的要求，包括实质性响应、负偏离限制、必须满足/包含的指标、“至少包括、包括但不限于”等明确内容范围，以及相关方案/说明/证明/承诺。

最初把C收窄为“投标时提交什么方案或材料”是已经被用户纠正的旧理解。不要恢复该边界。C的指标和约束先作为目录编制依据，不要求每个参数或数值成为独立标题。

★、☆、▲、△、■本身均可作定位标识，不必先解明语义才能使用。不同文件、不同位置可能表示不同效力，也可能属于商务或节能清单；模型根据本处上下文判断，不预设统一含义。

## 6. 当前认可的提取编排

必须基于位置，避免全文盲匹配：

```text
document-reading阅读产物
→ 章节规则 + 模型看目录判断候选位置
→ 合并位置，在候选章节/附表内匹配线索及符号
→ 宽泛或不明确线索取少量局部上下文给模型判断
   保留：回取完整相关范围
   排除：只排除此命中
   待核/失败：不能当无内容丢弃
→ 完整候选内容分块
   直接判断整理，或多点锚定后由Python回取原文
→ 按类别和原文顺序拼接
→ 再统一整理内容与格式
→ A/B/C产物 → 目录生成
```

C候选位置较宽，包括技术条款、项目/采购/服务需求、技术需求书/规范书、须知/前附表，以及相关商务、合同和附件；按位置和实际内容选，不能因商务/合同章名就排除，也不能整章全当技术要求。

多点锚定用原文起始句、结束句及一处或多处中间代表性短句。模型填写简短定位参数，程序用固定Python模板执行，不让模型任意生成整段提取脚本。实际找不到或不唯一时有限澄清，不自动取第一处。

0.12.1曾加过“直接命中A/B则压掉通用词触发的C”的路由。用户要求先待定；当前默认0.13链路已退出该路由，旧organization.py仅保留历史对照。不要以减少调用数为理由重新套用该排除优先级。

## 7. Prompt设计的已确认经验

每次调用是独立任务，不依赖前序对话。按以下思路组织：

```text
你是招投标领域的专家。
说明材料是什么、来自哪里，Word解析和表格转换可能导致格式乱。
提供实际章节及必要表头/共同条件。
说明本次要识别、整理或生成什么。
说明只需返回什么；无内容时的约定。

---

原文或实际输入材料
```

- 先说业务含义，再引入A/B/C简称。单类任务通常无需介绍三类内容，用自然语言目标即可。
- 避免任务范围外说明，如“不生成目录”“不输出代码”“不编写正文”“不把C缩成清单”；直接说本次返回的产物。
- 返回格式是必要约定：目录使用缩进，不加Markdown标记、章节编号或额外解释；定位只保留必要字段；正文整理普通文本即可。
- 块内优先沿原句完整整理，不过早语义合并；重复边界、跨块接续和格式整理放在整合阶段。
- 避免N02-B使用范本适配/工具提供等固定项目示例，防止模型把示例当本项目内容。
- 原文内容和条件以输入为依据，“根据经验”用于识别用途，不能编造人员、能力或承诺。
- 实际章节由程序填入，不把用户示例中的具体章节写死。
- 同一信息只出现一次，避免模板与包装重复提供章节/背景/约束。

## 8. 0.13.1当前prompt与产物

14份txt在`src/bid_outline/model/prompts/text/`，不是最初的占位原文。当前模板版本`self-contained-prompts-1`，状态`user_reviewed_draft`，真实效果未验收。

| 任务 | 当前职责/产物 |
|---|---|
| E01 | 目录辅助，先说明三类含义再定义A/B/C，输出真实章节路径 |
| E00 | 具体自然语言目标＋局部上下文，输出保留/排除/待核 |
| N01-A | 识别格式编制要求，直接返回A目录草稿 |
| N01-B | 沿原句整理技术评审要求，保留列项与评价维度 |
| N01-C | 沿原句整理技术要求、约束、指标、范围和响应事项 |
| E02 | 目标类别、章节和完整块，多点原文锚定 |
| E03-A | 合并A目录草稿，不再汇总成要求文本 |
| E03-B/C | 同类块拼接后统一整理要求文本 |
| N02-A | 仅A锚定路径：将回取原文转成一次目录；direct不再重复调用 |
| N02-B | 根据B要求文本显式展开内容及评价维度 |
| N03 | 融合格式目录、评审目录或累计草稿，输入标记真实角色 |
| N04 | 按新C含义补充目录，指标按主题承接，不逐个数值成标题 |
| N05 | 最后润色，保留实际条目/维度，最多四级缩进目录 |

精确整答“无”（允许首尾空白）表示无内容。executor保存raw text及no_content程序标记，无内容块/汇总不再进入下游。空字符串/异常不等于无内容；“无负偏离要求”“说明：无”“无。”等正常或非约定文本不作精确无内容识别。E00保持三态，不使用这套空内容约定。

已有非空草稿后，融合/补充/润色突然回复“无”，不能把无冒充成功目录；保留草稿和未处理记录。E02首次及修正后的回复均按统一“无”处理。A锚点回取成功后先N02-A生成目录，再E03-A；不能把原文误当目录。

## 9. train输入和批量

用户明确优先文本train模式，可批量；不要继续默认用OpenAI实测。服务根地址`http://10.21.150.137:50007`，提交`/api/v2/chat_train`，轮询`/api/v2/get_resp_data`。

当前文本任务渲染为一条完整user消息；train_query对单条user文本原样返回，所以实际query就是角色、背景、任务、分隔线和资料，没有额外system/user编号。旧P多角色调用保留旧拼接方式。OpenAI备选仍能接收单条完整user消息。

`TextMaterial(body, context)`将字面资料和程序构造的说明分开，render只替换模板的`{context}`；原文中同名字符串不替换。章节和反馈位于分隔线前，原文位于分隔线后。预算、单条wire_request与微批实际query共用序列化。

生成侧已支持query_list微批：默认AppConfig批次1，train.text.example.json设2；实际受逻辑并发与批次数约束。逐任务指纹、预算、调用额度、采用不变，共享票据和HTTP批次审计在train_batches/，任务按query_id关联，乱序不影响结果。终态一个空答/缺失/失败不抹去其他成功；未知提交不重提；同票据恢复可共享轮询。无真实新批量容量/吞吐验收。

配置默认窗口20480、生成8192、安全1024。本地fast tokenizer路径`/groups/g900403/home/share/zxc/models/Qwen3.5-27B`。服务40K是用户历史告知，不自动把配置改成40K；tokenizer与服务实际模型模板一致性未核实。train模型由服务端路由，配置model是审计标签。旧OpenAI请求qwen35返回qwen38是历史事实，不能据此确定train实际模型。密钥只从环境变量读取，不写入文档。

## 10. 阈值感知：下一步待办，尚未实施

用户测试长输入（技术需求/技术条款等）发现整理遗漏，希望超过感知阈值时替代单次执行：

```text
同候选位置的完整材料
  ≤ 9000 tokens 且真实完整请求可容纳：单次处理
  > 9000 tokens 或硬预算不足：
    按结构切分（初始目标4000）
    → 有界并行独立整理
    → 按原文顺序拼接
    → 再一次统一整理内容和格式
```

9000阈值和4000拆分目标可配置，用户最初建议8000—10000范围，当前计划初值9000。4000只用于触发长输入切分后的目标，不应成为所有输入的材料上限。同类的无关章节分别规划，不先混成全类总量判断。

用户强调必须复用现有基础能力，不重复造轮子：

- `model/budget.py::text_tokens/allowance/check`：计数、硬预算。
- `document/token_chunks.py`、`chunks.py::split_chunk`：结构切分和负责范围。
- `document/text_chunks.py`：大单格展开切片。
- `workflow/text_runner.py::organize`：包装、并发、源序与截断恢复。
- `workflow/extraction.py::summarize`、`model/packing.py`：有限整合、完整记录打包。
- 现有train批量与审计恢复保持复用。

目前代码仍默认text_batch_tokens=3000主动分块，并且固定按类别E03汇总。用户最新指令是先修改prompt，所以本轮没有加入9000/4000配置，没有改这两项策略。不要误称阈值已实现。

下一步需要改上述决策点：短单元单次、长单元分块整合；如果只有一个已经整理的短结果不要再重复汇总。多处同类仍可能需要类别整合；长单元已整合且为唯一输入时复用，不再无条件同任务多调一次。整合输入太长继续有限层级、保留所有完整结果，不截断和无限摘要。实际anchors模式预算现已按E02提示规划。

完整实现方案在25号计划第12节。本用户任务完成后应等待下一步指示，不直接开始做阈值。

## 11. 当前代码导航

| 路径 | 用途 |
|---|---|
| `workflow/__init__.py` | 默认WorkflowRunner指向CollaborativeRunner |
| `workflow/collaborative_runner.py` | 当前run编排、A产物衔接、终点与恢复 |
| `workflow/extraction.py` | 目录辅助、局部判断、选区、锚点澄清及类别汇总 |
| `workflow/text_runner.py` | 复用调用/预算/分块；其run是0.12旧流程 |
| `document/location_rules.py` | 候选位置与位置内线索，符号和宽泛表达 |
| `document/locate.py::position_hits` | 当前位置限定命中；locate函数是旧基线 |
| `document/source_index.py` | 局部单元、完整范围、跨表有界续句、投影来源 |
| `document/anchors.py` | 最少定位字段和原文锚点唯一性 |
| `model/text_tasks.py` | 模板注册、TextMaterial、单query渲染、精确无内容 |
| `model/train_client.py`、`train_batch.py` | 实际文本query、提交、共享批次票据与轮询 |
| `model/executor.py` | 唯一调用网关、预算、采用、no_content及恢复 |
| `export/markdown.py` | 新旧结果只读导出 |

当前应用0.13.1，flow `collaborative-directory-2`，prompt `self-contained-prompts-1`。配置、代码、规则、prompt变更需新run；stop_after可从candidates向organized/directory后移，复用采用任务，不能回退终点。旧flow只读导出兼容，不能跨新版本继续恢复。

CLI支持`--stop-after candidates|organized|directory`及`--extraction-mode direct|anchors`。candidates仍会实际调用E01/E00，不能当作离线命令。organized只导ABC，不生成目录；A文件当前是目录草稿，B/C是要求文本。

## 12. 测试、真实实验与证据边界

最新commit23a779d之前完成全量离线回归：**362项通过，20.57秒**。本轮没有真实模型调用。新增测试`tests/unit/test_text_prompt_revision.py`覆盖单query与budget/单条/批量一致、资料字面保留、未定义简称/范围外说明清除、示例主题污染及精确无内容。协同集成测试覆盖A不重复生成、A锚定转换、空内容跳过、已有草稿后继无内容、原文与修正反馈分隔。旧P与旧文本流程测试保留。

历史实验按下表区分，勿把旧结果当新prompt效果：

| 目录 | 范围/主要结论 |
|---|---|
| `docs/内容对应关键词分析/` | 24份真实DOCX原文规律汇总与3个分组报告；Windows绝对链接已知失效，忽略；是代表证据，不是全文金标准 |
| `reviews/rule_location_24_20261109_baseline/` | 24份OOXML离线规则基线＋4份哈希匹配历史reading复核；0调用；77条确认探针进69，整理计划1371输入 |
| `reviews/document_reading_location_24_20261109/` | 用户授权真实跑完整document-reading后旧规则；24份均导出，S22 completed、其余23份incomplete；718次阅读请求尝试＋1次连通探测；77条进70；旧N01规划1118输入 |
| `reviews/organization_routing_24_20261109/` | 0.12.1待定路由纯离线：1118→660输入；不是分类质量证明；该优先级已退出默认流程 |
| `reviews/position_rules_24_20261109_v013_release/` | 0.13纯规则回放，E01/E00未执行；77条进76，S14 C证书要求因reader归到格式章仍漏；S21 B候选95409→4664字，S23 45539→12305，S24 23062→8293；不是端到端召回率 |

S14剩余条目为“需提供软件著作权登记证书”，reader章节为“第六章响应文件格式 / 6.9供应商其它声明及材料”。目录辅助能否补回尚未实测，不得称为已解决。

这批24份原DOCX在`test_inputs/input/`，每次实验均保留源SHA256、原始候选、计划输入和报告；没有修改源文档。已有完整reading产物可直接复用，新prompt验证无须再跑昂贵的document-reading。

原始阅读模块在`document-reading/`，负责招标文件自身章节，不是投标技术目录；独立运行时与审计，当前不重写。此前真实24份阅读用OpenAI是历史实验，用户之后明确优先train，不能照历史默认再开OpenAI实验。

完成状态和格式通过不是语义验收；`semantic_quality=not_evaluated`。非空普通文本仍可能不是目录或漏内容。服务成功但answer为空、无finish_reason默认stop、不带截断标识的半句仍为已知边界。候选选区、表格格内关系、阅读路径误归属、真实prompt质量和长输入保真尚需测试。

## 13. 当前用户请求的完成边界

- 提交实现：已完成23a779d。
- 本对话核心内容整理：本文，按用户要求在commit之后创建。
- 压缩上下文：已搜索当前可用工具，没有可调用的手动压缩接口；不能声称已经完成系统级压缩。后续压缩/接续以本文为主要恢复入口，必要时再读公共文件与代码导引。

接续时不要重做已完成的prompt修改或重复实测；先读本文并核对git状态，再根据用户新指令处理阈值感知或其他任务。

## 14. 0.14.0后续任务终态

阈值实现已完成，未提交commit。378项离线回归通过（17.57秒）。24份位置规则离线规划230→209个N01输入，192位置中189单次、3拆分；重复共同条件使总材料tokens287528→307910，不是成本下降或准确率证明。真实train固定temperature=0/thinking=0，共6逻辑调用、5批提交；含成功2条query批。修正上下文的S21长C10127 tokens拆为3块，正文保真，三次N01成功，E03服务超时，按设计保留3分册及incomplete。单次/分块12条代表短语均6/12，真实语义仍漏10GU等，未验收。初始对照投影遗漏辅助条件的问题仅在测试脚本，已修正并补回归；初始诊断保留，S24无适合长片段未调用。所有终态和证据见reviews/long_input_threshold_24_20261109_v014_release/验证报告.md。不要盲目重跑现有调用，也不要把保留分册当成功整合。

## 16. 仅构造输入检查样例

按用户要求，使用真实前序产物构造4组输入，0模型调用，索引reviews/prompt_input_examples_20261109_v0141/README.md。样例为S21原单次C、S24格式A、S24评审B、S16共享上下文C；保存train完整输入、OpenAI消息、旧context、正文、当前补充及来源引用。负责正文全部不变。S21原输入两部分确实都发送，裸user才是审计附加；原7段context notes为带行列坐标的表格leader，当前过滤。S16示例仍有1408字符共享补充（含普通要求），源于上游header标记，需后续讨论，不能宣称补充范围已完全准确。仅写样例和文档，未改业务代码。

## 17. 0.15.0完整章节回取终态

用户授权按计划修正后已完成。新增SectionBlocks，主流程完整取章，原SourceIndex局部范围只留历史。应用0.15.0/flow collaborative-directory-5/规则complete-section-rules-2。完整离线407项通过（21.00秒），真实模型0调用。24份规则离线460候选（按类别）、449单次/11拆分、518输入；全候选正文到实际构造body覆盖无缺漏/重叠、预算通过。最终代码复选24份一致，同类元素不重复。S24总体技术方案四项现完整位于reviews/complete_section_blocks_24_20261109_v015/S24/10_B/input_01.md；S21全采购章56223 tokens、17块。E01关闭、317条E00待核保留，不能称语义/召回验收；不重跑reading或真实模型。产物与边界见该目录验证报告，代码位置见最新CODE_GUIDE。当前修改尚未commit，用户没要求新提交。

## 18. 0.15.1 N02-B分册并发

用户只授权先改N02-B独立分册并发，已完成。CollaborativeRunner.run的分册循环改为Extraction.parallel，复用workers/queue_capacity和executor.max_in_flight；结果仍按源序进入N03，融合仍串行。新增3个集成用例覆盖乱序、请求限额、失败/无内容隔离和依赖审计。全量410项通过（19.01秒）。未改E01串行分页、文件间批处理或HTTP/train超时，未启动24份真实测试。当前版本0.15.1，flow仍collaborative-directory-5；需新run，尚未commit。

## 19. 24份真实全流程批次运行入口

新增scripts/run_reading_batch.py，生成专用文件并发入口，不重跑document-reading。真实批次runs/reading24_directory_c20_v0151_01；同级.launch.json保存PID970318与完整启动命令，同级.launcher.log保存父进程日志。progress.md/batch.json每15秒更新，独立Sxx/generation.log和generation/exports；最终目录汇集directories/Sxx.md。所有src/prompt已冻结并有SHA256，子进程使用source_snapshot/src。真实首批5份已拿到服务票据；温度0、thinking=0、任务timeout3600均核对wire。此刻结果未完成，用户下一次提醒时查看状态，不主动重跑。新增3个批处理离线检查（真实CLI fake、容量和失败隔离）通过，全量413项20.80秒。恢复原run必须用冻结src和原generation.config.json，不能用变更后的工作区或重启批脚本覆盖。
