let selectedJobId = null;
let currentView = "new";
let lastDetailSignature = null;

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function statusLabel(status) {
  const labels = {
    queued: "排队中",
    running: "运行中",
    succeeded: "已完成",
    failed: "失败",
    timed_out: "超时",
  };
  return labels[status] || status;
}

function stageStateLabel(state, status) {
  if (state === "done") return "已完成";
  if (state === "active") {
    if (status === "failed") return "失败时停在这里";
    if (status === "timed_out") return "超时停在这里";
    return "正在进行";
  }
  return "待完成";
}

function formatEventTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function renderTimeline(timeline, jobStatus) {
  if (!timeline || !timeline.length) {
    return '<p class="subtle">暂无阶段信息。</p>';
  }
  return `
    <div class="stage-list">
      ${timeline
        .map((stage) => {
          const duration = stage.duration_label
            ? `<span class="stage-duration">${escapeHtml(stage.duration_label)}</span>`
            : "";
          const hint = `<span class="stage-hint">${stageStateLabel(stage.state, jobStatus)}</span>`;
          return `
            <div class="stage-row stage-${stage.state}">
              <div class="stage-marker" aria-hidden="true"></div>
              <div class="stage-copy">
                <div class="stage-titleline">
                  <strong>${escapeHtml(stage.label)}</strong>
                  ${duration}
                </div>
                ${hint}
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderActivity(events) {
  if (!events || !events.length) {
    return '<p class="subtle">暂无实时事件。</p>';
  }
  return `
    <div class="activity-list">
      ${events
        .map(
          (event) => `
            <div class="activity-row">
              <span class="activity-time">${escapeHtml(formatEventTime(event.created_at))}</span>
              <span class="activity-message">${escapeHtml(event.message)}</span>
            </div>
          `
        )
        .join("")}
    </div>
  `;
}

async function fetchPdfBlob(jobId) {
  const response = await fetch(`/jobs/${jobId}/preview`, { credentials: "same-origin" });
  if (!response.ok) {
    throw new Error("PDF 暂不可用");
  }
  return response.blob();
}

async function previewPdfInBrowser(jobId) {
  const blob = await fetchPdfBlob(jobId);
  const url = URL.createObjectURL(blob);
  window.open(url, "_blank", "noopener");
  window.setTimeout(() => URL.revokeObjectURL(url), 60 * 1000);
}

async function downloadPdfViaBrowser(jobId) {
  const blob = await fetchPdfBlob(jobId);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${jobId}.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60 * 1000);
}

function setView(view) {
  currentView = view;
  const newTaskView = document.getElementById("new-task-view");
  const taskHistoryView = document.getElementById("task-history-view");
  const navNew = document.getElementById("nav-new-task");
  const navHistory = document.getElementById("nav-task-history");

  if (view === "new") {
    newTaskView?.classList.add("view-active");
    taskHistoryView?.classList.remove("view-active");
    navNew?.classList.add("nav-item-active");
    navHistory?.classList.remove("nav-item-active");
  } else {
    newTaskView?.classList.remove("view-active");
    taskHistoryView?.classList.add("view-active");
    navNew?.classList.remove("nav-item-active");
    navHistory?.classList.add("nav-item-active");
  }
}

function renderJobList(jobs) {
  const container = document.getElementById("job-list");
  if (!container) return;

  if (!jobs.length) {
    container.innerHTML = '<p class="subtle">暂无任务。</p>';
    return;
  }

  container.innerHTML = jobs
    .map(
      (job) => `
    <article class="job-card ${selectedJobId === job.id ? "job-card-active" : ""}" data-job-id="${job.id}">
      <div class="job-topline">
        <strong>${job.id.slice(0, 8)}</strong>
        <span class="status status-${job.status}">${statusLabel(job.status)}</span>
      </div>
      <p class="mono">${escapeHtml(formatEventTime(job.created_at))}</p>
      <div class="progress-strip">
        <div class="progress-fill" style="width:${job.progress.percent}%"></div>
      </div>
      <p class="subtle">${job.progress.percent}% · ${escapeHtml(job.progress.current_step)}</p>
    </article>
  `
    )
    .join("");

  container.querySelectorAll(".job-card").forEach((element) => {
    element.addEventListener("click", async () => {
      selectedJobId = element.dataset.jobId;
      lastDetailSignature = null;
      setView("history");
      await refreshJobs();
      await loadJobDetail(selectedJobId);
    });
  });
}

async function loadJobDetail(jobId) {
  const detail = document.getElementById("job-detail");
  if (!detail || !jobId) return;

  const response = await fetch(`/jobs/${jobId}`, { credentials: "same-origin" });
  if (!response.ok) {
    detail.innerHTML = '<p class="subtle">任务详情加载失败。</p>';
    lastDetailSignature = null;
    return;
  }

  const payload = await response.json();
  const job = payload.job;
  const progress = payload.progress;
  const timing = payload.timing;
  const events = payload.events || [];
  const queuePosition = payload.queue_position;
  const detailSignature = JSON.stringify({
    id: job.id,
    status: job.status,
    has_pdf: job.has_pdf,
    queue_position: queuePosition || 0,
    progress_percent: progress.percent,
    progress_step: progress.current_step,
    timing_total: timing.total_seconds,
    timing_running: timing.running_seconds,
    timeline: (timing.timeline || []).map((stage) => `${stage.stage}:${stage.state}:${stage.duration_label || ""}`),
    events: events.map((event) => `${event.created_at}:${event.message}`),
  });

  if (lastDetailSignature === detailSignature) {
    return;
  }
  lastDetailSignature = detailSignature;

  const queueLine = queuePosition ? `<p class="subtle">排队位置：第 ${queuePosition} 位</p>` : "";
  const pdfBlock = job.has_pdf
    ? `
        <p class="card-links">
          <button class="link-button" type="button" onclick="previewPdfInBrowser('${job.id}')">浏览器预览</button>
          <button class="link-button" type="button" onclick="downloadPdfViaBrowser('${job.id}')">浏览器下载</button>
        </p>
        <iframe class="pdf-frame" src="/jobs/${job.id}/preview#toolbar=1"></iframe>
      `
    : '<p class="subtle">结果生成后会在这里显示预览与下载入口。</p>';

  detail.innerHTML = `
    <div class="detail-main">
      <h2>${statusLabel(job.status)}</h2>
      <div class="progress-strip progress-large">
        <div class="progress-fill" style="width:${progress.percent}%"></div>
      </div>
      <p class="subtle">${progress.percent}% · ${escapeHtml(progress.current_step)}</p>
      ${queueLine}
      <div class="timing-grid">
        <div class="timing-card">
          <span class="subtle">总耗时</span>
          <strong>${escapeHtml(timing.total_label)}</strong>
        </div>
        <div class="timing-card">
          <span class="subtle">排队耗时</span>
          <strong>${escapeHtml(timing.queued_label)}</strong>
        </div>
        <div class="timing-card">
          <span class="subtle">运行耗时</span>
          <strong>${escapeHtml(timing.running_label)}</strong>
        </div>
      </div>
      <div class="timing-panel">
        <h3>阶段进度</h3>
        ${renderTimeline(timing.timeline, job.status)}
      </div>
      <div class="timing-panel">
        <h3>实时事件</h3>
        ${renderActivity(events)}
      </div>
      ${pdfBlock}
    </div>
  `;
}

async function refreshJobs() {
  const response = await fetch("/api/jobs", { credentials: "same-origin" });
  if (!response.ok) return;

  const jobs = await response.json();
  renderJobList(jobs);

  if (!selectedJobId && jobs.length) {
    selectedJobId = jobs[0].id;
    lastDetailSignature = null;
  }
  if (selectedJobId && jobs.some((job) => job.id === selectedJobId) && currentView === "history") {
    await loadJobDetail(selectedJobId);
  }
}

async function submitUpload(event) {
  event.preventDefault();
  const status = document.getElementById("upload-status");
  const form = event.currentTarget;
  const formData = new FormData(form);
  status.textContent = "正在提交任务...";

  const response = await fetch("/jobs", {
    method: "POST",
    body: formData,
    credentials: "same-origin",
  });
  const payload = await response.json();

  if (!response.ok) {
    status.textContent = payload.detail || "提交失败";
    return;
  }

  selectedJobId = payload.job_id;
  lastDetailSignature = null;
  status.textContent = `任务已进入队列，位置：${payload.queue_position || "处理中"}`;
  form.reset();
  setView("history");
  await refreshJobs();
  await loadJobDetail(selectedJobId);
}

document.getElementById("upload-form")?.addEventListener("submit", submitUpload);
document.getElementById("refresh-button")?.addEventListener("click", refreshJobs);
document.getElementById("nav-new-task")?.addEventListener("click", () => setView("new"));
document.getElementById("nav-task-history")?.addEventListener("click", async () => {
  setView("history");
  await refreshJobs();
  if (selectedJobId) {
    await loadJobDetail(selectedJobId);
  }
});

setInterval(refreshJobs, 5000);
refreshJobs();
