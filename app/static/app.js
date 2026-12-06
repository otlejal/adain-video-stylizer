const $ = (id) => document.getElementById(id);

const state = {
  video: null,
  backend: "adain",
  style: null,
  jobId: null,
  timer: null,
  total: 0,
  trainJobId: null,
  trainTimer: null,
};

/* ── helpers ─────────────────────────────────────────── */

const round8 = (v) => Math.max(8, Math.round(v / 8) * 8);

function fmtBytes(n) {
  if (!n) return "—";
  const mb = n / 1024 / 1024;
  return mb > 1024 ? (mb / 1024).toFixed(2) + " ГБ" : mb.toFixed(1) + " МБ";
}

function fmtTime(sec) {
  if (sec == null || !isFinite(sec)) return "";
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return m > 0 ? `${m} мин ${String(s).padStart(2, "0")} с` : `${s} с`;
}

function setStatus(text, busy = false) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("busy", busy);
}

/* ── styles ──────────────────────────────────────────── */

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
  if (!backends.some((b) => b.id === state.backend)) {
    state.backend = backends.length ? backends[0].id : null;
  }
  sel.value = state.backend || "";
  await loadStyles();
  if (typeof loadTrainStyles === "function") loadTrainStyles();
}

async function loadStyles() {
  const entry = BACKENDS.find((b) => b.id === state.backend);
  const grid = $("styleGrid");
  grid.innerHTML = "";
  if (!entry) return;

  const canDelete = state.backend === "adain";
  document.querySelector(".styles-panel .btn.ghost").style.display = canDelete ? "" : "none";

  for (const name of entry.models) {
    const card = document.createElement("div");
    card.className = "style-card" + (name === state.style ? " selected" : "");
    card.dataset.name = name;

    const imageStyle = state.backend === "adain" || state.backend === "wct2";
    const img = document.createElement("img");
    img.src = imageStyle
      ? `/api/styles/${encodeURIComponent(name)}.png`
      : `/api/model_preview/${encodeURIComponent(state.backend)}/${encodeURIComponent(name)}`;
    img.alt = name;
    img.loading = "lazy";

    const label = document.createElement("div");
    label.className = "label";
    label.textContent = name;

    card.append(img, label);

    if (canDelete) {
      const del = document.createElement("button");
      del.className = "del";
      del.textContent = "×";
      del.title = "Удалить стиль";
      del.onclick = (e) => {
        e.stopPropagation();
        removeStyle(name);
      };
      card.append(del);
    }

    card.onclick = () => selectStyle(name);
    grid.append(card);
  }

  if (!entry.models.includes(state.style)) {
    state.style = entry.models[0] || null;
    document.querySelectorAll(".style-card").forEach((el) => {
      el.classList.toggle("selected", el.dataset.name === state.style);
    });
  }
  updateButtons();
}

function selectStyle(name) {
  state.style = name;
  document.querySelectorAll(".style-card").forEach((el) => {
    el.classList.toggle("selected", el.dataset.name === name);
  });
  updateButtons();
}

async function addStyle(file) {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/styles", { method: "POST", body: fd });
  if (!res.ok) {
    alert("Не удалось добавить стиль: " + (await res.text()));
    return;
  }
  const { name } = await res.json();
  await loadStyles();
  selectStyle(name);
}

async function removeStyle(name) {
  if (!confirm(`Удалить стиль «${name}»?`)) return;
  await fetch(`/api/styles/${encodeURIComponent(name)}`, { method: "DELETE" });
  if (state.style === name) state.style = null;
  await loadStyles();
}

/* ── video ───────────────────────────────────────────── */

async function uploadVideo(file) {
  const dz = $("dropzone");
  dz.querySelector("p").textContent = "Загрузка…";
  const fd = new FormData();
  fd.append("file", file);

  const res = await fetch("/api/upload", { method: "POST", body: fd });
  if (!res.ok) {
    alert("Не удалось прочитать видео: " + (await res.text()));
    dz.querySelector("p").textContent = "Перетащи видео или нажми";
    return;
  }

  state.video = await res.json();
  dz.querySelector("p").textContent = "Перетащи видео или нажми";

  const info = $("fileinfo");
  info.hidden = false;
  info.innerHTML = `
    <div><span class="name">${state.video.name ?? "видео"}</span></div>
    <div><span>Размер</span><span>${state.video.width}×${state.video.height}</span></div>
    <div><span>Длительность</span><span>${fmtTime(state.video.duration)}</span></div>
    <div><span>Кадров</span><span>${state.video.frames}</span></div>
    <div><span>Частота</span><span>${state.video.fps} fps</span></div>
    <div><span>Звук</span><span>${state.video.audio ? "есть" : "нет"}</span></div>
    <div><span>Вес</span><span>${fmtBytes(state.video.size)}</span></div>
  `;

  updateSizeHint();
  updateButtons();
  updateTrainButton();
}

/* ── output size ─────────────────────────────────────── */

function currentSize() {
  const preset = $("sizePreset").value;
  if (preset === "custom") {
    return { w: round8(+$("width").value || 1080), h: round8(+$("height").value || 1440) };
  }
  if (!state.video) return null;
  const k = parseFloat(preset);
  return {
    w: round8(state.video.width * k),
    h: round8(state.video.height * k),
  };
}

function updateSizeHint() {
  const size = currentSize();
  const hint = $("sizeHint");
  $("customSize").hidden = $("sizePreset").value !== "custom";

  if (!size) {
    hint.textContent = "Сначала выбери видео";
    return;
  }
  const px = (size.w * size.h / 1e6).toFixed(2);
  const same = state.video && size.w === state.video.width && size.h === state.video.height;
  hint.textContent = `${size.w}×${size.h} — ${px} МП${same ? " (как в исходнике)" : ""}`;

  if ($("sizePreset").value === "custom") {
    $("width").value = size.w;
    $("height").value = size.h;
  }
}

/* ── render ──────────────────────────────────────────── */

function updateButtons() {
  const ready = !!state.video && !!state.style && !state.jobId;
  $("renderPreview").disabled = !ready;
  $("renderFull").disabled = !ready;
}

async function startRender(preview) {
  const size = currentSize();
  if (!size) return;

  const body = {
    video_id: state.video.id,
    backend: state.backend,
    style: state.style,
    alpha: +$("alpha").value,
    width: size.w,
    height: size.h,
    batch: +$("batch").value,
    crf: +$("crf").value,
    encoder: $("encoder").value,
    max_frames: preview ? +$("previewFrames").value : 0,
  };

  const res = await fetch("/api/render", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (!res.ok) {
    alert("Не удалось запустить: " + (await res.text()));
    return;
  }

  const data = await res.json();
  state.jobId = data.job_id;
  state.total = data.total_frames || state.video.frames;

  $("progressWrap").hidden = false;
  $("logPanel").hidden = false;
  $("log").textContent = "";
  $("resultPanel").hidden = true;
  $("revealBtn").hidden = true;
  $("cancelBtn").hidden = false;
  $("bar").style.width = "0%";
  $("progressText").textContent = `0 / ${state.total} кадров`;
  $("etaText").textContent = "";
  setStatus("рендер…", true);
  updateButtons();

  poll();
}

function poll() {
  clearTimeout(state.timer);
  state.timer = setTimeout(async () => {
    const res = await fetch(`/api/jobs/${state.jobId}`);
    if (!res.ok) {
      finish({ status: "failed", error: "job lost" });
      return;
    }
    const job = await res.json();

    $("bar").style.width = `${job.progress || 0}%`;
    $("progressText").textContent =
      `${job.done_frames || 0} / ${job.total_frames || state.total} кадров · ${job.fps || 0} fps`;
    $("etaText").textContent = job.eta ? `осталось ${fmtTime(job.eta)}` : "";

    if (job.log && job.log.length) {
      const log = $("log");
      log.textContent = job.log.join("\n");
      log.scrollTop = log.scrollHeight;
    }

    if (job.status === "running") {
      poll();
    } else {
      finish(job);
    }
  }, 700);
}

function finish(job) {
  state.jobId = null;
  state.lastJob = job.id;
  $("cancelBtn").hidden = true;
  updateButtons();

  if (job.status === "done") {
    setStatus("готово");
    $("bar").style.width = "100%";
    $("etaText").textContent = "";
    $("progressText").textContent = `${job.done_frames} кадров · готово`;
    $("result").src = job.output_url + "?t=" + Date.now();
    $("resultMeta").textContent = `${job.width}×${job.height} · ${job.style}`;
    $("resultPanel").hidden = false;
    $("revealBtn").hidden = false;
    $("resultPanel").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } else if (job.status === "cancelled") {
    setStatus("остановлено");
    $("progressText").textContent = "остановлено";
  } else {
    setStatus("ошибка");
    $("progressText").textContent = "ошибка: " + (job.error || "см. лог");
  }
}

/* ── events ──────────────────────────────────────────── */

$("dropzone").addEventListener("click", () => $("videoInput").click());
$("videoInput").addEventListener("change", (e) => {
  if (e.target.files[0]) uploadVideo(e.target.files[0]);
});

const dz = $("dropzone");
["dragenter", "dragover"].forEach((ev) =>
  dz.addEventListener(ev, (e) => {
    e.preventDefault();
    dz.classList.add("over");
  })
);
["dragleave", "drop"].forEach((ev) =>
  dz.addEventListener(ev, (e) => {
    e.preventDefault();
    dz.classList.remove("over");
  })
);
dz.addEventListener("drop", (e) => {
  const file = e.dataTransfer.files[0];
  if (file) uploadVideo(file);
});

$("styleInput").addEventListener("change", (e) => {
  if (e.target.files[0]) addStyle(e.target.files[0]);
});

$("backend").addEventListener("change", async (e) => {
  state.backend = e.target.value;
  state.style = null;
  await loadStyles();
});

$("sizePreset").addEventListener("change", updateSizeHint);
$("width").addEventListener("input", updateSizeHint);
$("height").addEventListener("input", updateSizeHint);

$("alpha").addEventListener("input", (e) => {
  $("alphaVal").textContent = (+e.target.value).toFixed(2);
});
$("crf").addEventListener("input", (e) => {
  $("crfVal").textContent = e.target.value;
});

$("renderPreview").addEventListener("click", () => startRender(true));
$("renderFull").addEventListener("click", () => startRender(false));

$("cancelBtn").addEventListener("click", async () => {
  if (!state.jobId) return;
  await fetch(`/api/jobs/${state.jobId}/cancel`, { method: "POST" });
});

$("revealBtn").addEventListener("click", async () => {
  await fetch("/api/reveal", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ job_id: state.lastJob || "" }),
  });
});

/* ── init ────────────────────────────────────────────── */

$("quitBtn").addEventListener("click", async () => {
  if (!confirm("Остановить сервер? Рендер, если идёт, прервётся.")) return;
  await fetch("/api/shutdown", { method: "POST" });
  window.close();
  document.body.innerHTML =
    '<p style="padding:40px;font:16px system-ui;color:#8b94a3">Сервер остановлен. Окно можно закрыть.</p>';
});

/* ── device ──────────────────────────────────────────── */

async function loadDevice() {
  const info = await (await fetch("/api/device")).json();
  $("device").value = info.mode;
  renderDeviceHint(info);
}

function renderDeviceHint(info) {
  const hint = $("deviceHint");
  if (info.resolved === "cpu") {
    hint.textContent = "CPU: работает без видеокарты, но в 20–40 раз медленнее";
  } else {
    hint.textContent = `GPU: ${info.device_name || "CUDA"}`;
  }
}

$("device").addEventListener("change", async (e) => {
  const res = await fetch("/api/device", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode: e.target.value }),
  });
  if (!res.ok) {
    alert("Не удалось переключить устройство: " + (await res.text()));
    e.target.value = "auto";
    return;
  }
  renderDeviceHint(await res.json());
});

/* ── training ────────────────────────────────────────── */

function loadTrainStyles() {
  const entry = BACKENDS.find((b) => b.id === "adain");
  const sel = $("trainStyle");
  sel.innerHTML = "";
  if (!entry) return;
  for (const name of entry.models) {
    const o = document.createElement("option");
    o.value = name;
    o.textContent = name;
    sel.append(o);
  }
  autoTrainName();
}

function autoTrainName() {
  const input = $("trainName");
  const style = $("trainStyle").value;
  if (!input.value.trim() || input.dataset.auto === "1") {
    input.value = style ? `${style}_fast` : "";
    input.dataset.auto = "1";
  }
  updateTrainButton();
}

function updateTrainButton() {
  const steps = +$("trainSteps").value;
  const needsVideo = $("trainContent").value === "video";
  const missing = [];
  if (needsVideo && !state.video) missing.push("загрузите видео");
  if (!$("trainStyle").value) missing.push("нет картинки стиля");
  if (!(steps >= 100)) missing.push("шагов ≥ 100");
  if (!$("trainName").value.trim()) missing.push("укажите имя");

  $("trainMeta").textContent = missing.length ? `нужно: ${missing.join(", ")}` : "готово к запуску";
  $("trainBtn").disabled = missing.length > 0 || !!state.trainJobId;
}

async function startTrain() {
  const body = {
    style: $("trainStyle").value,
    name: $("trainName").value.trim(),
    content: $("trainContent").value,
    video_id: state.video ? state.video.id : null,
    steps: +$("trainSteps").value,
  };
  const res = await fetch("/api/train", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    alert("Не удалось начать обучение: " + (await res.text()));
    return;
  }
  const data = await res.json();
  state.trainJobId = data.job_id;
  $("trainProgress").hidden = false;
  $("trainBar").style.width = "0%";
  $("trainText").textContent = "запуск…";
  $("trainEta").textContent = "";
  $("trainMeta").textContent = `модель ${data.model}`;
  updateTrainButton();
  pollTrain();
}

function pollTrain() {
  clearTimeout(state.trainTimer);
  state.trainTimer = setTimeout(async () => {
    const res = await fetch(`/api/jobs/${state.trainJobId}`);
    if (!res.ok) {
      finishTrain({ status: "failed", error: "job lost" });
      return;
    }
    const job = await res.json();
    $("trainBar").style.width = `${job.progress || 0}%`;
    $("trainText").textContent =
      `шаг ${job.step || 0} / ${job.total_steps || "?"}`
      + (job.loss != null ? ` · loss ${job.loss.toFixed(1)}` : "");

    if (job.status === "running") {
      pollTrain();
    } else {
      finishTrain(job);
    }
  }, 800);
}

async function finishTrain(job) {
  state.trainJobId = null;
  updateTrainButton();
  const model = job.model || $("trainName").value.trim();

  if (job.status === "done") {
    $("trainBar").style.width = "100%";
    $("trainText").textContent = "готово, модель добавлена";
    $("trainEta").textContent = "";
    await loadBackends();
    const fast = BACKENDS.find((b) => b.id === "faststyle");
    if (fast && fast.models.includes(model)) {
      $("backend").value = "faststyle";
      state.backend = "faststyle";
      await loadStyles();
      selectStyle(model);
    }
  } else {
    $("trainText").textContent = job.status === "cancelled" ? "остановлено" : `ошибка: ${job.error || "см. лог"}`;
  }
}

$("trainBtn").addEventListener("click", startTrain);
$("trainName").addEventListener("input", (e) => {
  e.target.dataset.auto = "0";
  updateTrainButton();
});
$("trainSteps").addEventListener("input", updateTrainButton);
$("trainContent").addEventListener("change", updateTrainButton);
$("trainStyle").addEventListener("change", autoTrainName);

loadBackends();
loadDevice();
setStatus("готов");
