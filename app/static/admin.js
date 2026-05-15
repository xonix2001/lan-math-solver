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
  return date.toLocaleString("zh-CN", { hour12: false });
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || "请求失败");
  }
  return payload;
}

function renderStatus(monitor) {
  const summary = monitor.task_summary;
  document.getElementById("admin-status").innerHTML = `
    <div class="metric-card"><span>Worker</span><strong>${summary.running_task_count}/${summary.worker_slots}</strong></div>
    <div class="metric-card"><span>排队</span><strong>${summary.queued_jobs.length}</strong></div>
    <div class="metric-card"><span>运行</span><strong>${summary.running_jobs.length}</strong></div>
    <div class="metric-card"><span>Codex</span><strong>${summary.codex_enabled ? "启用" : "测试"}</strong></div>
  `;
  document.getElementById("codex-model").value = monitor.model_settings.codex_model;
  document.getElementById("codex-reasoning").value = monitor.model_settings.codex_reasoning_effort;
}

function renderUsers(users) {
  const rows = users
    .map(
      (user) => `
        <div class="table-row">
          <div>
            <strong>${escapeHtml(user.username)}</strong>
            <p class="subtle">${user.is_admin ? "管理员" : "用户"} · ${user.is_active ? "启用" : "禁用"} · 余额 ${Number(user.balance_credits || 0).toFixed(2)} 积分</p>
          </div>
          <div class="row-actions">
            <button class="link-button" type="button" data-recharge="${user.id}">充值</button>
            <button class="link-button" type="button" data-password="${user.id}">改密</button>
            ${
              user.is_active
                ? `<button class="link-button" type="button" data-disable="${user.id}">禁用</button>`
                : `<button class="link-button" type="button" data-enable="${user.id}">启用</button>`
            }
          </div>
        </div>
      `
    )
    .join("");
  document.getElementById("user-list").innerHTML = rows || '<p class="subtle">暂无账号。</p>';
}

function renderSessions(sessions) {
  document.getElementById("session-list").innerHTML =
    sessions
      .map(
        (session) => `
          <div class="table-row">
            <strong>${escapeHtml(session.username)}</strong>
            <span class="subtle">${escapeHtml(formatTime(session.last_seen_at))}</span>
          </div>
        `
      )
      .join("") || '<p class="subtle">暂无在线会话。</p>';
}

function renderQueue(summary) {
  const jobs = [...summary.running_jobs, ...summary.queued_jobs];
  document.getElementById("queue-list").innerHTML =
    jobs
      .map(
        (job) => `
          <div class="table-row">
            <div>
              <strong>${escapeHtml(job.id.slice(0, 8))}</strong>
              <p class="subtle">${escapeHtml(job.username)} · ${escapeHtml(job.progress.current_step)}</p>
            </div>
            <span class="status status-${job.status}">${escapeHtml(job.status)}</span>
          </div>
        `
      )
      .join("") || '<p class="subtle">队列为空。</p>';
}

function renderAccountSummary(accounts) {
  document.getElementById("account-summary").innerHTML =
    accounts
      .map(
        (item) => `
          <div class="table-row">
            <strong>${escapeHtml(item.username)}</strong>
            <span class="subtle">余额 ${Number(item.balance_credits || 0).toFixed(2)} · 已消费 ${Number(item.spent_credits || 0).toFixed(2)} · 总计 ${item.total} · 成功 ${item.succeeded}</span>
          </div>
        `
      )
      .join("") || '<p class="subtle">暂无任务统计。</p>';
}

function transactionLabel(type) {
  const labels = {
    grant: "赠送",
    recharge: "充值",
    charge: "扣费",
    refund: "退款",
  };
  return labels[type] || type || "流水";
}

function renderCreditLedger(transactions) {
  document.getElementById("credit-ledger").innerHTML =
    transactions
      .map((item) => {
        const amount = Number(item.amount || 0);
        return `
          <div class="table-row">
            <div>
              <strong>${escapeHtml(item.username || "unknown")} · ${transactionLabel(item.transaction_type)}</strong>
              <p class="subtle">${escapeHtml(item.note || "")} · ${escapeHtml(formatTime(item.created_at))}</p>
            </div>
            <span class="subtle">${amount > 0 ? "+" : ""}${amount.toFixed(2)} · 余额 ${Number(item.balance_after || 0).toFixed(2)}</span>
          </div>
        `;
      })
      .join("") || '<p class="subtle">暂无积分流水。</p>';
}

async function refreshAdmin() {
  const [monitor, users, credits] = await Promise.all([
    fetchJson("/admin/monitor"),
    fetchJson("/admin/users"),
    fetchJson("/admin/credits"),
  ]);
  renderStatus(monitor);
  renderSessions(monitor.online_users);
  renderQueue(monitor.task_summary);
  renderAccountSummary(monitor.account_summary);
  renderUsers(users);
  renderCreditLedger(credits);
}

document.getElementById("admin-refresh")?.addEventListener("click", refreshAdmin);
document.getElementById("credits-refresh")?.addEventListener("click", refreshAdmin);

document.getElementById("model-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const status = document.getElementById("model-status");
  try {
    await fetchJson("/admin/settings/model", {
      method: "POST",
      body: JSON.stringify({
        codex_model: form.codex_model.value.trim(),
        codex_reasoning_effort: form.codex_reasoning_effort.value.trim(),
      }),
    });
    status.textContent = "已保存。";
  } catch (error) {
    status.textContent = error.message;
  }
});

document.getElementById("user-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const status = document.getElementById("user-status");
  try {
    await fetchJson("/admin/users", {
      method: "POST",
      body: JSON.stringify({
        username: form.username.value.trim(),
        password: form.password.value,
        is_admin: form.is_admin.checked,
      }),
    });
    form.reset();
    status.textContent = "账号已创建。";
    await refreshAdmin();
  } catch (error) {
    status.textContent = error.message;
  }
});

document.getElementById("user-list")?.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  const passwordId = target.dataset.password;
  const rechargeId = target.dataset.recharge;
  const disableId = target.dataset.disable;
  const enableId = target.dataset.enable;
  try {
    if (rechargeId) {
      const amount = Number(window.prompt("充值积分数量"));
      if (!Number.isFinite(amount) || amount <= 0) return;
      await fetchJson(`/admin/users/${rechargeId}/recharge`, {
        method: "POST",
        body: JSON.stringify({ amount, note: "管理员充值" }),
      });
    } else if (passwordId) {
      const password = window.prompt("输入新密码，至少 8 位");
      if (!password) return;
      await fetchJson(`/admin/users/${passwordId}/password`, {
        method: "POST",
        body: JSON.stringify({ password }),
      });
    } else if (disableId) {
      await fetchJson(`/admin/users/${disableId}/disable`, { method: "POST" });
    } else if (enableId) {
      await fetchJson(`/admin/users/${enableId}/enable`, { method: "POST" });
    }
    await refreshAdmin();
  } catch (error) {
    document.getElementById("user-status").textContent = error.message;
  }
});

document.getElementById("cleanup-failed")?.addEventListener("click", async () => {
  const payload = await fetchJson("/admin/jobs/cleanup-failed", { method: "POST" });
  window.alert(`已清理 ${payload.removed_count} 个任务`);
  await refreshAdmin();
});

setInterval(refreshAdmin, 5000);
refreshAdmin();
