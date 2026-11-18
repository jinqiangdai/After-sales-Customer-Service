/* 电商售后智能客服前端逻辑（Vue3 CDN，免构建）。

功能：聊天收发 / 结构化卡片渲染 / 主题切换（存 L2 + 绑 html）/ 用户身份模拟器 /
开发者调试模式（?debug=1：轨迹面板）/ 刷新恢复对话（localStorage 快照 + 复用会话）。
*/
const { createApp } = Vue;

// 种子档案里的中文主题值 → 主题 key 映射（L2 种子是"深色/浅色/默认"）
const THEME_MAP = { 深色: "dark", 浅色: "light", 默认: "light", dark: "dark", light: "light", mall: "mall" };

// localStorage 快照键：刷新后恢复消息显示并沿用 sessionId（后端 L1 多轮状态也续上）
const STORE_KEY = "aftersales_chat_v1";

function loadStore() {
  try {
    return JSON.parse(localStorage.getItem(STORE_KEY)) || {};
  } catch (e) {
    return {};
  }
}

createApp({
  data() {
    const store = loadStore();
    return {
      debug: new URLSearchParams(location.search).has("debug"),  // 调试模式入口
      theme: "light",
      users: [],
      currentUser: "u1001",
      sessionId: store.sessionId || "web-" + Date.now(),
      messages: store.messages || [],
      traces: store.traces || [],
      draft: "",
      sending: false,
    };
  },

  watch: {
    // 主题变量绑在 <html> 上（body 等所有元素统一继承，用户实测修复）
    theme(v) {
      document.documentElement.setAttribute("data-theme", v);
    },
  },

  async mounted() {
    document.documentElement.setAttribute("data-theme", this.theme);  // 初始主题
    await this.loadUsers();
    await this.loadProfile();  // 进入页面恢复主题（记忆活演示）
    // 刷新恢复的对话直接定位到底部
    this.$nextTick(() => this.scrollToBottom());
  },

  methods: {
    typeLabel(type) {
      const labels = {
        text: "", logistics: "📦 物流轨迹", order: "📋 订单信息", order_overview: "📋 订单全景",
        return_result: "↩️ 退货申请", ticket: "🎫 工单", handoff: "👤 转人工",
        warranty: "🛡️ 保修政策", policy: "📄 政策依据",
      };
      return labels[type] || "";
    },

    persist() {
      // 快照：sessionId + 消息 + 轨迹（刷新恢复，对话不丢）
      localStorage.setItem(
        STORE_KEY,
        JSON.stringify({ sessionId: this.sessionId, messages: this.messages, traces: this.traces })
      );
    },

    async loadUsers() {
      const res = await fetch("/api/users");
      this.users = await res.json();
    },

    async loadProfile() {
      const res = await fetch("/api/profile/" + this.currentUser);
      const p = await res.json();
      this.theme = THEME_MAP[p.theme_preference] || "light";
    },

    onUserChange() {
      // 切换模拟用户：重置会话（多轮状态按 session 隔离），清空快照
      this.sessionId = "web-" + Date.now();
      this.messages = [];
      this.traces = [];
      this.persist();
      this.loadProfile();
    },

    async onThemeChange() {
      // 主题自选即存 L2（theme_preference），下次进入自动恢复
      await fetch("/api/profile/theme", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: this.currentUser, theme: this.theme }),
      });
    },

    async send() {
      const text = this.draft.trim();
      if (!text || this.sending) return;
      this.sending = true;
      this.messages.push({ role: "user", text });
      this.draft = "";
      // 发送后立即滚动：自己的消息与"正在思考"气泡立即可见（用户实测建议）
      this.$nextTick(() => this.scrollToBottom());
      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            session_id: this.sessionId,
            user_id: this.currentUser,
            message: { role: "user", content: text },
          }),
        });
        const data = await res.json();
        // 可选项（暂不做）：伪流式——回复到达后打字机式分段渲染 + 平滑滚动跟随，
        // 零后端改动；真 SSE 流式成本高且规则层毫秒级返回无收益。
        this.messages.push({ role: "assistant", reply: data.reply, trace: this.findHitLayer(data.trace) });
        this.traces.unshift({ question: text, layers: data.trace });
        this.persist();
      } catch (e) {
        this.messages.push({ role: "assistant", reply: { type: "text", content: "网络错误，请稍后重试。", actions: [] }, trace: null });
      }
      this.sending = false;
      this.$nextTick(() => {
        // 光标回到输入框（用户实测：发送后需要再点击一次才能继续输入）
        this.$refs.inputBox.focus();
        // 回复完成条件滚动：仅当用户仍在底部附近才滚（往上翻历史时不打扰）
        this.scrollToBottomIfNear();
      });
    },

    scrollToBottom(smooth = false) {
      const box = this.$refs.msgBox;
      if (!box) return;
      if (smooth) {
        box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
      } else {
        box.scrollTop = box.scrollHeight;
      }
    },

    isNearBottom(threshold = 80) {
      const box = this.$refs.msgBox;
      if (!box) return true;
      return box.scrollHeight - box.scrollTop - box.clientHeight < threshold;
    },

    scrollToBottomIfNear() {
      if (this.isNearBottom()) this.scrollToBottom(true);
    },

    findHitLayer(trace) {
      // 找命中的层（轨迹迷你条展示用）
      for (const name of ["rule", "context", "rag", "tool"]) {
        const t = trace[name];
        if (t && t.matched) {
          return { layer: name, rule_id: t.rule_id, confidence: t.confidence, cost_ms: t.cost_ms };
        }
      }
      return null;
    },
  },
}).mount("#app");
