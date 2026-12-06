const $ = (id) => document.getElementById(id);
const STREAM_URL = `${location.origin}/api/stream.mjpg`;

let pollTimer = null;
let liveTimer = null;

// style, alpha and quality apply on the next frame; a size change restarts the capture,
// so the preview has to re-attach to the new stream
function pushLive() {
  clearTimeout(liveTimer);
  liveTimer = setTimeout(async () => {
    if ($("stopBtn").hidden) return;
    const [w, h] = $("size").value.split("x").map(Number);
    const res = await fetch("/api/realtime/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        backend: $("backend").value,
        style: $("style").value,
        alpha: +$("alpha").value,
        quality: +$("quality").value,
        width: w,
        height: h,
        half_process: $("halfProcess").checked,
      }),
    });
    if (!res.ok) return;
    const data = await res.json();
    if (data.restarted) {
      setOverlay("перезапуск камеры…");
      $("preview").src = `${STREAM_URL}?t=${Date.now()}`;
    }
  }, 250);
}

function setStatus(text, busy = false) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("busy", busy);
}

async function loadCameras() {
  const res = await fetch("/api/cameras");
  const { cameras } = await res.json();
  const sel = $("camera");
  sel.innerHTML = "";
  if (!cameras.length) {
    sel.innerHTML = "<option value=''>камеры не найдены</option>";
    $("startBtn").disabled = true;
    return;
  }
  for (const c of cameras) {
    const o = document.createElement("option");
    o.value = c;
    o.textContent = c;
    sel.append(o);
  }
}

let BACKENDS = [];

async function loadBackends() {
  const res = await fetch("/api/backends");
  const { backends } = await res.json();
  BACKENDS = backends;
  const sel = $("backend");
  sel.innerHTML = "";
  for (const b of backends) {
    const o = document.createElement("option");
    o.value = b.id;
    o.textContent = b.label;
    sel.append(o);
  }
  await loadStyles();
}

async function loadStyles() {
  const entry = BACKENDS.find((b) => b.id === $("backend").value);
  const sel = $("style");
  sel.innerHTML = "";
  if (!entry) return;
  for (const name of entry.models) {
    const o = document.createElement("option");
    o.value = name;
    o.textContent = name;
    sel.append(o);
  }
  if (entry.models.includes("brightkaleido")) sel.value = "brightkaleido";
}

function showPreview(on, message) {
  $("preview").style.display = on ? "block" : "none";
  $("placeholder").style.display = on ? "none" : "grid";
  $("placeholder").textContent = message || "Поток не запущен";
}

function setOverlay(text) {
  $("placeholder").textContent = text;
  $("placeholder").style.display = text ? "grid" : "none";
}

async function start() {
  const [w, h] = $("size").value.split("x").map(Number);

  const device = await (await fetch("/api/device")).json();
  if (device.resolved === "cpu") {
    const go = confirm("Выбрано устройство CPU: поток будет всего 1–2 кадра/с.\nЗапустить всё равно?");
    if (!go) return;
  }

  $("startBtn").disabled = true;
  setStatus("запуск…", true);

  const res = await fetch("/api/realtime/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      camera: $("camera").value,
      backend: $("backend").value,
      style: $("style").value,
      alpha: +$("alpha").value,
      width: w,
      height: h,
      quality: +$("quality").value,
      half_process: $("halfProcess").checked,
    }),
  });

  if (!res.ok) {
    setStatus("ошибка");
    $("hint").textContent = await res.text();
    $("startBtn").disabled = false;
    return;
  }

  showPreview(true);
  setOverlay("подключение…");
  $("preview").src = `${STREAM_URL}?t=${Date.now()}`;
  $("stopBtn").hidden = false;
  setStatus("в эфире", true);
  poll();
}

$("preview").addEventListener("load", () => setOverlay(""));

$("preview").addEventListener("error", () => {
  if ($("stopBtn").hidden) return; // a stopped stream is not an error
  setOverlay("поток не открылся");
  setStatus("нет сигнала");
});

async function stop() {
  await fetch("/api/realtime/stop", { method: "POST" });
  clearTimeout(pollTimer);
  $("preview").src = "";
  showPreview(false);
  $("stopBtn").hidden = true;
  $("startBtn").disabled = false;
  $("fps").textContent = "";
  setStatus("остановлено");
}

function poll() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    const res = await fetch("/api/realtime/status");
    const st = await res.json();

    if (st.error) {
      setStatus("ошибка");
      $("hint").textContent = st.error;
      return stop();
    }
    if (!st.running) {
      setStatus("поток прерван");
      return stop();
    }

    $("fps").textContent =
      `${st.fps} fps · ${st.width}×${st.height} · ${st.style} · `
      + (st.device === "cpu" ? "CPU" : "GPU");
    poll();
  }, 1000);
}

$("alpha").addEventListener("input", (e) => {
  $("alphaVal").textContent = (+e.target.value).toFixed(2);
  pushLive();
});
$("quality").addEventListener("input", (e) => {
  $("qualityVal").textContent = e.target.value;
  pushLive();
});
$("style").addEventListener("change", pushLive);
$("backend").addEventListener("change", async () => {
  await loadStyles();
  pushLive();
});
function applyAspect() {
  const [w, h] = $("size").value.split("x").map(Number);
  $("streamBox").style.aspectRatio = `${w} / ${h}`;
}

$("size").addEventListener("change", () => {
  applyAspect();
  pushLive();
});

$("startBtn").addEventListener("click", start);
$("stopBtn").addEventListener("click", stop);
$("copyBtn").addEventListener("click", async () => {
  await navigator.clipboard.writeText(STREAM_URL);
  $("copyBtn").textContent = "Скопировано";
  setTimeout(() => ($("copyBtn").textContent = "Копировать"), 1500);
});

$("streamUrl").value = STREAM_URL;
applyAspect();
showPreview(false);
loadCameras();
loadBackends();
setStatus("остановлено");

$("quitBtn").addEventListener("click", async () => {
  if (!confirm("Остановить сервер? Поток с камеры прервётся.")) return;
  await fetch("/api/shutdown", { method: "POST" });
  window.close();
  document.body.innerHTML =
    '<p style="padding:40px;font:16px system-ui;color:#8b94a3">Сервер остановлен. Окно можно закрыть.</p>';
});
