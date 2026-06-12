import {
  MAX_FILES,
  addFilesToQueue,
  buildUploadFeedback,
  buildSubmissionEntries,
  clipboardItemsToFiles,
  fileExtension,
  getHistoryDetailMode,
  getMobileJobCardActionMode,
  IMAGE_EXTENSIONS,
  getJobCardSummaryParts,
  getProgressNarrative,
  isPdfFile,
  moveQueueItem as moveQueueItems,
  removeQueueItem as removeQueueItems,
  reorderQueueItems,
  resolveSelectedJobId,
  shouldEmbedPdfPreview,
} from "/static/jobs_core.mjs?v=frontend-20260612d";

const state = {
  queuedFiles: [],
  dragQueueId: null,
  jobs: [],
  selectedJobId: null,
  currentView: "new",
  lastDetailSignature: null,
  pollTimer: null,
  detailPreviewExpanded: false,
};

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function modeLabel(mode) {
  return mode === "high" ? "深度解析" : "快速解析";
}

function isMobileViewport() {
  return window.matchMedia("(max-width: 720px)").matches;
}

function setUploadStatus(message, tone = "info") {
  const element = document.getElementById("upload-status");
  if (!element) return;
  element.textContent = message || "";
  element.dataset.state = message ? tone : "";
}

function updateBalance(balance) {
  if (typeof balance !== "number" || Number.isNaN(balance)) return;
  const pill = document.getElementById("balance-pill");
  if (pill) {
    pill.textContent = `${Math.round(balance)} ⚡`;
  }
}

function revokePreview(item) {
  if (item?.previewUrl && item.previewUrl.startsWith("blob:")) {
    URL.revokeObjectURL(item.previewUrl);
  }
}

function resetQueue() {
  state.queuedFiles.forEach(revokePreview);
  state.queuedFiles = [];
  renderUploadQueue();
}

function syncHistoryDetailVisibility() {
  const detailCard = document.getElementById("job-detail-card");
  if (!detailCard) return;
  const hidden = getHistoryDetailMode({ isMobile: isMobileViewport() }) === "hidden";
  detailCard.hidden = hidden;
  detailCard.setAttribute("aria-hidden", String(hidden));
}

function setView(view) {
  state.currentView = view;
  document.querySelectorAll("[data-view-target]").forEach((button) => {
    const active = button.dataset.viewTarget === view;
    button.classList.toggle("tab-button-active", active);
  });
  const newTaskView = document.getElementById("new-task-view");
  const historyView = document.getElementById("history-view");
  const showNew = view === "new";
  newTaskView?.classList.toggle("view-active", showNew);
  historyView?.classList.toggle("view-active", !showNew);
  if (newTaskView) {
    newTaskView.hidden = !showNew;
    newTaskView.setAttribute("aria-hidden", String(!showNew));
  }
  if (historyView) {
    historyView.hidden = showNew;
    historyView.setAttribute("aria-hidden", String(showNew));
  }
  if (view === "history" && !state.selectedJobId) {
    const detail = document.getElementById("job-detail");
    if (detail) detail.innerHTML = "";
  }
  if (view !== "history") {
    state.detailPreviewExpanded = false;
  }
  syncHistoryDetailVisibility();
}

function previewActionLabel(item) {
  return isPdfFile(item.file) ? "打开" : "预览";
}

function renderUploadQueue() {
  const container = document.getElementById("upload-queue");
  const count = document.getElementById("queue-count");
  const submitButton = document.getElementById("submit-button");
  if (!container || !count || !submitButton) return;

  count.textContent = `${state.queuedFiles.length} / ${MAX_FILES}`;
  submitButton.disabled = state.queuedFiles.length === 0;

  if (!state.queuedFiles.length) {
    container.innerHTML = '<div class="empty-state queue-empty-state queue-empty-state-minimal"></div>';
    return;
  }

  container.innerHTML = state.queuedFiles
    .map((item, index) => {
      const preview = item.previewUrl && !isPdfFile(item.file)
        ? `<img class="upload-thumb" src="${item.previewUrl}" alt="${escapeHtml(item.file.name)}">`
        : `<div class="upload-thumb upload-thumb-pdf" aria-hidden="true"><span>PDF</span></div>`;
      const kindLabel = isPdfFile(item.file) ? "PDF" : "图片";
      const previewButton = item.previewUrl
        ? `<button class="icon-button" type="button" data-preview-file="${item.id}">${previewActionLabel(item)}</button>`
        : "";
      return `
        <article class="upload-item" data-queue-id="${item.id}" draggable="true">
          <div class="upload-item-main">
            ${preview}
            <div class="upload-copy">
              <div class="upload-title-row">
                <strong>${escapeHtml(item.file.name || `${kindLabel}-${index + 1}`)}</strong>
                <span class="file-chip">${kindLabel}</span>
              </div>
              <p class="subtle">第 ${index + 1} 项 · ${(item.file.size / 1024 / 1024).toFixed(2)} MB</p>
            </div>
          </div>
          <div class="upload-actions">
            ${previewButton}
            <button class="icon-button" type="button" data-move-up="${item.id}" ${index === 0 ? "disabled" : ""}>上移</button>
            <button class="icon-button" type="button" data-move-down="${item.id}" ${index === state.queuedFiles.length - 1 ? "disabled" : ""}>下移</button>
            <button class="icon-button icon-button-danger" type="button" data-remove-file="${item.id}">删除</button>
          </div>
        </article>
      `;
    })
    .join("");
}

function addFiles(files, source = "选择文件") {
  const result = addFilesToQueue(state.queuedFiles, files);
  state.queuedFiles = result.queue;
  renderUploadQueue();
  const feedback = buildUploadFeedback(result, source);
  if (feedback) {
    setUploadStatus(feedback.message, feedback.tone);
  }
}

function moveQueueItem(queueId, direction) {
  state.queuedFiles = moveQueueItems(state.queuedFiles, queueId, direction);
  renderUploadQueue();
}

function removeQueueItem(queueId) {
  const result = removeQueueItems(state.queuedFiles, queueId);
  state.queuedFiles = result.queue;
  revokePreview(result.removedItem);
  renderUploadQueue();
  if (!state.queuedFiles.length) {
    setUploadStatus("", "info");
  }
}

function previewQueueItem(queueId) {
  const item = state.queuedFiles.find((entry) => entry.id === queueId);
  if (!item?.previewUrl) return;
  window.open(item.previewUrl, "_blank", "noopener");
}

function reorderQueueItem(sourceId, targetId) {
  state.queuedFiles = reorderQueueItems(state.queuedFiles, sourceId, targetId);
  renderUploadQueue();
}

function renderMobileJobCardActions(job) {
  const mode = getMobileJobCardActionMode({
    isMobile: isMobileViewport(),
    isSelected: state.selectedJobId === job.id,
    hasPdf: job.has_pdf,
  });
  if (mode !== "inline") {
    return "";
  }
  return `
    <div class="job-card-actions-mobile">
      <button class="icon-button" type="button" data-job-preview="${job.id}">打开预览</button>
      <button class="icon-button" type="button" data-job-download="${job.id}">下载 PDF</button>
    </div>
  `;
}

function downloadPdf(jobId) {
  const link = document.createElement("a");
  link.href = `/jobs/${jobId}/download`;
  link.download = `${jobId}.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function renderJobList(jobs) {
  const container = document.getElementById("job-list");
  if (!container) return;

  if (!jobs.length) {
    container.innerHTML = '<div class="empty-state compact-empty"></div>';
    return;
  }

  container.innerHTML = jobs
    .map((job) => {
      const summary = getJobCardSummaryParts({
        job,
        formatTime,
      });
      const isWarn = ["failed", "timed_out"].includes(job.status);
      return `
        <article class="job-card job-card-minimal ${state.selectedJobId === job.id ? "job-card-active" : ""} ${isWarn ? "job-card-warn" : ""}" data-job-id="${job.id}" title="${escapeHtml(`${summary.title} · ${formatTime(job.created_at)}`)}">
          <div class="job-card-copy job-card-copy-minimal">
            <div class="job-meta-row job-meta-row-minimal">
              <strong>${escapeHtml(summary.title)}</strong>
            </div>
            <div class="subtle job-card-meta-line">
              <span>${escapeHtml(summary.createdAt)}</span>
              <span>${escapeHtml(summary.mode)}</span>
            </div>
            <div class="progress-strip">
              <div class="progress-fill" style="width:${job.progress.percent}%"></div>
            </div>
            <p class="subtle job-card-progress-text">${escapeHtml(summary.progressText)}</p>
            ${renderMobileJobCardActions(job)}
          </div>
        </article>
      `;
    })
    .join("");

  container.querySelectorAll(".job-card").forEach((card) => {
    card.addEventListener("click", async () => {
      state.selectedJobId = card.dataset.jobId;
      state.detailPreviewExpanded = false;
      state.lastDetailSignature = null;
      renderJobList(state.jobs);
      await loadJobDetail(state.selectedJobId);
    });
  });

  container.querySelectorAll("[data-job-preview]").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      window.open(`/jobs/${button.dataset.jobPreview}/preview`, "_blank", "noopener");
    });
  });

  container.querySelectorAll("[data-job-download]").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      downloadPdf(button.dataset.jobDownload);
    });
  });
}

function renderUploadedFiles(files) {
  if (!files?.length) {
    return "";
  }
  return `
    <div class="upload-ribbon">
      ${files
        .map((file) => {
          const extension = fileExtension(file.original_name || file.stored_name);
          if (IMAGE_EXTENSIONS.has(extension)) {
            return `
              <a class="upload-ribbon-item" href="${file.preview_url}" target="_blank" rel="noopener">
                <img class="upload-ribbon-thumb" src="${file.preview_url}" alt="${escapeHtml(file.original_name)}">
                <span>${escapeHtml(file.original_name)}</span>
              </a>
            `;
          }
          return `
            <a class="upload-ribbon-item" href="${file.preview_url}" target="_blank" rel="noopener">
              <span>${escapeHtml(file.original_name)}</span>
            </a>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderPdfBlock(job) {
  if (isMobileViewport()) {
    return "";
  }
  const showInlinePreview = shouldEmbedPdfPreview({
    hasPdf: job.has_pdf,
    isMobile: isMobileViewport(),
    previewExpanded: state.detailPreviewExpanded,
  });
  const actionButtons = `
    <div class="detail-actions">
      <button class="btn btn-primary" type="button" data-preview-action>${showInlinePreview ? "新窗口打开" : "打开预览"}</button>
      <button class="btn btn-ghost" type="button" data-download-action>下载 PDF</button>
    </div>
  `;

  const mode = job.has_pdf ? (isMobileViewport() ? "buttons" : "iframe") : "pending";
  if (mode === "pending") {
    return "";
  }
  if (mode === "buttons") {
    return actionButtons;
  }
  if (!showInlinePreview) {
    return `${actionButtons}<div class="pdf-inline-placeholder subtle">点击“打开预览”后，会在这里展开 PDF。</div>`;
  }
  return `${actionButtons}<iframe class="pdf-frame" src="/jobs/${job.id}/preview#toolbar=1"></iframe>`;
}

function bindDetailActions(jobId) {
  document.querySelector("[data-preview-action]")?.addEventListener("click", () => {
    if (isMobileViewport()) {
      window.open(`/jobs/${jobId}/preview`, "_blank", "noopener");
      return;
    }
    if (!state.detailPreviewExpanded) {
      state.detailPreviewExpanded = true;
      state.lastDetailSignature = null;
      loadJobDetail(jobId);
      return;
    }
    window.open(`/jobs/${jobId}/preview`, "_blank", "noopener");
  });
  document.querySelector("[data-download-action]")?.addEventListener("click", () => {
    downloadPdf(jobId);
  });
  document.querySelector("[data-retry-action]")?.addEventListener("click", async () => {
    try {
      const response = await fetch(`/jobs/${jobId}/retry`, {
        method: "POST",
        credentials: "same-origin",
      });
      const payload = await response.json();
      if (!response.ok) {
        throw new Error(payload.detail || "重新解析失败");
      }
      state.selectedJobId = payload.job_id;
      state.detailPreviewExpanded = false;
      state.lastDetailSignature = null;
      setView("history");
      await refreshJobs();
      await loadJobDetail(payload.job_id);
    } catch (error) {
      window.alert(error.message || "重新解析失败");
    }
  });
}

async function loadJobDetail(jobId) {
  if (getHistoryDetailMode({ isMobile: isMobileViewport() }) === "hidden") {
    const detail = document.getElementById("job-detail");
    if (detail) detail.innerHTML = "";
    state.lastDetailSignature = null;
    return;
  }
  const detail = document.getElementById("job-detail");
  if (!detail || !jobId) return;

  const response = await fetch(`/jobs/${jobId}`, { credentials: "same-origin" });
  if (!response.ok) {
    detail.innerHTML = "";
    state.lastDetailSignature = null;
    return;
  }

  const payload = await response.json();
  const { job, progress, files } = payload;
  const detailSignature = JSON.stringify({
    id: job.id,
    status: job.status,
    has_pdf: job.has_pdf,
    progress_percent: progress.percent,
    progress_step: progress.current_step,
    files: (files || []).map((file) => `${file.stored_name}:${file.original_name}`),
    mobile: isMobileViewport(),
    previewExpanded: state.detailPreviewExpanded,
  });

  if (state.lastDetailSignature === detailSignature) {
    return;
  }
  state.lastDetailSignature = detailSignature;

  const retryBlock = ["failed", "timed_out"].includes(job.status)
    ? '<button class="btn btn-ghost" type="button" data-retry-action>重新解析</button>'
    : "";
  const progressNarrative = getProgressNarrative({
    status: job.status,
    percent: progress.percent,
    currentStep: progress.current_step,
  });

  detail.innerHTML = `
    <div class="detail-stack detail-stack-minimal">
      <div class="detail-meta-row">
        <span class="subtle">${escapeHtml(formatTime(job.created_at))}</span>
        <span class="file-chip">${escapeHtml(modeLabel(job.accuracy_mode))}</span>
      </div>
      <div class="progress-strip progress-large">
        <div class="progress-fill" style="width:${progress.percent}%"></div>
      </div>
      <p class="subtle">${progress.percent}% · ${escapeHtml(progressNarrative)}</p>
      ${renderUploadedFiles(files)}
      ${renderPdfBlock(job)}
      ${retryBlock}
    </div>
  `;

  bindDetailActions(job.id);
}

async function refreshJobs() {
  const response = await fetch("/api/jobs", { credentials: "same-origin" });
  if (!response.ok) return;

  const jobs = await response.json();
  state.jobs = jobs;
  state.selectedJobId = resolveSelectedJobId({
    selectedJobId: state.selectedJobId,
    jobs,
  });
  renderJobList(jobs);
  if (state.currentView === "history" && getHistoryDetailMode({ isMobile: isMobileViewport() }) === "panel" && state.selectedJobId) {
    await loadJobDetail(state.selectedJobId);
  } else if (state.currentView === "history") {
    const detail = document.getElementById("job-detail");
    if (detail) detail.innerHTML = "";
  }
}

function schedulePolling() {
  if (state.pollTimer) {
    window.clearTimeout(state.pollTimer);
  }
  const hasActiveJobs = state.jobs.some((job) => job.status === "queued" || job.status === "running");
  const delay = hasActiveJobs ? 3000 : 10000;
  state.pollTimer = window.setTimeout(async () => {
    await refreshJobs();
    schedulePolling();
  }, delay);
}

async function submitUpload(event) {
  event.preventDefault();
  if (!state.queuedFiles.length) {
    setUploadStatus("请先上传题目。", "error");
    return;
  }

  const formData = new FormData();
  const selectedMode = document.querySelector('input[name="accuracy_mode"]:checked')?.value || "standard";
  formData.append("accuracy_mode", selectedMode);
  buildSubmissionEntries(state.queuedFiles).forEach((entry) => {
    formData.append(entry.name, entry.file, entry.filename);
  });

  setUploadStatus("正在开始解题...", "info");

  const response = await fetch("/jobs", {
    method: "POST",
    body: formData,
    credentials: "same-origin",
  });
  const payload = await response.json();

  if (!response.ok) {
    setUploadStatus(payload.detail || "提交失败", "error");
    return;
  }

  updateBalance(Number(payload.balance_credits));
  resetQueue();
  document.getElementById("upload-form")?.reset();
  state.selectedJobId = payload.job_id;
  state.detailPreviewExpanded = false;
  state.lastDetailSignature = null;
  setUploadStatus(payload.queue_position ? `题目已提交，当前排队第 ${payload.queue_position} 位。` : "题目已提交，已开始解析。", "success");
  setView("history");
  await refreshJobs();
  await loadJobDetail(payload.job_id);
  schedulePolling();
}

function handlePaste(event) {
  const activeTag = document.activeElement?.tagName;
  if (activeTag === "INPUT" || activeTag === "TEXTAREA") return;
  const files = clipboardItemsToFiles(event.clipboardData?.items || []);
  if (!files.length) return;
  event.preventDefault();
  addFiles(files, "粘贴截图");
}

function bindUploadInteractions() {
  const fileInput = document.getElementById("file-input");
  const dropZone = document.getElementById("drop-zone");
  const queue = document.getElementById("upload-queue");

  document.getElementById("pick-files-button")?.addEventListener("click", () => fileInput?.click());

  fileInput?.addEventListener("change", (event) => {
    addFiles(event.currentTarget.files, "选择文件");
    event.currentTarget.value = "";
  });

  ["dragenter", "dragover"].forEach((eventName) => {
    dropZone?.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropZone.classList.add("drop-zone-active");
    });
  });
  ["dragleave", "dragend"].forEach((eventName) => {
    dropZone?.addEventListener(eventName, () => {
      dropZone.classList.remove("drop-zone-active");
    });
  });
  dropZone?.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("drop-zone-active");
    addFiles(event.dataTransfer?.files, "拖拽上传");
  });
  dropZone?.addEventListener("click", (event) => {
    const target = event.target;
    if (target instanceof HTMLElement && target.closest("button")) return;
    fileInput?.click();
  });

  queue?.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.dataset.removeFile) {
      removeQueueItem(target.dataset.removeFile);
    } else if (target.dataset.moveUp) {
      moveQueueItem(target.dataset.moveUp, -1);
    } else if (target.dataset.moveDown) {
      moveQueueItem(target.dataset.moveDown, 1);
    } else if (target.dataset.previewFile) {
      previewQueueItem(target.dataset.previewFile);
    }
  });

  queue?.addEventListener("dragstart", (event) => {
    const item = event.target instanceof HTMLElement ? event.target.closest(".upload-item") : null;
    if (!item) return;
    state.dragQueueId = item.dataset.queueId || null;
    item.classList.add("upload-item-dragging");
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", state.dragQueueId || "");
    }
  });

  queue?.addEventListener("dragover", (event) => {
    const item = event.target instanceof HTMLElement ? event.target.closest(".upload-item") : null;
    if (!item) return;
    event.preventDefault();
    item.classList.add("upload-item-drop-target");
  });

  queue?.addEventListener("dragleave", (event) => {
    const item = event.target instanceof HTMLElement ? event.target.closest(".upload-item") : null;
    item?.classList.remove("upload-item-drop-target");
  });

  queue?.addEventListener("drop", (event) => {
    const item = event.target instanceof HTMLElement ? event.target.closest(".upload-item") : null;
    if (!item) return;
    event.preventDefault();
    item.classList.remove("upload-item-drop-target");
    reorderQueueItem(state.dragQueueId, item.dataset.queueId || "");
  });

  queue?.addEventListener("dragend", () => {
    state.dragQueueId = null;
    queue.querySelectorAll(".upload-item").forEach((item) => {
      item.classList.remove("upload-item-dragging", "upload-item-drop-target");
    });
  });

  document.addEventListener("paste", handlePaste);
}

function bindViewNavigation() {
  document.querySelectorAll("[data-view-target]").forEach((button) => {
    button.addEventListener("click", async () => {
      const view = button.dataset.viewTarget;
      setView(view);
      if (view === "history") {
        await refreshJobs();
      }
    });
  });
  document.getElementById("refresh-button")?.addEventListener("click", async () => {
    await refreshJobs();
    schedulePolling();
  });
}

window.addEventListener("resize", () => {
  syncHistoryDetailVisibility();
  if (state.currentView === "history" && state.selectedJobId) {
    state.lastDetailSignature = null;
    loadJobDetail(state.selectedJobId);
  }
});

document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState === "visible") {
    await refreshJobs();
    schedulePolling();
  }
});

document.getElementById("upload-form")?.addEventListener("submit", submitUpload);

bindUploadInteractions();
bindViewNavigation();
syncHistoryDetailVisibility();
renderUploadQueue();
refreshJobs().finally(schedulePolling);
