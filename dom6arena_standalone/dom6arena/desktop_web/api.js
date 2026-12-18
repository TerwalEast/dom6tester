"use strict";

// Only this adapter knows the HTTP transport. Paths passed through settings
// are opaque host values. Entries and task tokens are independent identifiers.
function endpoint(action, args = null) {
  const url = new URL(action, location.href);
  if (args) url.search = new URLSearchParams(args).toString();
  return url.href;
}

async function api(action, args = null, body = null) {
  const response = await fetch(endpoint(action, args), body === null ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "本地服务请求失败 " + response.status);
  }
  return action === "plane" ? response.arrayBuffer() : response.json();
}

class TestTask {
  constructor(token) {
    if (!token) throw new Error("缺少任务编号");
    this.token = token;
  }
  static async start(action, body) {
    const {task} = await api(action, null, body);
    return new TestTask(task);
  }
  async *updates() {
    let offset = 0;
    while (true) {
      const page = await api("progress", {task:this.token, offset});
      yield page.events;
      if (page.done) return;
      offset = page.offset;
      await new Promise(resolve => setTimeout(resolve, 500));
    }
  }
  cancel() {
    return api("cancel", null, {task:this.token});
  }
}

