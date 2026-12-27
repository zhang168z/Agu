# Magpie 大模型复盘集成指南

Agu 支持通过本地 OpenAI 兼容网关 **Magpie**（默认 `http://127.0.0.1:3425/v1`）获取可用大模型列表，
并将本地确定性 JSON 证据连同预设复盘提示词提交给大模型生成结构化复盘报告。

## 环境变量（可选，放在 `.env`）

```env
AGU_MAGPIE_ENABLED=true
AGU_MAGPIE_BASE_URL=http://127.0.0.1:3425/v1
AGU_MAGPIE_API_KEY=
AGU_MAGPIE_MODEL=
AGU_MAGPIE_TIMEOUT_SECONDS=90
```

> `AGU_MAGPIE_API_KEY` 仅在后端请求头中使用，绝不会通过 API 响应返回或写入日志。

## 已保存的复盘提示词

- 仓库默认模板：
  - `prompts/daily_market_review.md`（每日大盘复盘）
  - `prompts/stock_research_review.md`（个股深度复盘）
- 本地自定义覆盖：将同名 `.md` 文件放到 `<AGU_DATA_DIR>/prompts/` 即可自动优先加载。

## 接口

- `GET /api/v1/research/magpie/status?probe=true`：探测 Magpie 连通性与可用模型列表
- `GET /api/v1/research/magpie/prompts`：查看当前生效的复盘提示词模板
- `POST /api/v1/research/magpie/review`：执行大模型复盘并保存至 `<AGU_DATA_DIR>/reports/llm_review_*.md`
