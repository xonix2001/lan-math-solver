import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_FILES,
  addFilesToQueue,
  buildCreateJobSuccess,
  buildExampleUploadRequest,
  buildSubmissionEntries,
  buildUploadFeedback,
  clipboardItemsToFiles,
  getJobDisplayTitle,
  getJobCardSummaryParts,
  getHistoryDetailMode,
  getPdfRenderMode,
  getProgressNarrative,
  getMobileJobCardActionMode,
  moveQueueItem,
  removeQueueItem,
  reorderQueueItems,
  resolveSelectedJobId,
  shouldEmbedPdfPreview,
  resetQueueIds,
} from '../app/static/jobs_core.mjs';

function makeFile(name, type = 'image/png', size = 1024) {
  return new File([new Uint8Array(size)], name, { type });
}

test('adds image and pdf files to the queue', () => {
  resetQueueIds();
  const result = addFilesToQueue([], [
    makeFile('01.png', 'image/png'),
    makeFile('02.pdf', 'application/pdf'),
  ], {
    createPreviewUrl(file) {
      return file.type.startsWith('image/') ? `preview:${file.name}` : null;
    },
  });

  assert.equal(result.queue.length, 2);
  assert.equal(result.addedCount, 2);
  assert.equal(result.queue[0].previewUrl, 'preview:01.png');
  assert.equal(result.queue[1].previewUrl, null);
});

test('rejects the eleventh file at the queue layer', () => {
  resetQueueIds();
  const files = Array.from({ length: MAX_FILES + 1 }, (_, index) => makeFile(`f-${index + 1}.png`));
  const result = addFilesToQueue([], files, {
    createPreviewUrl() {
      return null;
    },
  });

  assert.equal(result.queue.length, MAX_FILES);
  assert.equal(result.overflowCount, 1);
  assert.deepEqual(buildUploadFeedback(result, '选择文件'), {
    tone: 'error',
    message: '最多只能上传 10 个文件，已忽略 1 个超出文件。',
  });
});

test('removes and reorders queue items correctly', () => {
  const queue = [
    { id: 'a', file: makeFile('a.png') },
    { id: 'b', file: makeFile('b.png') },
    { id: 'c', file: makeFile('c.pdf', 'application/pdf') },
  ];

  const moved = moveQueueItem(queue, 'c', -2);
  assert.deepEqual(moved.map((item) => item.id), ['c', 'a', 'b']);

  const reordered = reorderQueueItems(moved, 'a', 'b');
  assert.deepEqual(reordered.map((item) => item.id), ['c', 'b', 'a']);

  const removed = removeQueueItem(reordered, 'b');
  assert.deepEqual(removed.queue.map((item) => item.id), ['c', 'a']);
  assert.equal(removed.removedItem.id, 'b');
});

test('submission entries preserve the current queue order', () => {
  const queue = [
    { id: 'first', file: makeFile('first.pdf', 'application/pdf') },
    { id: 'second', file: makeFile('second.png', 'image/png') },
  ];

  const entries = buildSubmissionEntries(queue);
  assert.deepEqual(entries.map((entry) => entry.filename), ['first.pdf', 'second.png']);
  assert.deepEqual(entries.map((entry) => entry.name), ['files', 'files']);
});

test('clipboard images become pasted upload files', () => {
  const items = [
    {
      type: 'image/png',
      getAsFile() {
        return new File([new Uint8Array([1, 2, 3])], 'clip', { type: 'image/png' });
      },
    },
  ];

  const files = clipboardItemsToFiles(items, { now: () => 12345 });
  assert.equal(files.length, 1);
  assert.equal(files[0].name, 'pasted-12345-1.png');
  assert.equal(files[0].type, 'image/png');
});

test('successful submission state switches to history view and keeps new job selection', () => {
  assert.deepEqual(buildCreateJobSuccess({ job_id: 'job-123', queue_position: 2 }), {
    currentView: 'history',
    selectedJobId: 'job-123',
    lastDetailSignature: null,
    message: '题目已提交，当前排队第 2 位。',
  });
});

test('desktop keeps inline preview capability while mobile stays button-only', () => {
  assert.equal(getPdfRenderMode({ hasPdf: false, isMobile: false }), 'pending');
  assert.equal(getPdfRenderMode({ hasPdf: true, isMobile: true }), 'buttons');
  assert.equal(getPdfRenderMode({ hasPdf: true, isMobile: false }), 'iframe');
});

test('pdf iframe only appears after explicit user action on desktop', () => {
  assert.equal(shouldEmbedPdfPreview({ hasPdf: false, isMobile: false, previewExpanded: true }), false);
  assert.equal(shouldEmbedPdfPreview({ hasPdf: true, isMobile: true, previewExpanded: true }), false);
  assert.equal(shouldEmbedPdfPreview({ hasPdf: true, isMobile: false, previewExpanded: false }), false);
  assert.equal(shouldEmbedPdfPreview({ hasPdf: true, isMobile: false, previewExpanded: true }), true);
});

test('mobile history cards own preview and download actions when selected', () => {
  assert.equal(getMobileJobCardActionMode({ isMobile: false, isSelected: true, hasPdf: true }), 'hidden');
  assert.equal(getMobileJobCardActionMode({ isMobile: true, isSelected: false, hasPdf: true }), 'hidden');
  assert.equal(getMobileJobCardActionMode({ isMobile: true, isSelected: true, hasPdf: false }), 'hidden');
  assert.equal(getMobileJobCardActionMode({ isMobile: true, isSelected: true, hasPdf: true }), 'inline');
});

test('mobile history view hides the separate detail panel', () => {
  assert.equal(getHistoryDetailMode({ isMobile: true }), 'hidden');
  assert.equal(getHistoryDetailMode({ isMobile: false }), 'panel');
});

test('history refresh does not auto-select the first job unless explicitly allowed', () => {
  const jobs = [{ id: 'job-1' }, { id: 'job-2' }];

  assert.equal(resolveSelectedJobId({ selectedJobId: null, jobs }), null);
  assert.equal(resolveSelectedJobId({ selectedJobId: 'job-2', jobs }), 'job-2');
  assert.equal(resolveSelectedJobId({ selectedJobId: 'missing', jobs }), null);
  assert.equal(resolveSelectedJobId({ selectedJobId: null, jobs, allowAutoSelect: true }), 'job-1');
});

test('job cards use a student-friendly fallback title instead of full ids', () => {
  assert.equal(
    getJobDisplayTitle({ title: '', id: '7d8f5e2c-b42a-4f8f-a9cf-998f8a9d4aa3' }),
    '数学解析 #7D8F5E2C',
  );
  assert.equal(
    getJobDisplayTitle({ title: '导数压轴题讲解', id: 'job-2' }),
    '导数压轴题讲解',
  );
});

test('history job card summary keeps title and formatted date visible', () => {
  assert.deepEqual(
    getJobCardSummaryParts({
      job: {
        title: '导数',
        id: 'job-1',
        created_at: '2026-06-12T14:01:00+08:00',
        accuracy_mode: 'standard',
        progress: { percent: 100, current_step: '完成' },
        status: 'succeeded',
      },
      formatTime(value) {
        assert.equal(value, '2026-06-12T14:01:00+08:00');
        return '06/12 14:01';
      },
    }),
    {
      title: '导数',
      createdAt: '06/12 14:01',
      mode: '快速解析',
      progressText: '100% · 解析完成',
    },
  );
});

test('history job card summary falls back when title is missing', () => {
  const summary = getJobCardSummaryParts({
    job: {
      title: '',
      id: '7d8f5e2c-b42a-4f8f-a9cf-998f8a9d4aa3',
      created_at: '',
      accuracy_mode: 'high',
      progress: { percent: 0, current_step: '' },
      status: 'queued',
    },
    formatTime() {
      return '';
    },
  });

  assert.equal(summary.title, '数学解析 #7D8F5E2C');
  assert.equal(summary.createdAt, '');
  assert.equal(summary.mode, '深度解析');
});

test('progress narrative maps backend progress into learning-oriented stages', () => {
  assert.equal(getProgressNarrative({ status: 'queued', percent: 0, currentStep: '排队中' }), '正在排队，马上开始识别题目');
  assert.equal(getProgressNarrative({ status: 'running', percent: 18, currentStep: '正在整理上传截图。' }), '正在识别题目内容');
  assert.equal(getProgressNarrative({ status: 'running', percent: 42, currentStep: 'Codex 正在运行命令。' }), '正在分析考点');
  assert.equal(getProgressNarrative({ status: 'running', percent: 72, currentStep: '模型正在解题。' }), '正在推导解题步骤');
  assert.equal(getProgressNarrative({ status: 'running', percent: 96, currentStep: 'PDF 已生成。' }), '正在生成 PDF');
  assert.equal(getProgressNarrative({ status: 'succeeded', percent: 100, currentStep: '完成' }), '解析完成');
});

test('example upload request points at the bundled sample pdf', () => {
  assert.deepEqual(buildExampleUploadRequest(), {
    url: '/static/samples/example-problem.pdf?v=frontend-20260612d',
    filename: 'example-problem.pdf',
    type: 'application/pdf',
    sourceLabel: '试用示例题目',
  });
});
