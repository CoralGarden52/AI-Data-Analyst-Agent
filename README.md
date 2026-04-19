# QueryMind

一个面向复杂业务数仓场景的 AI 数据分析系统。用户通过自然语言提问，系统自动完成语义理解、选表、SQL 生成、执行与修复，并输出图表建议与分析洞察。

## 演示视频

![演示动图](./demo.gif)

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

本项目采用多 Agent 分工协作，而非单次大模型直出。
主编排入口：`backend/app/services/orchestrator.py`

1. `SemanticLearningAgent`（语义学习与选表）
- 职责：解析问题意图并筛选候选表。
- 输入：问题、术语词典、语义层与元数据。
- 输出：`intent`、`selected_tables`、`schema_context`、`join_hints`。
- 代码：`backend/app/services/semantic_learning_agent.py`

2. `LangChainSQLAgentService`（SQL 生成）
- 职责：在限定表范围内生成可执行 SQL。
- 输入：问题、`schema_context`、候选表。
- 输出：候选 SQL、最终 SQL、生成轨迹。
- 代码：`backend/app/services/langchain_sql_agent.py`

3. `SQLReviewAgent`（SQL 语义审查）
- 职责：执行前做业务语义校验。
- 规则：关注时间桶、分组粒度与问题一致性。
- 输出：`pass/fail` 与失败原因。
- 代码：`backend/app/services/sql_review_agent.py`

4. `RepairAgent`（错误分类与修复）
- 职责：按错误类型做定向修复，避免整条重写。
- 覆盖：表/列不存在、语法错、空结果、超时、业务歧义。
- 策略：规则优先，无效再回退 LLM。
- 代码：`backend/app/services/repair_agent.py`

5. `InsightAgent`（默认洞察）
- 职责：生成简要洞察与图表建议。
- 输出：标题、关键发现、图表建议、后续方向。
- 代码：`backend/app/services/insight_agent.py`

6. `DatabaseAnalystAgent`（分析顾问）
- 职责：统一提供问题建议入口。
- 协作：委托 `NextQuestionAgent` 生成追问。
- 场景：`/suggested-questions` 与分析后推荐。
- 代码：`backend/app/services/database_analyst_agent.py`

7. `NextQuestionAgent`（后续问题生成）
- 职责：基于当前结果生成高价值追问（默认 3 条）。
- 输入：数据集 ID、原问题、分析摘要。
- 输出：可执行追问列表。
- 代码：`backend/app/services/next_question_agent.py`

8. `ReportAgent`（智能报告）
- 职责：把分析结果整理为可传播报告。
- 输出：`answer_markdown` + `echarts_option`。
- 价值：缩短“查数到出报告”路径。
- 代码：`backend/app/services/report_agent.py`

9. `SchemaAgent`（兼容/预留）
- 职责：提供规则式选表与 Join 推断。
- 定位：兼容模块，主链路由 `SemanticLearningAgent` 驱动。
- 代码：`backend/app/services/schema_agent.py`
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

