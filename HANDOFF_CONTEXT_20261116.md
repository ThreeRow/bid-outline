# 阶段4实现、真实测试与问题溯源：上下文接续

整理日期：2026-11-16。本文是本次对话的接续入口，不表示新方案已经质量验收，也不授权自动重跑或修复。先读本文，再依据CODE_GUIDE定位代码；遇事实冲突核对实际Git、run与采用记录。

## 1. 当前位置与Git状态

- **今后工作目录固定为** `/groups/g900403/home/share/zxc/ztest/mem/bid-outline`。用户要求在这里检查和修改，可以使用新分支。
- 当前分支：`codex/outline-tree-main-directory`，HEAD `ca43691c6e854f55f5cdb7ec5084f6c8e7202040`。
- 已推送并跟踪：`origin/codex/outline-tree-main-directory`；远程仓库 `git@github.com:ThreeRow/bid-outline.git`。没有建立PR，没有合入main。
- 本次同步后，`PROJECT_CONTEXT.md`、`docs/CODE_GUIDE.md`有未提交的开发位置说明。还有用户本地未跟踪文件`tender_tabular_复制后部署运行步骤.md`、`tender_tabular_日常运行流程.md`。不要擅自纳入提交或删除；重新git status核对。
- 原开发worktree：`/home/u2024010436/.codex/worktrees/outline-tree-stages/bid-outline`，分支`codex/outline-tree-stages`，仍保留ca43691和历史证据。后续不在那里开发。
- 更早0.18历史worktree：`/home/u2024010436/.codex/worktrees/8411/bid-outline`。只用于历史证据，不作为实现基础。
- 当前代码来自0.16.0 / `7ecb014`，开发版本为`0.19.0.dev4`。不能把旧main的0.15.2或历史0.18流程当当前默认实现。

用户曾误撤工作区修改；已从ca43691恢复24个文件，先备份了撤销状态，恢复后510通过/1跳过。备份在原开发worktree的`reviews/restore_committed_stages_20261116T023456Z/`。

之后迁移到当前目录：已核对目标目录已有24份批次的batch.json、配置、源码快照哈希清单和24份provenance与原worktree一致；保留已有本地文件。迁移备份见当前目录`reviews/workspace_sync_backup_20261116T051902Z/`。迁移后回归511通过（34.10秒）；与原worktree510通过/1跳过的差别是本地样本可用性，不代表新增业务能力。

## 2. 项目目标与不可混淆的业务定义

生成投标文件**技术部分目录**，不生成正文。document-reading识别的是招标文件自身章节，两者不同；仅通过接口复用阅读模块，不重写内部。

- A：技术部分格式、组成、指定栏目、模板、顺序与明确层级；优先尊重其真实约束。
- B：技术/服务评审项目、具体列项、评分档次、评价对象和维度。
- C：技术需求、实质性响应、偏离限制、必需指标、明确内容范围及响应事项；不能收窄为提交哪些材料。
- 结构编排A优先、B展开、C补充，不意味着可用顺序裁决数值/期限等实质冲突。
- 不编造能力、资质、人员或承诺；不能把高评分档全部升级成否决门槛。
- 关键词负责定位完整章节/小节，不按命中行筛掉正文。同类父子候选去重，跨类别可复用。
- 调用成功、普通文本非空、可解析、程序采用、语义覆盖和质量合格必须分开报告。

## 3. 已确认的新设计（31号方向及用户补充）

1. 程序从首次形成目录起持续维护树：标题、父子关系、顺序、身份、阶段版本、更新依据；统一编号和导出。
2. 模型继续用自然缩进/常见编号等软约束，不能让它输出复杂节点ID、父ID和JSON树。解析不能盲收任意非空行、解释正文或大段平铺。
3. 保留A/B分别形成依据、A优先融合的关系，先确定框架，再对一级栏目保留/剔除/改名；改名不表示下级已清理。
4. B/C分别详细分析，保留完整列项、数量、期限、条件、例外、强度和评分档差，形成信息保真且组织更清楚的主要生成材料；不是摘要或新义务。
5. 初稿以完整目录为范围，B先展开、C再补充；允许多次调用/材料分册，但不各章独立生成后拼接。
6. 按章并发用于生成后的review分析。review材料关联和跨章视图到实现时测试决定，不恢复0.18复杂分配。
7. review后按章修订还是整体修订、是否吸收F01—F04、分几步，均需测试后选择，未定案。
8. 主观维度前期作评价依据，末端由模型依据B判断维度/对象/位置，程序用固定表达添加到对应位置末尾，避免同义重复；不能所有章节套同组标题。
9. 用户进一步确认：结构兜底改为**R01章节结构分析→R02根据分析恢复**。一个逻辑更新只做这一组有限恢复，不循环直到可解析。
10. 旧实现与目标沾边也无需沿用，允许按目标直接重构。

## 4. 详细计划与实际完成状态

| 阶段 | 工作内容 | 当前状态 |
|---|---|---|
| 0 | 0.16基础、阶段停止、来源快照、不可变留档、显式阶段输入导入 | 已实现并离线检查 |
| 1 | 历史真实格式回放、解析、树版本、结构采用与两阶段修复 | 已实现；真实修复仅部分有效，未质量验收 |
| 2 | A/B框架、一级技术范围判断与程序应用 | 已实现并提交；真实测试有误删/协议问题 |
| 3 | B/C分别详细保真分析 | 已实现并提交；真实测试有分析增义 |
| 4 | 完整目录B展开、C补充及初稿导出 | 已实现并提交；24份已测试，发现覆盖等问题 |
| 5 | 按章并发review、材料关联实验 | 未实现 |
| 6 | 相同初稿/建议下修订方式对照，测试决定F任务职责 | 未实现/未定方案 |
| 7 | 主观维度定位、固定表达、同义去重与程序附加 | 未实现 |
| 8 | 整链验证、最终层级/编号/导出、文档同步 | 仅阶段4初稿导出已做，最终链未完成 |

完整计划见`docs/32_整体生成与目录树维护实施规划.md`；实际阶段记录见`docs/34_分阶段实现与测试记录.md`。这些文档含历史状态，最新实际结果应以本文件、Git和审计报告交叉核对。

每阶段要测试效果、中间产物留档、完成一阶段做一次commit便于回滚。早先用户要求prompt逐份人工审阅；在阶段2—4执行授权中，用户明确要求专门subagent依据27号原则review并继续实现测试，这一次已按该分工完成。不要把旧“待审阅”文字解释成已注册任务不存在，也不要自行推定未来所有prompt永久免审。

## 5. 已提交成果与验证

| commit | 内容 | 当时完整离线回归 |
|---|---|---|
| `2d4e588` | 阶段0/1基础与R01分析→R02恢复 | 482通过、1跳过 |
| `bfe3153` | 阶段2框架及技术范围 | 495通过、1跳过 |
| `6919859` | 阶段3独立B/C分析 | 501通过、1跳过 |
| `ca43691` | 阶段4整体生成、C补充、默认入口切换和批次配置 | 510通过、1跳过 |

当前目录代码与ca43691一致；只有位置说明文档及本地文件未提交。推送仅包含commit，不包含这些未提交内容及Git忽略的runs/reviews。

专门prompt review子代理`prompt_reviewer`已完成R01/R02、G01/G02/G03、G04-B/C、G06-B/G07-C审阅。反馈已应用：G03不虚称无A时附有A；G06-B缺框架时不假装已有完整框架。review通过仅是prompt设计检查，不能代替模型效果验证。

## 6. 当前代码导航

先看`docs/CODE_GUIDE.md`。其下半段继承0.16历史说明，与开头新流程冲突时以实际默认入口及源码为准；不要误接旧E04/F流程。

- `workflow/__init__.py`：WorkflowRunner指向OverallRunner。
- `workflow/overall_runner.py`：新流程总编排、scope_actions、framework/technical/analyze/generate、checkpoint、导入、结果汇总。
- `workflow/collaborative_runner.py::call`：复用普通文本调用，目录输出独立结构采用；可恢复歧义触发R01/R02。该文件旧run不是默认新业务链。
- `workflow/extraction.py`、`text_runner.py`：完整候选提取、N01整理、E03整合、资料包装与并发。
- `workflow/adaptive_text.py`：材料计量、无损分片、有限整合；request_only分支让完整目录按硬窗口准入，incoming材料仍有阅读阈值。
- `model/text_directory.py`：解析与诊断，区分parse/repair/invalid/no_content；allow_flat是框架显式契约，不全局放行平铺。
- `storage/directory_history.py`：轻量树版本、节点对应、结构采用、修复标题集合检查、版本前置校验。当前主要检查结构，并不验证完整业务覆盖。
- `storage/stages.py`：不可变checkpoint、完整依赖哈希核对、显式导入新run。不同代码/prompt必须新run，不跨版本resume。
- `storage/runtime_source.py`：可执行包与prompt文本快照/哈希，source_identity参与恢复校验。
- `model/text_tasks.py`及`model/prompts/text/`：任务注册及provider渲染。
- G01形成B框架；G02融合A/B；G03一级范围动作；G04-B/C详细分析；G06-B整体展开；G07-C整体补充；R01/R02结构恢复。
- `export/markdown.py`：初稿从树渲染；`directory_text=''`，`draft_text`存阶段4产物，`directory_state=initial_draft`不等于最终目录。
- `scripts/run_reading_batch.py`：冻结源码/prompt/配置，逐文件独立进程，批次调度/进度。

终点：candidates → organized → framework → technical → analyzed → expanded → draft → directory。后续review等尚未开放为运行终点。旧evaluation/merged/supplemented仅历史runner兼容。

## 7. 服务、预算与执行约定

- Python：`/home/u2024010436/miniforge3/envs/bid-outline-qwen-runtime-cu128/bin/python`。
- 常用环境：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src`。
- 服务根：`http://10.21.150.137:50007`；train提交`/api/v2/chat_train`，票据轮询`/api/v2/get_resp_data`。
- train的wire max_tokens来自service_context_tokens，表示**总模型窗口**；本地max_tokens=8192是生成预留，不是train服务输出上限。
- 真实模型由服务路由；config.model仅train审计标签。tokenizer与服务模板兼容性未验证，不能声称本地精确计数。
- tokenizer：`/groups/g900403/home/share/zxc/models/Qwen3.5-27B`，只用本地fast tokenizer，不隐式下载。
- 单次HTTP超时、服务任务timeout、客户端轮询期限分别处理。提交不明不盲目重提，先查票据。
- prompt按角色→背景/材料→单一任务→返回要求→分隔线→资料组织。所有原文/分析在资料区，原文按字面保留。
- train一份完整query，无裸user/system标签；OpenAI保留角色结构。预算/实际wire/input.md一致。
- 密钥只读环境变量BID_OUTLINE_API_KEY，不打印或写配置。
- 对用户显示日期/时间按当前客户端Europe/Berlin；历史文档和脚本多用America/New_York，原时间戳不改写。主机日期曾与会话日期不一致，报告必须注明，耗时以单调时钟为准。

## 8. 真实测试批次及证据入口

### 单步修复旧试验

`reviews/structure_repair_real_20261116_01/`：33号初版单步prompt，3例各一次，0/3自动采用；1例有缩进但末项多/no_think，2例原样返回。用户因此要求改为两阶段。本试验不能当两阶段效果。

### 阶段4本轮24份

当前目录：`runs/reading24_overall_c75_ctx40000_v0190_20261116_01/`。

- 已结束finished_with_issues，3379.301秒，约56分19秒。
- 24份均incomplete；16份stage4_completed，22份非空草稿；S16/S17为空。
- directory_text全部空是阶段4初稿设计，不代表都没输出。
- 8份阶段4未完成：S06、S12、S13、S16、S17、S22、S23、S24。
- 原阅读23份incomplete、S22 completed；全部reading哈希未变，没有重跑阅读。
- 1080条逻辑任务，1076文本成功、4连接/服务失败；文本成功包括后来结构不采用。
- R01成功57次，R02成功48次；48个恢复结果24结构采用、12 rejected、12仍repair_required。这不是语义正确率。
- 实际1080条wire均40000窗口、thinking=0、温度0；配置8000感知阈值、4000切分目标，5文件×每文件15请求＝75，微批2/最多8批在途，HTTP900/服务5400/轮询10800秒。
- 最大已记录本地完整预算23646（S21 G07-C输入14430，另预留8192+安全1024），没有证据说明问题来自输入超40000。
- 服务经常不报finish_reason，客户端默认stop不能证明未截断。
- 当出现首份S02初稿时已依用户要求先结束汇报，后台继续；当前批次全部结束，不需要再等。

运行配置：`configs/train.overall.40k.example.json`；批次实际配置以run/generation.config.json及wire为准。

产物：batch.json/progress.md；逐份Sxx/generation/exports/backbone.md、provenance.json、unresolved.md；state、checkpoints、artifacts、run.sqlite3、calls、train_batches。采用权威在SQLite accepted_call_id/accepted_artifact_id，不按最后一个output.txt猜结果。

质量检查与溯源：

- `reviews/overall_stage4_audit_20261116/检查报告.md`
- `reviews/overall_stage4_audit_20261116/流程溯源.md`
- `reviews/overall_stage4_audit_20261116/逐份结果表.md`
- `reviews/overall_stage4_audit_20261116/summary.json`
- `reviews/overall_stage4_audit_20261116/trace_evidence/index.json`：100份复制的代表输入/输出/审计及SHA256，含原路径和采用call_id。

这些是本地Git忽略产物，不随代码push自动上传，不保证新clone有。当前已迁移到指定目录；原审计内的绝对路径保持历史来源，不能批量改写。

## 9. 已核实的问题首次出现及传播链

| 问题 | 首次出现 | 后续传播/采用缺口 |
|---|---|---|
| S16/S17整章技术树为空 | G03看见技术部分及完整技术子目录仍返回“1：剔除” | technical按动作采用空树；B/C空树保护停止。序号有效不等于业务判断正确 |
| S05售后/S11团队等误删 | G03回复 | 结合用途不足；不是程序按关键词自动删 |
| S06/S22范围协议失败 | G03回复字面“序号：剔除”而非数字 | scope_actions正确拒绝但无澄清；B缺框架跳过，C的technical=None仍可能无框架生成 |
| S04合同/价格污染回流 | N01-C已保留原材料中的纯合同/单价条款 | E03-C明确组织“价格承诺”，G04-C分析，第一次G07-C加回目录；scope_actions/removed_root_titles未传给生成 |
| S03父子同名包装 | G03将“综合评审文件”改名为其已有子标题“整体项目投标方案” | 下级未重组，G06/G07继承 |
| S03企业实力等混入 | 原N01-B输入评分表已有此类项目，整理保留 | G01/G02包入下级，G03只改一级没有清子项；不能归为G04凭空创造 |
| S03新增30分钟/2小时/RTO/RPO/API/WebService | G04-B实际输入没有，输出新增 | G06-B据分析形成目录，G07保留；保真分析与经验建议混合 |
| S09新评分档且计算错误 | G04-B新增假设7-8/5.5分档 | 原规则8分、▲扣1.5；单一▲应6.5；输入没有这些推导档次 |
| S12修复漏“运维问题分类分析及解决措施” | G06-B先平铺；R01分析input有、output漏列 | R02缩进但遗漏；标题检查正确拒绝，B详细结果未采用 |
| S24修复漏“保障措施” | G06-B先平铺；R01建议合并/删除该标题 | R02漏项且仍平铺，检查拒绝；C仅从保留框架继续，未获得失败的B详细结果 |
| S21已有主题丢失 | 第11次G07-C input有设备部署主题、output首次无；第13次丢技术响应偏离表 | 原答未经过R即直接结构采用；下一current继承丢失。部分同义改写需区别，未声称全部精确标题消失均是语义漏项 |
| S23退化为LED局部目录 | 第7次G07-C input含整体设计/培训，output仅LED专题 | 前6次仍有整体主题；此次无R，parse-only采用覆盖旧树 |
| normal_outputs过宽 | 结果汇总stage4_completed | 只排G/R问题及本阶段新增失败，不要求N01/E03完整；S04前序N01-C失败也可标完成 |

现有结构采用仅检查parse状态；directory_history._version记录removed_or_unmatched却不阻止完整更新丢旧内容。标题保留集合检查只用于R修复，不用于G06/G07相对上一版的完整性判断。

22份非空草稿11份超过四级，最大7级；其中16份阶段4完成者10份超四级。中间树允许更深是当前选择，最终四级与review尚未实施，不能把所有深层一律归解析错误。缺统一末端维度标题也不能判未实现阶段失败。

## 10. 接下来需要与用户确定的工作

用户目前只要求整理上下文；最近两次工作是检查与溯源，**尚未授权/实施针对这些质量问题的新修复或重测**。不要无提示自动改变prompt、开始阶段5或重跑24份。

已提出但未落实的优先顺序：

1. 阶段2技术包装/范围误删保护、动作协议有限澄清、范围决定传给后续；区分技术评分材料与通用资格。
2. A依据与结构链：区分合法框架列表与详细平铺；R01仅分析关系、不主张删项，R02保全标题；不要放宽检查掩盖丢失。
3. 阶段3保真：防经验示例、新参数、新评分成为要求，核查输入依据，必要时区分归纳建议与原文事实。
4. 阶段4完整更新采用：识别大幅缩减/整主题消失、保留旧版；核查真实输出限制与长目录策略，不退回已否定分章独立生成。
5. 小样本按阶段对照，再决定24份重测和review阶段。

不能靠更多禁令或“只要非空就收”解决；程序接口、资料范围、采用边界与模型任务要分别处理。质量目标仍由用户主导。

## 11. 操作与维护约束

- 用户禁止递归/通配符批量删除；每次只可删一个明确完整路径单文件。需要批量删除必须先请用户处理/确认。
- bwrap/Linux沙箱创建异常时，不循环尝试shell；同一必要命令用require_escalated说明原因。写入/网络按实际权限与授权执行。
- 不擅自安装资源、重启服务、重跑历史批次或改写快照、原始审计。
- 修改代码/参数/prompt后新run；同run只能在契约相同下向后推进阶段，不能跨版本resume。
- 每阶段实现测试、产物留档及独立commit是本次用户明确工作方式。修复/开发前读取CODE_GUIDE，变更职责后同步导航。
- 没有明确授权时不主动启动subagent；之前授权的专门prompt review已经完成，并非所有后续任务自动必须多代理。
- 不主动给其他用户聊天发消息；已有远端push完成，但本次新整理文档尚未commit/push。
