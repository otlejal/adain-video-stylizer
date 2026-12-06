const $ = (id) => document.getElementById(id);
const STREAM_URL = `${location.origin}/api/stream.mjpg`;

let pollTimer = null;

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

async function loadStyles() {
  const res = await fetch("/api/styles");
  const { styles } = await res.json();
  const sel = $("style");
  sel.innerHTML = "";
  for (const s of styles) {
    const o = document.createElement("option");
    o.value = s.name;
    o.textContent = s.name;
    sel.append(o);
  }
  const preferred = styles.find((s) => s.name === "brightkaleido");
  if (preferred) sel.value = "brightkaleido";
}

function showPreview(on) {
  $("preview").style.display = on ? "block" : "none";
  $("placeholder").style.display = on ? "none" : "grid";
}

async function start() {
  const [w, h] = $("size").value.split("x").map(Number);
  $("startBtn").disabled = true;
  setStatus("запуск…", true);

  const res = await fetch("/api/realtime/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      camera: $("camera").value,
      style: $("style").value,
      alpha: +$("alpha").value,
      width: w,
      height: h,
      quality: +$("quality").value,
    }),
  });

  if (!res.ok) {
    setStatus("ошибка");
    $("hint").textContent = await res.text();
    $("startBtn").disabled = false;
    return;
  }

  $("preview").src = `${STREAM_URL}?t=${Date.now()}`;
  showPreview(true);
  $("stopBtn").hidden = false;
  setStatus("в эфире", true);
  poll();
}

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

    $("fps").textContent = `${st.fps} fps · ${st.width}×${st.height} · ${st.style}`;
    poll();
  }, 1000);
}

$("alpha").addEventListener("input", (e) => {
  $("alphaVal").textContent = (+e.target.value).toFixed(2);
});
$("quality").addEventListener("input", (e) => {
  $("qualityVal").textContent = e.target.value;
});

$("startBtn").addEventListener("click", start);
$("stopBtn").addEventListener("click", stop);
$("copyBtn").addEventListener("click", async () => {
  await navigator.clipboard.writeText(STREAM_URL);
  $("copyBtn").textContent = "Скопировано";
  setTimeout(() => ($("copyBtn").textContent = "Копировать"), 1500);
});

$("streamUrl").value = STREAM_URL;
showPreview(false);
loadCameras();
loadStyles();
setStatus("остановлено");

$("quitBtn").addEventListener("click", async () => {
  if (!confirm("Остановить сервер? Поток с камеры прервётся.")) return;
  await fetch("/api/shutdown", { method: "POST" });
  window.close();
  document.body.innerHTML =
    '<p style="padding:40px;font:16px system-ui;color:#8b94a3">Сервер остановлен. Окно можно закрыть.</p>';
});
