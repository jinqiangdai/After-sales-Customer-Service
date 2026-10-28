# 电商售后智能客服

聚焦售后场景的智能客服系统（面试演示项目）。

- 协作规则与产品文档（PRD）：[agent.md](agent.md)
- 技术选型记录：[docs/技术选型.md](docs/技术选型.md)

## 项目结构

```
app/
├── main.py           # FastAPI 入口
├── config.py         # 配置体系（环境变量 + .env）
├── api/              # 对外接口（聊天 API）
├── core/             # 核心组件（统一 LLM Client、数据结构）
├── funnel/           # 三层漏斗（意图识别：规则层 → 上下文层 → 工具层）
├── rules/            # 业务规则引擎 + 流程库（skill 沉淀共用基础设施）
├── memory/           # 四层记忆（Redis + 双时间机制）
├── rag/              # RAG 检索（BGE + FAISS/Chroma）
└── tools/            # 工具集（Function Calling）
```

## 启动

1. 创建虚拟环境并安装依赖：
   ```bash
   python -m venv .venv
   .venv/Scripts/activate     # Windows
   pip install -r requirements.txt
   ```
2. 复制 `.env.example` 为 `.env`，填入 DeepSeek 的 API Key。
3. 启动：
   ```bash
   uvicorn app.main:app --reload
   ```
   健康检查 http://127.0.0.1:8000/health ，接口文档 http://127.0.0.1:8000/docs
