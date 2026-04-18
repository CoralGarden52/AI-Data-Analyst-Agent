# AI-Data-Analyst-Agent

一个面向复杂业务数仓场景的 AI 数据分析系统。用户通过自然语言提问，系统自动完成语义理解、选表、SQL 生成、执行与修复，并输出图表建议与分析洞察。

## 演示视频

<video src="./demo.mp4" controls width="960"></video>

如当前平台不支持内嵌播放，可直接打开视频文件：[demo.mp4](./demo.mp4)

## 痛点分析（现有项目的机会窗口）

在调研 DB-GPT、Vanna、WrenAI、Multi-Agent-Text2SQL 等方案后，常见短板主要有三类：

1. Schema 理解停留在“列举表名”
- 直接把全量表结构喂给 LLM，在多表数仓（几十到上百张表）中噪音过高。
- 列名缩写语义不稳定。
- 数据质量风险（如异常空值）缺乏结构化识别。

2. 自修复偏向“整条重写”
- SQL 出错后常常整条重生，缺少错误分类与定向修复。
- 可解释性和可控性弱，重试成本高，结果不稳定。

3. 分析止步于“返回表格”
- 结果虽然可查，但未形成可直接用于业务沟通的洞察与建议。

## 目前实现（本项目已落地能力）

### 1) Schema 智能检索与语义缩表
- 表关系图检索（NetworkX）+ 历史 JOIN 模式加权。
- 列级语义召回（sentence-transformers + Faiss，支持降级检索）。
- 业务术语注册表（术语、别名、默认表、定义）参与检索与加权。

### 2) 错误分类驱动的定向修复
- 按错误类型分流：表/列不存在、语法错误、空结果、性能超时、业务歧义。
- 先走规则化定向修复，再回退 LLM 修复，避免“一刀切重写”。

### 3) 全链路工作流编排
- LangGraph 主链路：`意图解析 -> schema linking -> SQL 生成 -> 执行 -> 修复 -> 洞察`。
- 返回 SQL 尝试、修复动作、推理轨迹、证据链，便于复盘与调试。

### 4) 洞察与报告输出
- 输出洞察摘要、图表建议、下一步问题建议。
- 支持报告生成 Agent，产出 Markdown 报告与 ECharts 配置。

### 5) 复杂业务示例数仓
- 内置 `ops_quality` 示例数仓（15+ 表），覆盖订单、营销、库存、履约、结算、风控、工单等场景。

## 项目中的智能体

本项目不是“单一大模型一次性出结果”，而是由多个专职 Agent 按阶段协作完成一次分析。  
主编排入口：`backend/app/services/orchestrator.py`

1. `SemanticLearningAgent`（语义学习与选表 Agent）
- 核心职责：把自然语言问题转成结构化分析意图（指标、维度、时间范围、过滤条件），并结合语义层做候选表筛选。
- 输入：用户问题、语义层配置、业务术语词典、元数据。
- 输出：`intent`、`selected_tables`、`schema_context`、`join_hints`、语义匹配说明。
- 价值：在 SQL 生成前先“缩表+定语义”，降低多表场景下选错表概率。
- 代码位置：`backend/app/services/semantic_learning_agent.py`

2. `LangChainSQLAgentService`（SQL 生成 Agent）
- 核心职责：在限定表范围下生成 SQL，支持多模型依次尝试与 SQL checker 校验。
- 输入：问题文本、`schema_context`、候选表列表。
- 输出：候选 SQL、最终 SQL、生成轨迹（模型、事件、策略）。
- 价值：把“可执行 SQL 生成”标准化，并通过多模型与规则兜底提高成功率。
- 代码位置：`backend/app/services/langchain_sql_agent.py`

3. `SQLReviewAgent`（SQL 语义审查 Agent）
- 核心职责：执行前做业务语义审查，而不仅是语法检查。
- 典型规则：趋势问题必须有时间桶；聚合查询要匹配足够的 `GROUP BY`；维度粒度要与问题一致。
- 输入：问题、结构化意图、候选 SQL。
- 输出：`pass/fail` 与可解释失败原因。
- 代码位置：`backend/app/services/sql_review_agent.py`

4. `RepairAgent`（错误分类与定向修复 Agent）
- 核心职责：对执行失败进行分类，再按类型进行定向修复，而非默认整条 SQL 重写。
- 已覆盖类型：表/列不存在、语法错误、空结果、性能超时、业务歧义。
- 修复策略示例：近似列名替换、重复 LIMIT 清理、过滤条件放宽、超时限流、自动补齐分组逻辑。
- 回退策略：规则修复无效时再尝试 LLM 修复。
- 代码位置：`backend/app/services/repair_agent.py`

5. `InsightAgent`（默认洞察 Agent）
- 核心职责：对查询结果做基础洞察总结与图表类型建议。
- 当前输出：摘要标题、关键发现、图表建议、后续探索方向。
- 注意：当前为轻量洞察，后续将增强异常检测、同比环比与结构化归因。
- 代码位置：`backend/app/services/insight_agent.py`

6. `DatabaseAnalystAgent`（分析顾问 Agent）
- 核心职责：作为“问题建议入口”对外提供统一能力，负责起始问题与后续追问建议。
- 协作方式：内部委托 `NextQuestionAgent` 生成建议问题。
- 使用场景：`/suggested-questions` 接口与分析完成后的追问推荐。
- 代码位置：`backend/app/services/database_analyst_agent.py`

7. `NextQuestionAgent`（后续问题生成 Agent）
- 核心职责：根据本次分析结果与上下文，生成下一步最有价值的问题（默认 3 条）。
- 输入：数据集 ID、原问题、分析结果摘要（表、列、行数、SQL、洞察）。
- 输出：可执行、可追问的问题列表。
- 代码位置：`backend/app/services/next_question_agent.py`

8. `ReportAgent`（智能报告 Agent）
- 核心职责：把分析结果转成可传播的业务报告，而不仅是原始表格。
- 输出形态：`answer_markdown` + `echarts_option`（可直接渲染图表）。
- 价值：缩短“查到数据 -> 写报告”的路径。
- 代码位置：`backend/app/services/report_agent.py`

9. `SchemaAgent`（兼容/预留 Agent）
- 核心职责：提供规则式的选表与 Join 推断（基于词面匹配与关系图最短路径）。
- 当前定位：兼容模块，主链路优先由 `SemanticLearningAgent` 驱动。
- 代码位置：`backend/app/services/schema_agent.py`

### 协作流程（一次分析请求）

`SemanticLearningAgent -> LangChainSQLAgentService -> SQLReviewAgent -> Execution -> RepairAgent(必要时循环) -> InsightAgent -> DatabaseAnalystAgent/NextQuestionAgent`

这个流程由 `AnalysisOrchestrator` 统一调度，形成可追踪的全链路分析闭环。

## 未来规划

### 一、智能报告与可视化
- 在查询结果之上自动生成商业分析报告（趋势、异常、关键指标）。
- 自动插入图表并形成“可直接沟通”的分析结论与建议。
- 目标：从“可查询”升级为“可决策支持”。

### 二、UI 交互创新（对话式智能查询）
- 通过对话 + 可视化组件实现交互式问数。
- 支持参数化筛选（时间、地区等）并驱动动态图表更新。
- 目标：降低使用门槛，提升分析体验与展示效果。

### 三、结构化 Insight 生成（深度分析）
- 自动识别数值列，补充同比/环比分析。
- 基于 IQR 等方法做异常检测与高亮。
- 固化输出结构：`结论 -> 支撑数据 -> 可能原因 -> 建议行动`。

### 四、可量化 Eval 与测试体系
- 建立私有评测集，参考 Spider/BIRD 思路。
- 引入 EX、VES 等指标做版本对比。
- 增加模块单测：schema 召回率、修复成功率、关键链路回归。

## 快速开始

### 1) 启动后端

```bash
cd backend
pip install -r requirements.txt
python run.py
```

后端默认地址：`http://127.0.0.1:8000`

### 2) 启动前端

```bash
cd frontend
npm install
npm run dev
```

前端默认地址：`http://127.0.0.1:5173`

## 主要接口

- `GET /healthz`：健康检查
- `GET /datasets`：数据集列表
- `POST /analyze`：核心分析接口（SSE 流式返回）
- `POST /report/generate`：报告生成
