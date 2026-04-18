# 前端运行说明（Vue + ECharts）

## 启动步骤

```bash
cd frontend
npm install
npm run dev
```

开发服务器地址：`http://127.0.0.1:5173`

## 接口代理

已配置代理规则：

- `/api/*` -> `http://127.0.0.1:8000/*`

因此请先启动后端服务（在 `backend` 目录执行 `python run.py`）。
