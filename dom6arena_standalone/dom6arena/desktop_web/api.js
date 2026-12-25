"use strict";

// Only this adapter knows the HTTP transport. Paths passed through settings
// are opaque host values. Entries and task tokens are independent identifiers.
function endpoint(action, args = null) {
  const url = new URL(action, location.href);
  if (args) url.search = new URLSearchParams(args).toString();
  return url.href;
}

// Closing or navigating away releases the stream. Switching to another tab
// leaves it connected even if the browser throttles JavaScript timers.
function watchDesktop(onQuit) {
  const name = "dom6tester:" + location.pathname;
  let stream, peers, lock;
  function listen() {
    stream = new EventSource(endpoint("window"));
    stream.addEventListener("quit", onQuit);
  }
  function connect() {
    if (stream || lock || !window.EventSource) return;
    if (!navigator.locks || !window.BroadcastChannel) return listen();
    // One stream per browser, so duplicate tabs don't exhaust HTTP/1 sockets.
    // When the owner leaves, the next tab in the lock queue takes over.
    peers = new BroadcastChannel(name);
    peers.onmessage = event => {
      if (event.data !== "quit") return;
      disconnect();
      onQuit();
    };
    lock = new AbortController();
    const {signal} = lock;
    navigator.locks.request(name, {signal}, () => {
      if (signal.aborted) return;
      listen();
      return new Promise(release => signal.addEventListener("abort", release, {once:true}));
    }).catch(() => {
      if (!signal.aborted) listen();
    });
  }
  function disconnect() {
    stream?.close();
    peers?.close();
    lock?.abort();
    stream = peers = lock = null;
  }
  window.addEventListener("pagehide", disconnect);
  window.addEventListener("pageshow", connect);
  connect();
  return () => {
    window.removeEventListener("pagehide", disconnect);
    window.removeEventListener("pageshow", connect);
    peers?.postMessage("quit");
    disconnect();
  };
}

async function api(action, args = null, body = null, onProgress = null) {
  const response = await fetch(endpoint(action, args), body === null ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "本地服务请求失败 " + response.status);
  }
  if (action === "plane") return readPlanePayload(response, onProgress);
  if (action === "map-units" || action === "map-flags") return response.arrayBuffer();
  return response.json();
}

// The length-prefixed header contains every province centre. It can be
// projected while the two little-endian raster layers are in flight.
async function readPlanePayload(response, onProgress) {
  const total = Number(response.headers.get("Content-Length"));
  const stream = onProgress && total > 0 && response.body?.getReader;
  const bytes = stream ? new Uint8Array(total) : new Uint8Array(await response.arrayBuffer());
  const view = new DataView(bytes.buffer);
  let header, start;
  function decode(end) {
    if (!header && end >= 4) {
      start = 4 + view.getUint32(0, true);
      if (start > bytes.length) throw new Error("地图头部数据不完整");
      if (end < start) return;
      header = JSON.parse(new TextDecoder().decode(bytes.subarray(4, start)));
      const {width, height, anchors} = header;
      const stride = header.heights === true ? 4 : 2;
      if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 ||
          !Array.isArray(anchors) || bytes.length - start !== width * height * stride) {
        throw new Error("地图像素数据不完整");
      }
    }
    if (header) onProgress?.(header, (end - start) / (bytes.length - start));
  }
  if (stream) {
    const reader = response.body.getReader();
    let received = 0;
    try {
      for (;;) {
        const {done, value} = await reader.read();
        if (done) break;
        if (received + value.length > total) throw new Error("地图数据长度不符");
        bytes.set(value, received);
        received += value.length;
        decode(received);
      }
    } catch (error) {
      await reader.cancel().catch(() => {});
      throw error;
    } finally {
      reader.releaseLock();
    }
    if (received !== total) throw new Error("地图像素数据不完整");
  } else decode(bytes.length);
  if (!header) throw new Error("地图头部数据不完整");
  const pixels = new Uint16Array(header.width * header.height);
  for (let i = 0; i < pixels.length; i++) pixels[i] = view.getUint16(start + i * 2, true);
  if (header.heights !== true) return {...header, pixels};
  const heights = new Int16Array(pixels.length);
  start += pixels.byteLength;
  for (let i = 0; i < heights.length; i++) heights[i] = view.getInt16(start + i * 2, true);
  return {...header, pixels, heights};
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

