# 电商售后智能客服

聚焦售后场景的智能客服系统（面试演示项目）。

## 文档索引

- 协作规则与产品需求（PRD）：[agent.md](agent.md)（项目宪法，工作前必读）
- 技术选型记录：[docs/技术选型.md](docs/技术选型.md)
- 开发决策日志：[docs/开发决策日志.md](docs/开发决策日志.md)（面试回顾用）

## 项目结构

```
电商售后智能客服/
├── agent.md                # 项目宪法：协作规则 R1~R7 + PRD
├── CLAUDE.md               # 会话入口，指向 agent.md
├── requirements.txt        # 依赖清单（后续模块依赖已注释待启用）
├── .env.example            # 配置模板（.env 含密钥，git 忽略）
├── app/                    # 后端代码包，目录结构与五大能力一一对应
│   ├── main.py             # FastAPI 入口（/health + 路由挂载）
│   ├── config.py           # 配置体系（LLM 供应商/漏斗阈值/转人工阈值均可配）
│   ├── api/                # 对外接口层（聊天 API，待接 pipeline）
│   ├── core/               # 核心组件：统一 LLM Client（供应商可切换）、数据结构
│   ├── funnel/             # 三层漏斗：规则层（✅）→ 上下文层 → 工具层
│   ├── rules/              # 规则引擎：加载器 + 匹配引擎（意图规则与业务规则共用）
│   ├── memory/             # 四层记忆：最小 L1（✅，Redis），L2~L4 待开发
│   ├── rag/                # RAG 检索（BGE + FAISS/Chroma，待开发）
│   └── tools/              # 工具集 Function Calling（待开发）
├── data/                   # 模拟业务数据（演示血肉）
│   ├── orders.json         # 订单（含双时间状态轨迹）
│   ├── logistics.json      # 物流轨迹
│   ├── users.json          # 用户档案（L2 种子）
│   ├── history_cases.json  # 历史案例（L4 种子）
│   ├── rules/              # 规则表：意图分派 + 退换货/运费险/保修政策（改配置不改代码）
│   └── docs/               # 11 篇政策文档（RAG 检索输入）
├── docs/                   # 项目文档：技术选型记录 + 开发决策日志
├── tests/                  # pytest 测试（规则层 11 用例）
├── scripts/                # 辅助脚本（Redis 中文回环测试）
└── .claude/skills/archive/ # 存档 skill（决策后快照流程，R6）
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
