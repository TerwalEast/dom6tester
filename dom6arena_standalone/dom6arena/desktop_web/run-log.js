"use strict";

// A task may fail before a single result (or even an archive ID) exists.
// Keep the event transcript attached to its export button after it stops.
class RunLog {
  constructor(button, panel = null) {
    this.lines = [];
    this.entries = new Set();
    this.panel = panel;
    this.start = Date.now();
    this.finished = false;
    button.hidden = false;
    button.onclick = () => this.download();
    if (!panel) return;
    this.stage = panel.querySelector("#run-stage");
    this.output = panel.querySelector("#run-log");
    this.toggle = panel.querySelector("#toggle-run-log");
    this.toggle.onclick = () => this.expand(this.output.hidden);
    this.expand(false);
    this.output.textContent = "";
    panel.dataset.state = "running";
    panel.hidden = false;
    const tick = () => {
      const seconds = Math.floor((Date.now() - this.start) / 1000);
      panel.querySelector("time").textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
    };
    this.timer = setInterval(tick, 1000);
    tick();
  }

  expand(open) {
    this.toggle.setAttribute("aria-expanded", String(open));
    this.output.hidden = !open;
    if (open) {
      this.output.scrollTop = this.output.scrollHeight;
      this.panel.scrollIntoView({block:"nearest", behavior:"instant"});
    }
  }

  record(event) {
    if (event.entry) this.entries.add(event.entry);
    let message = event.message || event.error || event.line;
    if (event.cancelled) message = "已取消，已完成的存档已保留";
    else if (event.exit && !this.failed) message = this.lastError || "测试进程退出，代码 " + event.exit;
    if (!message) return;
    if (event.error || event.line) this.lastError = event.error || event.line;
    const stamp = new Date().toLocaleTimeString("zh-CN", {hour12:false});
    const line = event.log || (stamp + "  " + (event.entry ? event.entry + " · " : "") + message);
    this.lines.push(line);
    const failed = event.failed || (event.exit && !event.cancelled);
    if (failed) this.failed = true;
    if (event.done || failed || event.cancelled) this.finished = true;
    if (!this.panel) return;
    const box = this.output;
    const follow = box.hidden || box.scrollHeight - box.scrollTop - box.clientHeight < 20;
    box.append(document.createTextNode(line + "\n"));
    if (follow) box.scrollTop = box.scrollHeight;
    this.stage.textContent = message;
    if (failed) {
      this.panel.dataset.state = "failed";
      this.expand(true);
    } else if (event.done || event.cancelled) {
      this.panel.dataset.state = event.cancelled ? "cancelled" : "done";
    }
  }

  stop() {
    clearInterval(this.timer);
  }

  download() {
    const name = this.entries.size === 1 ? [...this.entries][0] : "Dom6Tester-" + this.start;
    const link = document.createElement("a");
    link.download = name + "-batch.log";
    link.href = URL.createObjectURL(new Blob(["\ufeff", this.lines.join("\n"), "\n"], {type:"text/plain;charset=utf-8"}));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
}
