export const MAX_FILES = 10;
export const IMAGE_EXTENSIONS = new Set([".png", ".jpg", ".jpeg", ".webp"]);
export const ALLOWED_EXTENSIONS = new Set([...IMAGE_EXTENSIONS, ".pdf"]);
export const FRONTEND_VERSION = "frontend-20260612d";

let queueIdCounter = 0;

function defaultCreateId() {
  queueIdCounter += 1;
  return `queued-${queueIdCounter}`;
}

function defaultPreviewUrl(file) {
  if (!isImageFile(file) && !isPdfFile(file)) return null;
  if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
    return URL.createObjectURL(file);
  }
  return null;
}

export function resetQueueIds(value = 0) {
  queueIdCounter = value;
}

export function fileExtension(name = "") {
  const index = name.lastIndexOf(".");
  return index >= 0 ? name.slice(index).toLowerCase() : "";
}

export function isImageFile(file) {
  return IMAGE_EXTENSIONS.has(fileExtension(file?.name || "")) || String(file?.type || "").startsWith("image/");
}

export function isPdfFile(file) {
  return fileExtension(file?.name || "") === ".pdf" || file?.type === "application/pdf";
}

export function isSupportedFile(file) {
  return ALLOWED_EXTENSIONS.has(fileExtension(file?.name || "")) || isImageFile(file) || isPdfFile(file);
}

export function buildQueueItem(file, options = {}) {
  const createId = options.createId || defaultCreateId;
  const createPreviewUrl = options.createPreviewUrl || defaultPreviewUrl;
  return {
    id: createId(file),
    file,
    previewUrl: createPreviewUrl(file),
  };
}

export function addFilesToQueue(existingQueue, files, options = {}) {
  const queue = [...existingQueue];
  const list = Array.from(files || []);
  const maxFiles = options.maxFiles || MAX_FILES;

  let addedCount = 0;
  let rejectedCount = 0;
  let overflowCount = 0;

  for (const file of list) {
    if (!isSupportedFile(file)) {
      rejectedCount += 1;
      continue;
    }
    if (queue.length >= maxFiles) {
      overflowCount += 1;
      continue;
    }
    queue.push(buildQueueItem(file, options));
    addedCount += 1;
  }

  return { queue, addedCount, rejectedCount, overflowCount };
}

export function buildUploadFeedback(result, source = "选择文件") {
  if (result.overflowCount > 0) {
    return {
      tone: "error",
      message: `最多只能上传 ${MAX_FILES} 个文件，已忽略 ${result.overflowCount} 个超出文件。`,
    };
  }
  if (result.rejectedCount > 0) {
    return {
      tone: "error",
      message: `已跳过 ${result.rejectedCount} 个不支持的文件，请上传 PNG、JPG、WEBP 或 PDF。`,
    };
  }
  if (result.addedCount > 0) {
    return {
      tone: "success",
      message: `${source}成功，已加入 ${result.addedCount} 个文件。`,
    };
  }
  return null;
}

export function moveQueueItem(queue, queueId, direction) {
  const next = [...queue];
  const index = next.findIndex((item) => item.id === queueId);
  if (index < 0) return next;
  const targetIndex = index + direction;
  if (targetIndex < 0 || targetIndex >= next.length) return next;
  const [item] = next.splice(index, 1);
  next.splice(targetIndex, 0, item);
  return next;
}

export function removeQueueItem(queue, queueId) {
  const next = [...queue];
  const index = next.findIndex((item) => item.id === queueId);
  if (index < 0) return { queue: next, removedItem: null };
  const [removedItem] = next.splice(index, 1);
  return { queue: next, removedItem };
}

export function reorderQueueItems(queue, sourceId, targetId) {
  if (!sourceId || !targetId || sourceId === targetId) return [...queue];
  const next = [...queue];
  const sourceIndex = next.findIndex((item) => item.id === sourceId);
  const targetIndex = next.findIndex((item) => item.id === targetId);
  if (sourceIndex < 0 || targetIndex < 0) return next;
  const [item] = next.splice(sourceIndex, 1);
  next.splice(targetIndex, 0, item);
  return next;
}

export function buildSubmissionEntries(queue) {
  return queue.map((item) => ({ name: "files", file: item.file, filename: item.file.name }));
}

export function clipboardItemsToFiles(items, options = {}) {
  const now = options.now || (() => Date.now());
  return Array.from(items || [])
    .filter((item) => item?.type?.startsWith("image/"))
    .map((item, index) => {
      const blob = item.getAsFile?.();
      if (!blob) return null;
      const ext = blob.type === "image/jpeg" ? ".jpg" : blob.type === "image/webp" ? ".webp" : ".png";
      return new File([blob], `pasted-${now()}-${index + 1}${ext}`, {
        type: blob.type || "image/png",
      });
    })
    .filter(Boolean);
}

export function getPdfRenderMode({ hasPdf, isMobile }) {
  if (!hasPdf) return "pending";
  return isMobile ? "buttons" : "iframe";
}

export function resolveSelectedJobId({ selectedJobId, jobs, allowAutoSelect = false }) {
  const list = Array.from(jobs || []);
  if (!list.length) return null;
  if (selectedJobId && list.some((job) => job.id === selectedJobId)) {
    return selectedJobId;
  }
  return allowAutoSelect ? list[0].id : null;
}

export function shouldEmbedPdfPreview({ hasPdf, isMobile, previewExpanded }) {
  if (!hasPdf || isMobile) return false;
  return Boolean(previewExpanded);
}

export function getMobileJobCardActionMode({ isMobile, isSelected, hasPdf }) {
  if (!isMobile || !isSelected || !hasPdf) return "hidden";
  return "inline";
}

export function getHistoryDetailMode({ isMobile }) {
  return isMobile ? "hidden" : "panel";
}

export function getJobDisplayTitle(job) {
  const title = String(job?.title || "").trim();
  if (title) return title;
  const id = String(job?.id || "").trim();
  const shortId = id.replace(/[^a-zA-Z0-9]/g, "").slice(0, 8).toUpperCase() || "UNKNOWN";
  return `数学解析 #${shortId}`;
}

export function getModeLabel(mode) {
  return mode === "high" ? "深度解析" : "快速解析";
}

export function getJobCardSummaryParts({ job, formatTime }) {
  const progress = job?.progress || {};
  const percent = Number.isFinite(progress.percent) ? progress.percent : 0;
  const progressNarrative = getProgressNarrative({
    status: job?.status,
    percent,
    currentStep: progress.current_step,
  });
  return {
    title: getJobDisplayTitle(job),
    createdAt: typeof formatTime === "function" ? formatTime(job?.created_at) : "",
    mode: getModeLabel(job?.accuracy_mode),
    progressText: `${percent}% · ${progressNarrative}`,
  };
}

export function getProgressNarrative({ status, percent = 0, currentStep = "" }) {
  if (status === "succeeded") return "解析完成";
  if (status === "failed") return "解析失败，请检查题目是否清晰后重新上传";
  if (status === "timed_out") return "解析超时，可以稍后重新发起解析";
  if (status === "queued") return "正在排队，马上开始识别题目";

  if (percent >= 90 || currentStep.includes("PDF")) return "正在生成 PDF";
  if (percent >= 60 || currentStep.includes("解题") || currentStep.includes("solving")) return "正在推导解题步骤";
  if (percent >= 35 || currentStep.includes("Codex") || currentStep.includes("模型") || currentStep.includes("分析")) return "正在分析考点";
  return "正在识别题目内容";
}

export function buildCreateJobSuccess(payload) {
  return {
    currentView: "history",
    selectedJobId: payload.job_id,
    lastDetailSignature: null,
    message: `题目已提交，${payload.queue_position ? `当前排队第 ${payload.queue_position} 位。` : "已开始解析。"}`,
  };
}

export function buildExampleUploadRequest() {
  return {
    url: `/static/samples/example-problem.pdf?v=${FRONTEND_VERSION}`,
    filename: "example-problem.pdf",
    type: "application/pdf",
    sourceLabel: "试用示例题目",
  };
}
