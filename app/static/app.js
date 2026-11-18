/* 电商售后智能客服前端逻辑（Vue3 CDN，免构建）。

功能：聊天收发 / 结构化卡片渲染 / 主题切换（存 L2）/ 用户身份模拟器 /
开发者调试模式（?debug=1：轨迹面板）。
*/
const { createApp } = Vue;

// 种子档案里的中文主题值 → 主题 key 映射（L2 种子是"深色/浅色/默认"）
const THEME_MAP = { 深色: "dark", 浅色: "light", 默认: "light", dark: "dark", light: "light", mall: "mall" };

createApp({
  data() {
    return {
      debug: new URLSearchParams(location.search).has("debug"),  // 调试模式入口（决策 2）
      theme: "light",
      users: [],
      currentUser: "u1001",
      sessionId: "web-" + Date.now(),
      messages: [],
      traces: [],
      draft: "",
      sending: false,
    };
  },

  async mounted() {
    await this.loadUsers();
    await this.loadProfile();  // 进入页面恢复主题（记忆活演示）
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
      // 切换模拟用户：重置会话（多轮状态按 session 隔离）
      this.sessionId = "web-" + Date.now();
      this.messages = [];
      this.traces = [];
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
        this.messages.push({ role: "assistant", reply: data.reply, trace: this.findHitLayer(data.trace) });
        this.traces.unshift({ question: text, layers: data.trace });
      } catch (e) {
        this.messages.push({ role: "assistant", reply: { type: "text", content: "网络错误，请稍后重试。", actions: [] }, trace: null });
      }
      this.sending = false;
      this.$nextTick(() => {
        const box = this.$refs.msgBox;
        box.scrollTop = box.scrollHeight;
      });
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
