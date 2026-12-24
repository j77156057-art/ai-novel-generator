<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { Activity, CheckCircle2, CircleAlert, Database, Download, Globe2, RefreshCw, Server, TriangleAlert } from "@lucide/vue";
import { api } from "@/api/client";
import type { DiagnosticsBackupList, DiagnosticsReport, DiagnosticsRunDetail, EnsembleUsage } from "@/api/types";
import LoadingState from "@/components/LoadingState.vue";

const report = ref<DiagnosticsReport | null>(null);
const loading = ref(false);
const error = ref("");
const backupBusy = ref(false);
const notice = ref("");
const backups = ref<DiagnosticsBackupList>({ backups: [] });
const selectedRun = ref<DiagnosticsRunDetail | null>(null);
const detailBusy = ref(false);
const actionBusy = ref(false);
const backupPreview = ref<{ filename: string; integrity: string; tables: Record<string, number> } | null>(null);
const router = useRouter();

const modelRows = computed(() => report.value ? Object.entries(report.value.models).map(([key, value]) => ({ key, ...value })) : []);
const formatBytes = (value: number | null) => {
  if (value == null) return "—";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
};
const roleName = (key: string) => ({ writer: "正文", assistant: "助手", distiller: "蒸馏", ensemble: "分角色合演" }[key] || key);
function receipt(usage: EnsembleUsage) {
  if (!usage.requests) return "未发起额外请求";
  const amount = [usage.input_tokens, usage.output_tokens].map(n => n == null ? "未知" : n.toLocaleString());
  const tip = usage.reported < usage.requests ? " · 部分用量未知" : "";
  return usage.requests + " 次请求 · " + amount[0] + " 入 / " + amount[1] + " 出" + tip;
}
const formatCost = (value: number) => value > 0 ? `$${value.toFixed(4)}` : "—";
const formatTokens = (value: number) => value >= 1000 ? `${(value / 1000).toFixed(1)}k` : String(value || 0);
const healthCards = computed(() => {
  const current = report.value;
  if (!current) return [];
  const liveModels = modelRows.value.filter((row) => !row.is_fallback).length;
  const modelCount = modelRows.value.length;
  return [
    { label: "服务", value: current.version.fresh ? "已同步" : "需重启", detail: current.version.git_sha || "版本未知", tone: current.version.fresh ? "ok" : "warn" },
    { label: "数据库", value: current.database.ok ? "已连接" : "连接失败", detail: current.database.dialect, tone: current.database.ok ? "ok" : "bad" },
    { label: "模型", value: modelCount ? `${liveModels}/${modelCount} 真实` : "未配置", detail: liveModels ? "有真实调用渠道" : "当前使用回落", tone: liveModels ? "ok" : "warn" },
    { label: "联网", value: current.web_search.enabled && current.web_search.configured ? "已启用" : "未就绪", detail: current.web_search.provider || "未配置渠道", tone: current.web_search.enabled && current.web_search.configured ? "ok" : "warn" },
  ];
});

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  try { [report.value, backups.value] = await Promise.all([api.getDiagnostics(), api.listDiagnosticsBackups()]); }
  catch (err) { error.value = err instanceof Error ? err.message : String(err); }
  finally { loading.value = false; }
}
async function showRun(runId: number): Promise<void> {
  detailBusy.value = true;
  try { selectedRun.value = await api.getDiagnosticsRun(runId); }
  catch (err) { notice.value = err instanceof Error ? err.message : String(err); }
  finally { detailBusy.value = false; }
}
async function runAction(action: "cancel" | "takeover" | "retry" | "resume"): Promise<void> {
  const run = selectedRun.value;
  if (!run || actionBusy.value) return;
  actionBusy.value = true;
  notice.value = "";
  try {
    const result = action === "cancel"
      ? await api.cancelDiagnosticsRun(run.id)
      : action === "takeover"
        ? await api.takeoverDiagnosticsRun(run.id)
        : action === "retry"
          ? await api.retryDiagnosticsRun(run.id)
          : await api.resumeDiagnosticsRun(run.id);
    if (action === "resume" && result.writing_url) {
      notice.value = result.message || "已核对快照，正在打开写作台。";
      await router.push(result.writing_url);
      return;
    }
    notice.value = action === "retry"
      ? `任务已重新发起${result.agent_run_id ? ` · 新任务 #${result.agent_run_id}` : ""}`
      : action === "cancel" ? "已请求取消任务。" : "已接管任务租约。";
    await showRun(run.id);
    await load();
  } catch (err) {
    notice.value = err instanceof Error ? err.message : String(err);
  } finally {
    actionBusy.value = false;
  }
}
async function backup(download = false): Promise<void> {
  backupBusy.value = true; notice.value = "";
  try {
    // 下载端点只发「已存在」的备份文件（不再每次 GET 现造一份整库），
    // 所以「下载诊断备份」= 先建一份，再按它返回的 filename 去下。
    const result = await api.createDiagnosticsBackup();
    if (download) {
      api.downloadDiagnosticsBackup(result.filename);
      notice.value = `备份已创建并开始下载 · ${result.filename}`;
    } else {
      notice.value = `备份已创建 · ${result.filename}`;
    }
  } catch (err) { notice.value = err instanceof Error ? err.message : String(err); }
  finally { backupBusy.value = false; }
}
async function previewBackup(filename: string): Promise<void> {
  try { backupPreview.value = await api.previewDiagnosticsBackup(filename); }
  catch (err) { notice.value = err instanceof Error ? err.message : String(err); }
}
async function restoreBackup(filename: string): Promise<void> {
  if (backupBusy.value) return;
  backupBusy.value = true;
  try { const result = await api.restoreDiagnosticsBackup(filename); notice.value = `${result.note} ${result.restored.filename}`; }
  catch (err) { notice.value = err instanceof Error ? err.message : String(err); }
  finally { backupBusy.value = false; }
}
onMounted(load);
</script>

<template>
  <section class="diagnostics-page">
    <header class="diagnostics-hero">
      <div>
        <p class="eyebrow">系统 · 运行面板</p>
        <h1>诊断中心</h1>
        <p class="lede">一眼确认服务、模型、联网和后台任务是否真的在工作。这里显示的是运行时事实，不是配置猜测。</p>
      </div>
      <div class="hero-actions">
        <button class="btn ghost" :disabled="loading" @click="load"><RefreshCw :size="15" :class="{ spin: loading }" />刷新状态</button>
        <button class="btn primary" :disabled="backupBusy" @click="backup(true)"><span v-if="backupBusy" class="button-spinner" aria-hidden="true"></span><Download v-else :size="15" />{{ backupBusy ? "正在准备备份" : "下载诊断备份" }}</button>
      </div>
    </header>

    <p v-if="error" class="notice error"><CircleAlert :size="16" />{{ error }}</p>
    <LoadingState v-if="loading && !report" variant="panel" label="正在检查系统" detail="正在读取数据库、模型、联网和后台任务状态" :rows="4" />
    <p v-if="notice" class="notice"><CheckCircle2 :size="16" />{{ notice }}</p>
    <template v-if="report">
      <div class="status-banner" :class="report.ok ? 'good' : 'warn'">
        <CheckCircle2 v-if="report.ok" :size="20" /><TriangleAlert v-else :size="20" />
        <div><strong>{{ report.ok ? "系统状态正常" : "需要留意" }}</strong><span>检查于 {{ report.generated_at }} · {{ report.version.git_sha || "未识别版本" }}</span></div>
      </div>
      <section class="health-strip" aria-label="运行状态摘要">
        <article v-for="card in healthCards" :key="card.label" class="health-card" :class="`health-${card.tone}`">
          <span class="health-dot" aria-hidden="true"></span>
          <div><small>{{ card.label }}</small><strong>{{ card.value }}</strong><em>{{ card.detail }}</em></div>
        </article>
      </section>
      <div class="grid">
        <article class="panel">
          <div class="panel-title"><Server :size="17" /><h2>代码版本</h2></div>
          <dl><dt>提交</dt><dd class="mono">{{ report.version.git_sha || "—" }}</dd><dt>工作区</dt><dd>{{ report.version.dirty ? "有未提交改动" : "干净" }}</dd><dt>进程</dt><dd>{{ report.version.fresh ? "与当前代码一致" : "需要重启服务" }}</dd></dl>
        </article>
        <article class="panel">
          <div class="panel-title"><Database :size="17" /><h2>数据库</h2></div>
          <dl><dt>连接</dt><dd :class="report.database.ok ? 'ok' : 'bad'">{{ report.database.ok ? "正常" : "失败" }}</dd><dt>类型</dt><dd>{{ report.database.dialect }}</dd><dt>文件</dt><dd>{{ report.database.path || "远程数据库" }} · {{ formatBytes(report.database.size_bytes) }}</dd></dl>
          <button class="text-action" :disabled="backupBusy" @click="backup(false)">创建 SQLite 备份 →</button>
          <ul v-if="backups.backups.length" class="backup-list"><li v-for="item in backups.backups.slice(0, 5)" :key="item.filename"><span>{{ item.filename }}<small>{{ item.integrity === 'ok' ? '校验通过' : '需检查' }} · {{ item.sha256?.slice(0, 12) }}</small></span><span class="backup-actions"><small>{{ formatBytes(item.size_bytes) }}</small><button class="text-action" @click="previewBackup(item.filename)">预览</button><button class="text-action" :disabled="backupBusy || item.integrity !== 'ok'" @click="restoreBackup(item.filename)">恢复副本</button></span></li></ul>
        </article>
        <article class="panel wide">
          <div class="panel-title"><Activity :size="17" /><h2>AgentRun 任务</h2><span class="panel-meta">{{ report.agent_runs.running }} 运行中</span></div>
          <div class="metrics"><div><b>{{ report.agent_runs.pending }}</b><span>排队</span></div><div><b>{{ report.agent_runs.success }}</b><span>成功</span></div><div><b>{{ report.agent_runs.failed }}</b><span>失败</span></div><div :class="{ danger: report.agent_runs.stale_running }"><b>{{ report.agent_runs.stale_running }}</b><span>疑似卡住</span></div></div>
          <p v-if="!report.agent_runs.recent_failures.length" class="muted">最近没有失败任务。</p>
          <ul v-else class="failure-list"><li v-for="run in report.agent_runs.recent_failures" :key="run.id"><button class="run-link" :disabled="detailBusy" @click="showRun(run.id)">#{{ run.id }} · {{ run.note || run.role }}</button><small>{{ run.model || "未记录模型" }}</small></li></ul>
          <ul v-if="report.agent_runs.stale_runs?.length" class="failure-list stale-list"><li v-for="run in report.agent_runs.stale_runs" :key="`stale-${run.id}`"><button class="run-link" :disabled="detailBusy" @click="showRun(run.id)">#{{ run.id }} · {{ run.note || run.task_type || run.role }}</button><small>超过 {{ report.recovery.stale_after_minutes }} 分钟</small></li></ul>
          <p v-if="report.agent_runs.stale_running" class="hint">有 {{ report.agent_runs.stale_running }} 条任务超过 30 分钟未结束。可打开详情检查。</p>
          <template v-if="report.agent_runs.recent_ensembles?.length">
            <h3>最近的单章合演</h3>
            <ul class="failure-list">
              <li v-for="run in report.agent_runs.recent_ensembles" :key="run.id">
                <button class="run-link" :disabled="detailBusy" @click="showRun(run.id)">
                  #{{ run.id }} · 作品 {{ run.project_id }} · {{ run.status === "approved" ? "合演准备中" : run.active ? "合演中" : run.status === "running" ? "写作中" : run.status === "success" ? "已保存" : "查看异常" }}
                </button>
                <small>{{ receipt(run) }}</small>
              </li>
            </ul>
          </template>
        </article>
        <article class="panel wide">
          <div class="panel-title"><Activity :size="17" /><h2>模型实际生效</h2></div>
          <div class="model-list"><div v-for="row in modelRows" :key="row.key" class="model-row"><div><strong>{{ roleName(row.key) }}</strong><span>{{ row.label }} · {{ row.model || "未配置" }}</span></div><span class="pill" :class="row.is_fallback ? 'fallback' : 'live'">{{ row.is_fallback ? "本地回落" : "真实调用" }}</span></div></div>
        </article>
        <article class="panel wide">
          <div class="panel-title"><Activity :size="17" /><h2>调用遥测</h2><span class="panel-meta">仅统计已写入的 AgentRun</span></div>
          <div v-if="!Object.keys(report.agent_runs.telemetry || {}).length" class="muted">暂无可用遥测。模型未返回 usage 时，token 会保持未知，不会估算。</div>
          <div v-else class="telemetry-grid"><div v-for="(row, key) in report.agent_runs.telemetry" :key="key" class="telemetry-row"><strong>{{ roleName(String(key)) }}</strong><span>{{ row.calls }} 项任务 · 失败 {{ row.failures }} 次</span><span>{{ formatTokens(row.input_tokens) }} / {{ formatTokens(row.output_tokens) }} tokens · {{ row.avg_duration_ms }} ms</span><b>{{ formatCost(row.cost_usd) }}</b></div></div>
        </article>
        <article class="panel">
          <div class="panel-title"><Globe2 :size="17" /><h2>联网搜索</h2></div>
          <dl><dt>状态</dt><dd>{{ report.web_search.enabled ? (report.web_search.configured ? "已启用" : "已开但未配置") : "未启用" }}</dd><dt>渠道</dt><dd>{{ report.web_search.provider }}</dd><dt>密钥</dt><dd>{{ report.web_search.has_key ? "已配置（已隐藏）" : "未配置" }}</dd></dl>
        </article>
      </div>
      <div v-if="backupPreview" class="modal-backdrop" @click.self="backupPreview = null"><section class="run-modal panel"><div class="panel-title"><Database :size="17" /><h2>备份预览</h2><button class="close" @click="backupPreview = null">关闭</button></div><p class="mono">{{ backupPreview.filename }} · {{ backupPreview.integrity }}</p><ul class="backup-list"><li v-for="(count, table) in backupPreview.tables" :key="table"><span>{{ table }}</span><small>{{ count }} 行</small></li></ul></section></div>
      <div v-if="selectedRun" class="modal-backdrop" @click.self="selectedRun = null">
        <section class="run-modal panel">
          <div class="panel-title">
            <Activity :size="17" /><h2>任务 #{{ selectedRun.id }}</h2>
            <button class="close" @click="selectedRun = null">关闭</button>
          </div>
          <dl>
            <dt>状态</dt><dd>{{ selectedRun.status }}<span v-if="selectedRun.stale" class="bad"> · 疑似卡住</span></dd>
            <dt>类型</dt><dd>{{ selectedRun.ensemble ? "单章合演" : selectedRun.task_type || selectedRun.role }}</dd>
            <dt>模型</dt><dd>{{ selectedRun.model || '未记录' }}</dd>
            <template v-if="selectedRun.ensemble">
              <dt>额外用量</dt><dd>{{ receipt(selectedRun.ensemble) }}</dd>
            </template>
            <template v-else><dt>证据</dt><dd>{{ selectedRun.evidence_count }} 条</dd></template>
            <dt>耗时</dt><dd>{{ selectedRun.duration_ms == null ? '未记录' : selectedRun.duration_ms + ' ms' }}</dd>
            <dt>尝试</dt><dd>{{ selectedRun.attempt || 1 }} / {{ selectedRun.max_attempts || 1 }}</dd>
            <dt>请求指纹</dt><dd class="mono">{{ selectedRun.request_hash }}</dd>
          </dl>
          <p v-if="selectedRun.error_message" class="hint bad">{{ selectedRun.error_code || '失败' }} · {{ selectedRun.error_message }}</p>
          <p class="hint">{{ selectedRun.recovery.reason }}</p>
          <div v-if="selectedRun.recovery.resume?.available" class="resume-summary">
            <strong>可从快照继续</strong>
            <span>已核对 {{ selectedRun.recovery.resume.completed_calls }} / {{ selectedRun.recovery.resume.total_calls }} 个阶段调用</span>
            <span v-if="selectedRun.recovery.resume.next_stage">下一步：{{ selectedRun.recovery.resume.next_stage }}</span>
            <span v-if="selectedRun.recovery.resume.completed_stages.length">已完成：{{ selectedRun.recovery.resume.completed_stages.slice(-3).join(" · ") }}</span>
          </div>
          <div class="run-actions">
            <button v-if="selectedRun.recovery.action === 'resume_ensemble'" class="btn primary"
              :disabled="actionBusy" @click="runAction('resume')">继续合演</button>
            <button v-if="selectedRun.status === 'failed' && selectedRun.recovery.available" class="btn primary"
              :disabled="actionBusy || selectedRun.recovery.action === 'resume_ensemble'" @click="runAction('retry')">重试任务</button>
            <button v-if="selectedRun.status === 'running' && selectedRun.stale && selectedRun.recovery.available" class="btn"
              :disabled="actionBusy" @click="runAction('takeover')">接管租约</button>
            <button v-if="!selectedRun.cancel_requested && (selectedRun.ensemble?.active ?? ['running','pending','queued'].includes(selectedRun.status))"
              class="btn" :disabled="actionBusy" @click="runAction('cancel')">请求取消</button>
          </div>
        </section>
      </div>
    </template>
  </section>
</template>

<style scoped>
.diagnostics-page{max-width:1120px;margin:0 auto;padding:clamp(22px,4vw,54px) 3%;color:var(--fg)}
.diagnostics-hero{display:flex;justify-content:space-between;gap:24px;align-items:end;margin-bottom:28px}.eyebrow{color:var(--accent);font-size:12px;letter-spacing:.12em;text-transform:uppercase;margin:0 0 8px}.diagnostics-hero h1{font:700 clamp(30px,5vw,48px) var(--font-serif);margin:0 0 10px}.lede{max-width:600px;color:var(--fg-muted);line-height:1.7;margin:0}.hero-actions{display:flex;gap:8px;flex-wrap:wrap}.status-banner{display:flex;gap:12px;align-items:center;padding:16px 18px;border:1px solid var(--border);border-radius:var(--radius-md);margin-bottom:16px}.status-banner.good{background:color-mix(in srgb,#247b5a 10%,var(--bg-elev));color:#237354}.status-banner.warn{background:color-mix(in srgb,#b36b16 12%,var(--bg-elev));color:#9a5b12}.status-banner strong,.status-banner span{display:block}.status-banner span{font-size:12px;color:var(--fg-muted);margin-top:3px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.panel{border:1px solid var(--border);border-radius:var(--radius-md);background:var(--bg-elev);padding:18px;min-width:0}.panel.wide{grid-column:span 2}.panel-title{display:flex;align-items:center;gap:8px;margin-bottom:16px;color:var(--accent-ink)}.panel-title h2{font-size:15px;margin:0}.panel-meta{margin-left:auto;color:var(--fg-muted);font-size:12px}.panel dl{display:grid;grid-template-columns:62px 1fr;gap:10px 12px;margin:0;font-size:13px}.panel dt{color:var(--fg-muted)}.panel dd{margin:0;overflow:hidden;text-overflow:ellipsis}.mono{font-family:ui-monospace,monospace}.ok{color:#237354}.bad,.danger{color:#b04b3f}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}.metrics div{background:var(--bg-sunken);border-radius:10px;padding:13px}.metrics b,.metrics span{display:block}.metrics b{font-size:23px}.metrics span{color:var(--fg-muted);font-size:12px;margin-top:3px}.failure-list{list-style:none;padding:0;margin:15px 0 0;border-top:1px solid var(--border)}.failure-list li{display:flex;justify-content:space-between;gap:10px;padding:9px 0;border-bottom:1px solid var(--border);font-size:12px}.failure-list small{color:var(--fg-muted)}.model-list{display:grid;gap:8px}.model-row{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 12px;background:var(--bg-sunken);border-radius:9px}.model-row strong,.model-row span{display:block}.model-row span{font-size:12px;color:var(--fg-muted);margin-top:3px}.pill{padding:4px 8px;border-radius:99px;font-size:11px!important;white-space:nowrap}.pill.live{background:#d9eee4;color:#237354}.pill.fallback{background:#f8e8d2;color:#9a5b12}.text-action{border:0;background:none;color:var(--accent);padding:14px 0 0;cursor:pointer;font-size:12px}.muted{font-size:12px;color:var(--fg-muted)}.notice{display:flex;align-items:center;gap:7px;color:#237354;font-size:13px}.notice.error{color:#b04b3f}.spin{animation:spin .8s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
.run-link{border:0;background:none;color:var(--fg);padding:0;cursor:pointer;text-align:left}.run-link:hover{color:var(--accent)}.backup-list{list-style:none;padding:0;margin:12px 0 0;border-top:1px solid var(--border)}.backup-list li{display:flex;justify-content:space-between;gap:8px;padding:7px 0;border-bottom:1px solid var(--border);font-size:11px}.backup-list small{display:block;margin-top:3px;color:var(--fg-muted)}.hint{font-size:12px;color:var(--fg-muted);line-height:1.5}.close{margin-left:auto;border:0;background:none;color:var(--fg-muted);cursor:pointer}.modal-backdrop{position:fixed;inset:0;z-index:40;background:rgba(20,25,24,.35);display:grid;place-items:center;padding:20px}.run-modal{width:min(560px,100%);box-shadow:0 18px 55px rgba(0,0,0,.2)}
.run-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:18px}
.resume-summary{display:grid;gap:4px;margin-top:14px;padding:12px;border:1px solid color-mix(in srgb,var(--accent) 32%,var(--border));border-radius:10px;background:color-mix(in srgb,var(--accent) 8%,var(--bg-elev));font-size:12px}.resume-summary span{color:var(--fg-muted)}
.backup-actions{display:flex;align-items:center;gap:8px}.backup-actions .text-action{padding:0}
.telemetry-grid{display:grid;gap:8px}.telemetry-row{display:grid;grid-template-columns:72px 1fr 1.4fr auto;gap:10px;align-items:center;padding:10px 12px;background:var(--bg-sunken);border-radius:9px;font-size:12px}.telemetry-row span{color:var(--fg-muted)}.telemetry-row b{font-variant-numeric:tabular-nums}@media(max-width:720px){.telemetry-row{grid-template-columns:1fr 1fr}.telemetry-row b{grid-column:2}}
@media(max-width:720px){.diagnostics-hero{display:block}.hero-actions{margin-top:18px}.grid{grid-template-columns:1fr}.panel.wide{grid-column:auto}.metrics{grid-template-columns:repeat(2,1fr)}}
.health-strip{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:0 0 16px}.health-card{display:flex;align-items:flex-start;gap:10px;padding:13px 14px;border:1px solid var(--border);border-radius:12px;background:var(--bg-elev);box-shadow:var(--shadow-sm)}.health-dot{width:8px;height:8px;flex:none;margin-top:5px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 3px var(--ok-soft)}.health-card small,.health-card strong,.health-card em{display:block}.health-card small{color:var(--fg-muted);font-size:11px}.health-card strong{margin-top:2px;font-size:15px}.health-card em{margin-top:2px;color:var(--fg-faint);font-size:11px;font-style:normal;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.health-warn .health-dot{background:var(--warn);box-shadow:0 0 0 3px var(--warn-soft)}.health-bad .health-dot{background:var(--danger);box-shadow:0 0 0 3px var(--danger-soft)}
.button-spinner{width:13px;height:13px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:button-spin .7s linear infinite}@keyframes button-spin{to{transform:rotate(360deg)}}
@media(max-width:720px){.health-strip{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
