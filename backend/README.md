# 后端运行说明

本目录为 AI-Data-Analyst-Agent 后端服务（FastAPI）。

## 环境要求

- Python 3.10+
- 建议使用虚拟环境

## 安装依赖

```bash
pip install -r requirements.txt
```

## 启动服务

```bash
python run.py
```

默认监听：`0.0.0.0:8000`

## 环境变量

项目按以下顺序加载环境变量：

1. `backend/.env`
2. 项目根目录 `.env`

常用配置：

- `OPENAI_API_KEY` 或 `LLM_API_KEY`
- `OPENAI_BASE_URL` 或 `LLM_BASE_URL`
- `MODEL_NAME` 或 `LLM_MODEL_ID`
- `DATABASE_URL`（可选，不填则使用本地 SQLite 示例库）
- `DEFAULT_DATASET_ID`（可选）

## 常用接口

- `GET /healthz`：健康检查
- `GET /datasets`：数据集列表
- `POST /analyze`：分析主接口（SSE 流式）
- `POST /report/generate`：报告生成

## 本地联调建议

1. 先启动后端。
2. 再启动前端（`../frontend`），通过 `/api` 代理访问后端。
