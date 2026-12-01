# 代码导引：模块、文件与运行流转

## A/B 自由编排首轮入口

`ab-directory` 从已结束运行的 `organized` 检查点启动独立的 A/B 编排。可用 `--fake-responses` 提供按任务代号分组的历史答复进行离线回放。阶段目录 `stages/ab_directory/` 提供输入来源、采用记录、目录树和可读目录，模型原答与实际请求沿 `calls.md` 查看。 [实施前提示词审阅稿](prompt_review/ab_directory_free_route_implementation.md)

```bash
PYTHONPATH=src python -m bid_outline ab-directory \
  --stage-input /path/to/organized/checkpoint.json \
  --run /path/to/new-ab-run \
  --config /path/to/config.json
```

新路线的编排、提示词装配和结构检查在 `workflow/ab_directory/`。当前 A/B 未确认到可写主干时，`C-DRAFT` 使用同一检查点中已采用的 C 整理结果起草初始树，结果记录保留上游缺口和采用来源。后续定稿规则见 [47 号交接](47_AB自由编排新路线设计与交接.md)。

主观维度补齐在范围清理后运行，从 B 原文识别评审维度。程序在当前树上定位对象、检查覆盖，只为有明确证据的缺口追加目录节点。`dimensions.json` 记录追加、已有承接、待核位置和版本。 [主观维度实现](../src/bid_outline/workflow/ab_directory/dimensions.py)

`stages/ab_directory/evidence.json` 按 A/B/C 保存定位范围、原文记录和已采用整理产物的输入血缘。记录有稳定证据 ID、章节路径和元素位置。B/C 表格行保留行号、单元格及适用上下文，A 表单模板保留完整表格。`materials` 中的负责范围和参考上下文分开记录，`overlapping_evidence_ids` 只表示负责范围与原文单元相交，精确范围以 `owned_refs` 为准。

`workflow/ab_directory/versions.py` 的 `DirectoryVersions` 通过 `result.json` 中的 `evidence_artifact_id` 读取证据，通过 `head()` 和 `read()` 读取当前或历史树。`edit()` 接收步骤、预期树版本、按节点 ID 的动作、证据 ID 和理由，复用现有删除、提升、标注和维度追加操作。处理记录与树版本保存在 `stages/directory_updates/`。通过 `edit()` 提交的动作另外生成 `edit_result.json`，保存受影响节点的前后位置。

固定表登记和请求投影见 `stages/ab_directory/fixed_forms.json`，包括原文证据 ID、适用包别、同组栏目和省去的标题行。`result.json` 记录恢复动作、待核位置和恢复前后树版本。恢复后的空叶带 `fixed_form_id` 与 `independent_form`，提升的可写子项保留节点 ID。`tree.json` 指向本次流程最后采用的树版本。

固定表处理后接 `workflow/ab_directory/scope.py` 的技术范围清理。`scope.json` 保存动作、前后树版本、按节点 ID 关联的原文证明要求及待核项。`scope_review.txt` 在发生编辑时展示清理前目录，移出项带 `【非范围】`，去壳项带 `【提升子项】`。正文编写使用清理后树；原义校验和通用 A 格式绑定另行接入。

`workflow/ab_directory/titles.py` 在树采用时生成 `ab_title`，记录原标题、匹配标题、显示标题、序号及可核实的附件、列项证据。固定表恢复和范围清理后，存续节点沿 ID 保留这些信息。`stages/directory_updates/` 的版本目录提供 `directory_view.txt`，用缩进查看该版本；`DirectoryVersions.render()` 也可按需生成编号视图。流程输出 `directory_numbered.txt` 供人工查看，`directory_for_c.md` 用完整 Markdown 标题表达同一棵树，供后续 C 补写接入。两份文件均对应 `tree.json` 的版本，`directory.txt` 保留该树的原始节点标题。

### 目录 Review 和 Revise

`ab-directory --review` 在主观维度补齐后冻结候选树，逐项执行五维 Review。也可从已有 A/B 运行单独启动 Review，不重跑生成。两种入口都写 `review_input.json` 和 `review.json`，记录候选版本、节点与证据映射、各维度对应的资料范围、问题和调用状态。

Review 从该运行的 `ab_directory_basis` 读取 `organized` 检查点已采用的整理稿。A 指定格式读取 A，B 评分读取 B，范围与原义读取 A/B，结构保真读取转换前目录草稿。采用 C 起草后，范围与原义还可读取 C 整理稿。`review_input.json` 的 `organized` 记录整理稿来源，`evidence` 是供人工核实及 Revise 引用的原文索引。

```bash
bid-outline ab-directory-review --source-run <生成运行> --run <审阅运行> --config <配置>
bid-outline ab-directory-review --source-run <审阅运行> --run <修订运行> --config <配置> --confirmed <核实意见.json>
```

首轮由人工核实意见。确认文件的 `version` 对应 `review_input.json` 中的版本，`edits` 列出有明确证据和位置的修订。例如：

```json
{
  "version": "<候选版本>",
  "edits": [
    {
      "action": "add",
      "parent": null,
      "after": null,
      "title": "概述",
      "basis": [{"ref": "A", "quote": "概述"}],
      "issues": ["format:1"]
    }
  ]
}
```

`node`、`parent`、`after` 可用节点引用或稳定节点 ID。`parent: null` 表示一级栏目，`after: null` 表示放在首位。`add` 需要 `parent`、`after`、`title`，`move` 需要 `node`、`parent`、`after`，`rename` 需要 `node`、`title`。`remove` 只删除叶子，`lift` 移出当前标题并原位提升直接子项，`retain` 把依据登记给指定节点，这三种都需要 `node`。`basis` 可引用 `A`、`B` 或适用时的 `C` 整理稿，`D` 代表转换前草稿。需要原文核实的修订可显式填写 `review_input.json` 中的原文证据代号或证据 ID。`quote` 必须与所引资料的文字一致。可选的 `issues` 用 `维度:序号` 关联 Review 原答中已核实的问题。

Revise 读取带批注的全树并返回 JSON，程序按已核实的结构改动核对完整树后提交版本。`revise.json` 记录采用或拒绝原因、源版本、目标版本及保留给写作者的依据。确认文件只有 `retain` 时，依据随节点 ID 存档，沿用已有目录版本。测试可用 `--fake-responses` 回放 Review 和 Revise。 [Review 实现](../src/bid_outline/workflow/ab_directory/review.py) · [Revise 实现](../src/bid_outline/workflow/ab_directory/revise.py)

### 串行修订路线

`ab-directory --sequential-revision` 或配置 `"directory_revision_route": "sequential"` 启用。程序先恢复固定表、清理范围，再依次运行 A 指定结构校正和 B 评分内容补足。只有相应整理稿存在时才调用该轮。B 轮后按需补齐主观维度，再做范围与标题润色。全树作为每轮的输入，每轮先生成普通文本草稿，再以 JSON 模式转换。当前版本通过校验后才交给下一轮。

```bash
bid-outline ab-directory --stage-input <organized检查点> \
  --run <新运行目录> --sequential-revision --config <配置>
```

`stages/ab_directory/sequential/` 保存各轮草稿、格式输入输出、候选、校验和采用记录。既有的 `calls/` 保存模型调用及原答。A 或 B 轮失败时停止后续模型轮次。三轮的所有正常结束路径均基于最后采用的版本完成范围和固定表复核。被拒轮次的输入和输出版本一致，收尾编辑另存为目录版本。`scope.json` 中的 `archived_administrative_requirements` 保留移出技术树的纯商务栏目说明。`writing_basis.json` 按最终树的节点 ID 汇总各轮编写依据和程序保留的提交义务，供 C 补写使用。

`validation.json` 区分明确的转换损失（`failure_kind: conversion`）、违反版本保护规则（`failure_kind: revision_constraints`）和待核的草稿线索（`pending`）。草稿只用于核对可确认的标题、层级、次序和依据。同缩进的普通编号可用于核对同级次序，若无法确认父级则记待核。候选仍进入版本校验，归属无法核实的新依据留在草稿和原始转换结果中。可确认的展示序号或空白差异沿用已采用的正式标题。

### 草稿与 JSON 成树路线

沿用入口 `--reference-tree-revision` 或配置 `"directory_revision_route": "reference_tree"`。从 `organized` 检查点读取上游 A、B 整理稿，按实际可用的材料选择 A+B、仅 A 或仅 B 的初始草稿提示词。程序省去已登记的固定表标题，成树后按原文证据恢复空叶。初始生成和 B 评分补足共用同一份 B 输入。

```bash
bid-outline ab-directory --stage-input <organized检查点> \
  --run <新运行目录> --reference-tree-revision --config <配置>
```

初始生成经普通草稿和原生 JSON 转换成树。初始成树失败时可执行一次 A1 核对和重新成树，配置 `reference_tree_a1_fallback` 默认启用。上游未确认 A/B 实质主干时由 C 起草。采用初始目录后，程序核对栏目用途，有 B 依据时运行一轮评分补足。程序把当前树中与 A 一致的名称及已识别的指定表单位置供 B 轮参考。合法非空的 B 候选可采用，结构差异记入审计，能唯一对应的栏目继承节点身份与编写依据。B 转换失败时沿用最后采用版，继续补齐主观维度、复核范围和固定表。

初始成树后和 B 轮收尾时，`scope.py` 核对商务手续、说明、占位、证明材料和标题附注。移出前检查子树和依据归属，保护原文指定的技术栏目、固定表和实质子项。能确认归属的要求及证据 ID 与对应的清理动作一并写入目录版本。用途或归属未确认的节点原位保留。`scope.json` 记录末次动作、移出的说明、依据迁移及待核项。两次的完整审计可沿 `result.json` 中 `sequential.pre_scope` 和 `sequential.post_scope` 的产物 ID 查询。初始审阅稿见 `sequential/pre_scope/scope_review.txt`，末次见 `scope_review.txt`，均在核对前目录上标出 `【非范围】`、`【提升子项】` 和 `【待核】`。

`stages/ab_directory/input.json` 中的 `model_materials` 保存生成输入，`reference_generation/` 保存初始草稿和 JSON，`sequential/b/validation.json` 记录 B 轮审计。最终 `tree.json`、`directory_for_c.md` 和 `writing_basis.json` 沿用同一版本。

### 从 A/B 定稿补写 C

```bash
bid-outline ab-directory-writeup --source-run <A/B定稿运行目录> \
  --run <新运行目录> --config <配置>
```

独立入口导入来源运行最终采用的固定树和同次运行的 C 定位证据。每批使用已有 `G07-C-WRITEUP` 提示词和 Markdown 协议，按原文顺序合并能唯一挂回节点的正文。`exports/directory_writeup.json` 在原节点上保留 `writing_basis`、来源及新增的 `writing_notes`。`directory_writeup.md` 按固定树层级展示完整目录和各节点下的 C 补写内容，固定表和空节点只显示标题。失败批次和无法挂接的回复可在结构化结果的 `pending` 中查看。

## 既有整体流程

第 43 号路线在 `OverallRunner.draft` 接入。`prepare_c_directory` 先清理 B 展开后的目录，再按配置进入常规 G07-C 或固定树补写。`workflow/writeup_source.py` 负责原文和预算内分批，`workflow/directory_writeup.py` 执行批次并按源序回填，`model/markdown_writeup.py` 按固定树匹配标题和正文。启用方式和验收范围见 [43 号实施文档](43_Markdown目录补写与Expand对接实施.md)。

整体流程仍采用 `overall-directory-2`，目录版本沿用 `DirectoryHistory`。常规目录在 `OverallRunner.directory` 继续做 G08 和呈现，补写路线从固定树直接生成本地 Markdown 和结构化交接材料。下文保留原阶段四基线和历史代码导引，阅读、组织及详细分析的原有职责仍适用。

A 整理与合并通过 `AdaptiveText.scope_a` 移出明确的非技术栏目和真实证明材料。`framework_support.format_basis` 复用同一过滤规则，避免在原文格式恢复时补回这些标题。原答和来源仍可沿产物依赖回查。

ABC 定位规则为 `complete-section-rules-7`。`document/procurement_fields.py` 回取公告和前附表的明确采购字段。`location_rules.py` 按小节标题与实质义务回取履约正文。`annexes.py` 回取有明确边界的技术表单与合同附件。`scoring_references.py` 解析实际技术评分表中的条款、路径及标记引用，两端来源记入 `stages/scoring_references.json`。E01 使用 `SectionBlocks` 的章节 ID，仍兼容可唯一匹配的标题路径；`SourceIndex` 将文首目录行排除出定位索引。

核对日期：2026-11-16；本工作区为基于0.16.0的0.19.0.dev4，默认WorkflowRunner为OverallRunner，flow为overall-directory-1。已实现两阶段结构修复及阶段2—4；directory终点输出初步目录，尚未实现review、修订及末端评价维度添加。真实语义质量尚未验收。

设计入口：[31号方向](31_整体生成与目录树维护设计方向.md)、[32号实施规划](32_整体生成与目录树维护实施规划.md)。Prompt审阅入口：[33号结构硬修复审阅稿](33_结构硬修复Prompt审阅稿.md)。

## 当前阶段开发入口

整体流程入口`workflow/overall_runner.py::OverallRunner`：G01形成B框架依据、G02融合A/B、G03范围判断；`scope_actions`完整验证序号协议，再由程序原子应用。默认CLI已切换到整体流程，不走旧DirectoryFlow的E04/F链；旧CollaborativeRunner仅历史兼容及基础提取/修复方法复用。

阶段3：`OverallRunner.analyze`以G04-B/G04-C分别详细分析，来源与完整分册保存在state.analyses及stages/analyzed；失败原文显式processing_failed，后续不得当分析成功消费。支持analyzed终点及导出analysis/B.md、C.md。

阶段4：`OverallRunner.generate`以G06-B展开完整目录，随后G07-C补充；只分片incoming分析，每次保留完整current，以真实完整请求硬预算准入。`AdaptiveText.split(request_only=True)`支持将材料感知阈值与完整目录窗口分开。超预算时保留原树及未处理范围，不转到分章独立生成。stage4_completed表示本阶段执行得到初稿，不证明质量；directory_text仍为空，draft_text存放初稿。

两阶段修复：`CollaborativeRunner.call`遇可恢复结构问题，依次R01分析与R02恢复；原答、分析、恢复、采用决定分别保存。没有分析结果或恢复失败不覆盖原树，同一逻辑更新恢复复用原任务。所有新prompt由专门subagent审阅，见34号记录。

当前终点：candidates → organized → framework → technical → analyzed → expanded → draft → directory。`storage/stages.py`另保留LEGACY_STAGES供旧兼容runner使用；默认新流程不接旧evaluation/merged/supplemented终点。

- `storage/stages.py::StageArchive`：内容寻址checkpoint、read_input只读校验依赖图、显式导入新run。源run必须终态；导入保留来源和所有问题，不称跨版本resume。
- `storage/runtime_source.py::capture_source`：冻结本次可执行包及prompt文本、哈希；runner把source_identity加入恢复校验。参数、代码或prompt改变后新建run。
- `CollaborativeRunner.run`：新增evaluation（B展开）、merged（AB融合）、supplemented（C补充）检查终点；每阶段保存checkpoint。这里只开放已实现的阶段，不提前暴露未实现的review等终点。
- `CollaborativeRunner.call`：目录任务在executor文本采用之后，进入独立结构采用。不可解析的文本仍保留调用成功审计，但不提供给下一业务消费者。
- `model/text_directory.py::parse`：普通缩进、常见混合编号、明确局部包装；parse/repair/invalid/no_content分开。allow_flat与allow_empty是显式任务契约，默认不放行平铺或空目录。中间可超过四级，最终单独检查。
- `storage/directory_history.py::DirectoryHistory`：独立轻量树版本、节点身份、原始来源、结构采用决定、版本前置校验及一次修复结果消费。SQLite新表directory_heads/directory_updates，不套旧P节点协议。
- `DirectoryFlow.adopt`：保存累计main树；失败不更换已有树，恢复不重复追加同一更新。阶段导入可保留原树节点身份。
- `model/text_tasks.py::render_prompt`：复用运行provider渲染来预览未注册prompt，不因此开放新的模型任务。
- `scripts/evaluate_directory_outputs.py`：9份冻结真实答案离线分类回放，写出原答、解析、结构采用及树。不是修复模型测试或全文覆盖验收。
- `scripts/probe_structure_repair.py`：独立结构修复prompt真实实验，复用TrainModelClient审计/票据、TokenBudget及DirectoryHistory，3例各提交一次，不注册主流程任务；首轮记录在reviews/structure_repair_real_20261116_01，0/3达到自动采用条件。
- `scripts/run_reading_batch.py --stop-after`：批次可按已实现阶段停止，新记录用America/New_York；历史时间戳不改写。

```bash
PYTHONPATH=src python -m bid_outline run --input /path/to/reading \
  --run /path/to/new-run --config /path/to/config --stop-after organized
PYTHONPATH=src python -m bid_outline run \
  --stage-input /path/to/source-run/stages/checkpoints/organized/a-HASH.json \
  --run /path/to/new-experiment --config /path/to/config --stop-after merged
```

第二条显式把旧阶段产物作为新实验数据，保留未处理范围和not_evaluated语义标记。stage-input与input互斥，不用于resume。新业务prompt须先由用户确认；硬修复目前仅有审阅稿和离线输入预览，尚未注册任务或接入自动模型调用。

下文是继承的0.16历史基础说明。涉及旧CollaborativeRunner.run、F01—F04、E04的部分不再是默认整体流程；其提取、材料包装、provider及存储能力仍被复用。定位新业务时优先使用上面的OverallRunner入口。

## 1. 最短阅读路径

1. `src/bid_outline/cli.py::execute`：配置、阅读适配、run锁、运行终点及导出。
2. `document/readers.py::read_document`：读取version=2 corrected片段和章节树，表格采用reader展开正文。
3. `document/source_index.py::SourceIndex`：原文与局部线索索引，提供有来源的完整元素。
4. `document/section_blocks.py::SectionBlocks`：章节身份、父子关系、完整候选块回取。
5. `document/location_rules.py`与`locate.py::position_hits`：明确章节规则、宽泛位置规则、位置内关键词。
6. `workflow/extraction.py::Extraction`：目录辅助、局部判断、候选块去重、锚定及按需整合。
7. `workflow/collaborative_runner.py::CollaborativeRunner.run`：当前业务总编排。
8. `workflow/text_runner.py::organize`：复用材料包装、感知阈值、切分和并发。
9. `model/text_tasks.py`、`model/executor.py`、train provider：输入渲染、预算、采用及审计。
10. `export/markdown.py::export_result`：整理结果或目录导出。

下文源码路径以`src/bid_outline/`为基准。

## 2. 当前流程

```text
cli.execute → read_document → CollaborativeRunner.run
  → SourceIndex + SectionBlocks：正文、章节身份及父子关系
  → DIRECT明确章节规则 + E01模型目录定位
      明确位置：直接建立完整章节候选，包含后代章节
      须知/合同/附件等宽泛位置：位置内关键词定位
        宽泛表达/符号 → E00少量同章节上下文判断
        保留/待核 → 对应完整小节；没有更细结构时取完整所在章节
  → 按类别合并父子重叠候选，保留独立位置和多类用途
  → 每个完整候选检查5000感知阈值和真实请求预算
      可容纳：单次处理；否则以2500正文tokens为目标结构切分
      direct：N01-A生成目录，N01-B/C整理要求
      anchors：E02多点原文锚定 → 固定Python回取
               A再N02-A转目录；B/C由E03整理；失败有限澄清后显式回退
  → 长候选分块结果按源序E03整合；短块直接采用
  → 多个同类候选按需E03整合
  → A目录直接采用，N02-B独立评审分册有界并发生成目录，源序收集
  → N03融合 → N04根据C补充（超长目录按E04明确子树归属处理）
  → F01范围清理 → F02响应表达 → F03结构整理 → F04标题与格式 → 程序渲染
```

关键词决定取哪个结构块，不决定块内哪行保留。完整候选以阅读模块已有章节/小节边界为准，不用编号猜测层级来缩小范围。不执行目录语义检查、自动修正或独立扩展建议。

## 3. 阅读与完整候选块

| 文件/接口 | 当前职责 |
|---|---|
| `readers.py::read_document` | 保留corrected章节树到metadata.reader_sections，片段保留section_id/chapter_id和完整来源；表格优先reader展开正文 |
| `source_index.py::SourceIndex` | 阅读元素与章节路径索引；局部行只用于找线索、局部判断，不用于筛除章节正文 |
| `section_blocks.py::SectionBlocks` | 优先按reader章节身份和parent_id建立节点；兼容旧适配产物的片段身份；缺身份时按连续路径和显式标题建立位置身份 |
| `SectionBlocks.matching` | E01返回真实路径/标题，多个同名位置视为歧义，不默认取第一处 |
| `SectionBlocks.document_for` | 取节点及后代的全部元素，保留原文顺序和完整text；设置完整范围来源，无shared_context碎片投影 |
| `SectionBlocks.located` | 一条LocatedRange对应一个完整章节块及类别、依据；record包含source_scope、section_key、section_path |
| `location_rules.py::DIRECT` | 明确格式编制、评审评分、技术/采购需求等章名直接建立候选，不再要求每行命中 |
| `location_rules.py::POSITIONS/LOCAL/WEAK` | 限定宽泛位置、提供局部线索及弱命中标记 |
| `locate.py::position_hits` | 仅产生定位证据；不再决定正文逐行取舍 |

同类父候选已包含子候选时只保留父块并合并依据，正文不重复；跨类别允许同一原文分别整理。宽泛位置有一个有效线索即可取该完整小节；排除一个弱线索不删除已由其他依据选中的块。E00节选排除不能授权丢弃未发送内容，保持待核。局部判断按章节身份隔离，同名不同章节不混合。

完整表格沿用reader展开text并标为expanded_table_text；原始单元格身份保留为来源上下文。为保持同一份正文，当前块不携带可触发原表行重渲染的table_rows，后续切分按展开文本偏移，不能声称精确单元格切片归属。

`SourceIndex.full_range/complete_units/document_for`保留历史局部片段逻辑，当前主选区不调用；`locate.py::locate`、`organization.py::route_organization`也不进入默认主流程。不要把原来的行筛选、表格逐字映射或A/B压C优先级接回主链路。

## 4. 分块、整理及整合

| 方法 | 职责 |
|---|---|
| `Extraction.locate` | 明确规则/E01直接选章；宽泛位置匹配与E00；完整回取和同类父子去重 |
| `CollaborativeRunner.run`的N02-B分册展开 | 复用Extraction.parallel与executor请求限额；独立分册并发、源序收集，失败/无内容沿既有处理，N03依赖融合仍串行 |
| `CollaborativeRunner.organize` | 直接处理locate给出的一个完整候选，不再按顶层章节重新合并独立小节 |
| `TextWorkflowRunner.organize(adaptive=True)` | 完整候选先计量，超5000或硬预算不足才切分，独立块并发并按规划源序返回 |
| `organization_material/material_tokens/perception_fits` | 资料分区、正文与必要条件计量、硬预算统一准入 |
| `token_chunks/split_chunk/expandable_tables` | 复用结构与负责范围切分；单元不可安全处理则明确失败 |
| `Extraction.anchors` | E02原文起止/中间锚点验证，最多一次修正，不默认取第一匹配，不执行模型生成代码 |
| `Extraction.summarize` | 单个已整理结果直接采用；分块/锚定原文/多位置按需整合；复用AdaptiveText；完整记录打包、超长单项继续切分、有限层数、失败保留分册 |

2500只指导触发拆分后的正文大小，正文加必要条件仍受5000和实际请求预算约束。没有“每章最多5—6块”的硬限制，依阅读模块实际边界和token量决定。原文、补充和程序失败不静默裁剪。输出nonempty和调用成功均不代表语义完整。

## 5. Prompt与provider

模板在`model/prompts/text/`，注册在`model/text_tasks.py`。模板版本staged-refinement-1，新分层模板为待用户审阅草稿。A直接目录、B/C原句要求；B目录显式保留列项和评价维度。

`TextMaterial`分body、context（位置）、supplement（来源补充）、feedback，所有资料位于任务说明之后的`---`后。OpenAI保留system角色与user任务/资料；train是一份完整query，不加裸system/user文字。runner规划和executor使用同一provider渲染；train input.md等于实际query，OpenAI审计用角色标题展示。旧P多角色train序列化兼容保留。

精确整答“无”标记no_content，空答案/失败不等于无内容；原始回复保留。E00仍为保留/排除/待核。已有目录后继突然返回无则保留草稿及问题。

## 6. 执行、恢复和产物

ModelExecutor复用逻辑并发、总调用额度、预算、指纹、逐任务采用及审计。train_batch.py复用query_list微批和共享票据；任务独立采用、乱序按ID、失败隔离，未知提交不盲目重提。text train优先，示例温度0、thinking关闭；不据此承诺准确性。

应用0.16.0，flow collaborative-directory-6，规则complete-section-rules-2，模板staged-refinement-1。需新run；旧版本仅只读status/export，不能跨新版本恢复。

```text
run/stages/
  section_index.json             章节身份/父子关系/元素数
  rule_candidates.json           章节范围内的定位线索，不是正文筛选结果
  local_screening.json           宽泛位置的局部判断和待核
  selected_ranges.json           完整候选章节及元素来源
  organization_plan_*.json       每个完整块的长度/触发原因/分块预算
  organized/A.md B.md C.md       模型整理产物
```

原始来源和采用权威仍为artifacts/SQLite，stages仅可读投影。stop_after=candidates/organized/directory依次控制终点；candidates在真实运行中仍会调用E01和必要E00。

## 7. 验证与诊断

- `tests/integration/test_complete_section_blocks.py`：完整评分项、无关键词子项、E01无需二次关键词、宽泛局部定位、同类父子去重、多类用途、同名章节身份、局部判断隔离、独立小节不重拼、S24真实表格及切分覆盖。
- `test_collaborative_extraction.py`：主流程、锚定、产物衔接、空内容、恢复和导出；弱线索测试在合同等宽泛位置，明确采购需求不再强制E00。
- `test_long_input.py`：感知阈值、长表、源序、失败分册和有限整合。
- `test_text_prompt_revision.py`：两种provider边界、实际HTTP模拟query/预算/input.md一致与原文保真。
- `scripts/evaluate_section_blocks.py`：复用24份阅读产物离线输出完整候选和N01输入，逐元素验证源文偏移覆盖和实际body一致，不运行模型。
- `scripts/evaluate_positioned.py/evaluate_location.py/evaluate_reading_location.py/evaluate_long_inputs.py`保留历史用途；不能把旧碎片规划结果当成本版本候选正文完整性的证据。

当前离线回放的E01关闭、E00待核保留；只验证已选块和输入覆盖，不证明定位召回、相关性或模型整理质量。既有reading状态与诊断继续保留；章节识别不完整会限制候选完整性。外部附件、图片和嵌入文件未自动补读。

0.15.1仅将独立N02-B分册改为有界并发；E01分页仍串行，未变更文件间调度、超时或模型接口配置。新增test_parallel_evaluation_drafts.py验证乱序完成仍源序融合、请求限额、失败及无内容隔离。当前代码版本变化需新run。

0.15.1验证：完整离线回归410项通过（19.01秒），新增3个N02-B并发集成用例，本轮真实模型调用0次。

批处理入口：scripts/run_reading_batch.py消费已有reading，独立文件进程和run，冻结src/prompt，每文件executor维持请求上限；默认5×4=20，HTTP600/train任务3600/轮询7200秒。progress.md和batch.json区分原阅读状态、生成状态及最终目录存在性。tests/integration/test_reading_batch.py覆盖容量、冻结代码CLI模拟、文件调度及失败隔离。真实批次入口记录在PROJECT_CONTEXT，避免重复启动。


## train窗口参数修正（0.15.2）

用户确认train的max_tokens表示总模型窗口。`model/train_client.py::wire_request`发送`config.service_context_tokens`，单条/微批均经过这里；不能发送逻辑请求中的生成预留`request.max_tokens`。`config.max_tokens`继续用于TokenBudget的本地生成预留，以及OpenAI请求的最大输出额度。train未单独传输出上限，不将本地预留视为服务强制输出限制。

`cli.doctor`输出train_wire_max_tokens、含义total_model_window及local_generation_reserve_tokens。request.json保留逻辑参数，实际提交以request.http.json和train_batches下train.submit.request.json为准。executor指纹1.9.1及代码0.15.2要求新run，旧批次快照与审计原样保留。20K/40K窗口回归分别验证20480/40000，逻辑窗口16000和预留4096故意设不同值，以防混用；OpenAI仍传8192输出上限。本次不改变示例服务窗口20480，也不调用真实模型。

0.15.2验证：完整离线415项通过（29.61秒），单条/微批20480与40000服务窗口均经模拟HTTP验证；doctor本地检查通过，真实模型请求0次。

服务接口字段、max_tokens语义、三层超时、并发、提交与轮询示例见[26号服务调用说明](26_模型服务调用说明.md)。

提示设计维护入口：docs/27_Prompt设计原则与示例.md；这里只描述当前代码职责，不从旧v0.1字段模板反推当前E/N业务契约。

## 0.16.0 分层优化与中间结果长度处理

- `model/text_directory.py`：宽容解析缩进、编号、Markdown标题；显式信号决定层级，平排或跳级诊断保留；render统一缩进。旧P的markdown_directory协议不接入。
- `workflow/adaptive_text.py`：中间文本按实际请求计量，按行/段落偏移无损切分；目录优先完整子树，祖先作为上下文；输出过长交下一消费者继续分片，有限整合不收敛保留分册。
- `workflow/directory_flow.py`：N03/N04完整请求准入；长目录E04选择真实子树路径，同一要求允许多个归属及新增；未选子树由程序保留。F01—F04逐层优化，失败保留上版、结构不明确或超四级不标最终完成。
- `Extraction.summarize`委托AdaptiveText；已有E03-A/B/C按资料类型接续，新增E03-D接续B展开后的目录片段。
- N05仅历史兼容。原文定位和N01-A/B/C筛选未调整，跨类别遗漏仍是已知限制。
- stages/refinement/F01—F04.md及exports/refinement保存各层结果，c_consumption.json记录每份C的执行状态与处理产物，语义质量仍未自动验收。
- 新任务通过text_tasks注册进入预算、thinking覆盖、审计和指纹。代码/流程/模板变化后使用新run；train窗口语义与服务参数不变。

0.16.0离线验证：完整回归441项通过（20.61秒）；新增目录解析和长目录编排用例验证有限处理、源序与局部范围保留。9个真实旧样本31份材料/46片的输入规划通过，无新模型调用。详见reviews/staged_refinement_20261112_v016/验证报告.md。
