const runBtn = document.getElementById("runBtn");
const commandInput = document.getElementById("commandInput");
const dropZone = document.getElementById("dropZone");
const fileList = document.getElementById("fileList");
const resultMsg = document.getElementById("resultMsg");
const liveBadge = document.getElementById("liveBadge");
const pickFilesBtn = document.getElementById("pickFilesBtn");
const pickFolderBtn = document.getElementById("pickFolderBtn");
const filePicker = document.getElementById("filePicker");
const folderPicker = document.getElementById("folderPicker");

const files = [];
const MAX_FILES = 120;
const MAX_FILE_SIZE = 250 * 1024;
const EXCLUDED_DIRS = new Set([
  ".git",
  ".next",
  "node_modules",
  "dist",
  "build",
  ".turbo",
  "coverage",
  "__pycache__",
  ".venv",
  "venv",
]);
const EXCLUDED_EXTS = new Set([
  ".map",
  ".png",
  ".jpg",
  ".jpeg",
  ".gif",
  ".webp",
  ".svg",
  ".ico",
  ".pdf",
  ".zip",
  ".rar",
  ".7z",
  ".mp4",
  ".mp3",
  ".woff",
  ".woff2",
  ".ttf",
]);

let skippedCount = 0;

function renderFiles() {
  fileList.innerHTML = "";
  files.forEach((f, idx) => {
    const li = document.createElement("li");
    li.innerHTML = `${f.name} (${f.content.length} chars) <button type="button" data-remove="${idx}" aria-label="remove">x</button>`;
    fileList.appendChild(li);
  });
}

async function readFileAsText(file) {
  return await file.text();
}

function getExt(name) {
  const i = name.lastIndexOf(".");
  return i >= 0 ? name.slice(i).toLowerCase() : "";
}

function shouldSkipPath(relPath) {
  const path = (relPath || "").replace(/\\/g, "/");
  const parts = path.split("/").filter(Boolean).map((x) => x.toLowerCase());
  if (parts.some((p) => EXCLUDED_DIRS.has(p))) return true;
  return EXCLUDED_EXTS.has(getExt(path));
}

function addFileRecord(name, content) {
  if (typeof content !== "string") return;
  files.push({ name, content });
}

async function addFileObject(file, customName) {
  const relName = customName || file.name;
  if (files.length >= MAX_FILES) {
    skippedCount += 1;
    return;
  }
  if (shouldSkipPath(relName) || file.size > MAX_FILE_SIZE) {
    skippedCount += 1;
    return;
  }

  try {
    const content = await readFileAsText(file);
    addFileRecord(relName, content);
  } catch (_err) {
    skippedCount += 1;
  }
}

function readEntryFile(entry) {
  return new Promise((resolve, reject) => {
    entry.file(resolve, reject);
  });
}

function readEntries(reader) {
  return new Promise((resolve, reject) => {
    reader.readEntries(resolve, reject);
  });
}

async function walkEntry(entry, basePath = "") {
  if (!entry) return;
  if (files.length >= MAX_FILES) return;
  if (entry.isFile) {
    const file = await readEntryFile(entry);
    await addFileObject(file, `${basePath}${file.name}`);
    return;
  }
  if (entry.isDirectory) {
    if (EXCLUDED_DIRS.has(String(entry.name || "").toLowerCase())) {
      skippedCount += 1;
      return;
    }
    const reader = entry.createReader();
    let entries = await readEntries(reader);
    while (entries.length) {
      for (const child of entries) {
        await walkEntry(child, `${basePath}${entry.name}/`);
      }
      entries = await readEntries(reader);
    }
  }
}

dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});

dropZone.addEventListener("dragleave", () => {
  dropZone.classList.remove("dragover");
});

dropZone.addEventListener("drop", async (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  skippedCount = 0;

  const items = Array.from(e.dataTransfer.items || []);
  if (items.length) {
    for (const item of items) {
      const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
      if (entry) {
        await walkEntry(entry);
        continue;
      }
      const f = item.getAsFile ? item.getAsFile() : null;
      if (f) {
        await addFileObject(f);
      }
    }
  } else {
    const incoming = Array.from(e.dataTransfer.files || []);
    for (const f of incoming) {
      await addFileObject(f);
    }
  }
  renderFiles();
  if (skippedCount > 0) {
    resultMsg.className = "";
    resultMsg.textContent = `첨부 완료. 제외 ${skippedCount}개 (대용량/빌드/바이너리/제한초과).`;
  } else {
    resultMsg.className = "success";
    resultMsg.textContent = `첨부 완료: ${files.length}개`;
  }
});

window.addEventListener("dragover", (e) => {
  e.preventDefault();
});

window.addEventListener("drop", (e) => {
  e.preventDefault();
});

pickFilesBtn.addEventListener("click", () => filePicker.click());
pickFolderBtn.addEventListener("click", () => folderPicker.click());

filePicker.addEventListener("change", async () => {
  skippedCount = 0;
  const picked = Array.from(filePicker.files || []);
  for (const f of picked) {
    await addFileObject(f);
  }
  filePicker.value = "";
  renderFiles();
  if (skippedCount > 0) {
    resultMsg.className = "";
    resultMsg.textContent = `첨부 완료. 제외 ${skippedCount}개`;
  }
});

folderPicker.addEventListener("change", async () => {
  skippedCount = 0;
  const picked = Array.from(folderPicker.files || []);
  for (const f of picked) {
    const rel = f.webkitRelativePath || f.name;
    await addFileObject(f, rel);
  }
  folderPicker.value = "";
  renderFiles();
  if (skippedCount > 0) {
    resultMsg.className = "";
    resultMsg.textContent = `첨부 완료. 제외 ${skippedCount}개`;
  } else {
    resultMsg.className = "success";
    resultMsg.textContent = `첨부 완료: ${files.length}개`;
  }
});

fileList.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-remove]");
  if (!btn) return;
  const idx = Number(btn.dataset.remove);
  if (Number.isNaN(idx)) return;
  files.splice(idx, 1);
  renderFiles();
});

runBtn.addEventListener("click", async () => {
  const command = commandInput.value.trim();
  if (!command) {
    resultMsg.className = "error";
    resultMsg.textContent = "명령어를 입력해줘.";
    return;
  }

  runBtn.disabled = true;
  resultMsg.className = "";
  resultMsg.textContent = "명령 등록 중...";

  try {
    const resp = await fetch("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ command, files }),
    });
    const data = await resp.json();
    if (data.ok) {
      resultMsg.className = "success";
      resultMsg.textContent = `등록 완료: ${data.task_id}`;
      commandInput.value = "";
      files.length = 0;
      renderFiles();
    } else {
      resultMsg.className = "error";
      resultMsg.textContent = `실패: ${data.message}`;
    }
  } catch (_err) {
    resultMsg.className = "error";
    resultMsg.textContent = "요청 실패: 서버 연결을 확인해줘.";
  } finally {
    runBtn.disabled = false;
  }
});

function updateAgentCard(agent) {
  const card = document.getElementById(`agent-${agent.id}`);
  if (!card) return;
  const statusEl = card.querySelector(".status");
  const queueEl = card.querySelector(".queue");
  statusEl.textContent = agent.status;
  queueEl.textContent = `대기열 ${agent.queue}`;
  if (agent.status === "작업중") card.classList.add("working");
  else card.classList.remove("working");
}

async function pollStatus() {
  try {
    const resp = await fetch("/api/status");
    const data = await resp.json();
    (data.agents || []).forEach(updateAgentCard);
    liveBadge.classList.add("live");
    liveBadge.innerHTML = '<span class="dot"></span> 상태 연결됨';
  } catch (_err) {
    liveBadge.classList.remove("live");
    liveBadge.innerHTML = '<span class="dot"></span> 상태 연결 실패';
  }
}

setInterval(pollStatus, 2000);
pollStatus();
