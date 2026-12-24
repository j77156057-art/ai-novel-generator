<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { CircleAlert, LoaderCircle, LockKeyhole } from "@lucide/vue";
import { api } from "@/api/client";

/**
 * 口令登录页。
 *
 * 只有在后端设了 `APP_PASSWORD` 时才会走到这里（没设口令时守卫直接放行，
 * 进来也只是看到一个「未启用登录」的提示）。口令换的是 **HttpOnly cookie**，
 * 前端读不到 token —— 「已登录」这件事只能靠 `GET /api/auth/session` 问后端。
 */
const route = useRoute();
const router = useRouter();

const password = ref("");
const busy = ref(false);
const error = ref("");
/** 后端门锁是否启用：null = 还没问出来；false = 没启用。 */
const authEnabled = ref<boolean | null>(null);

/** 登录成功后回哪里：只接受站内绝对路径（`//evil.com` 这类协议相对地址一律丢掉）。 */
function nextPath(): string {
  const raw = route.query.next;
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) {
    return "/projects";
  }
  if (value.startsWith("/login")) return "/projects";
  return value;
}

async function submit(): Promise<void> {
  if (busy.value) return;
  const value = password.value;
  if (!value) {
    error.value = "请输入口令";
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    await api.login(value);
    password.value = "";
    // 守卫那边的登录态是「required」，下一次导航会自己再探一次会话自愈。
    await router.replace(nextPath());
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

onMounted(async () => {
  try {
    const session = await api.getAuthSession();
    authEnabled.value = session.auth_enabled !== false;
  } catch {
    // 401 = 门锁开着（还没登录），这正是本页存在的理由；
    // 其它错误也按「门锁开着」处理，至少让人还能试着输一次口令。
    authEnabled.value = true;
  }
});
</script>

<template>
  <section class="login-page">
    <form class="login-card" @submit.prevent="submit">
      <p class="eyebrow">私有化部署</p>
      <h1><LockKeyhole :size="22" />请输入口令</h1>
      <p class="lede">
        这台机器上的私人写作台。口令由部署者设置在 <code>APP_PASSWORD</code> 里，
        输对之后浏览器会拿到一枚 HttpOnly 会话 cookie，有效期 12 小时。
      </p>

      <p v-if="authEnabled === false" class="notice">
        <CircleAlert :size="16" />后端未启用登录门锁（没设 APP_PASSWORD），可以直接访问项目列表。
      </p>

      <label class="field" for="login-password">
        <span>站点口令</span>
        <input
          id="login-password"
          v-model="password"
          type="password"
          name="password"
          autocomplete="current-password"
          placeholder="输入口令"
          :disabled="busy"
          autofocus
        />
      </label>

      <p v-if="error" class="notice error"><CircleAlert :size="16" />{{ error }}</p>

      <button class="btn primary login-submit" type="submit" :disabled="busy">
        <span v-if="busy" class="button-spinner" aria-hidden="true"></span>
        <LoaderCircle v-else :size="15" />
        {{ busy ? "正在验证" : "登录" }}
      </button>

      <p class="hint">
        连续输错 5 次会限流 60 秒。忘了口令请到部署的机器上改 <code>.env</code> 里的
        <code>APP_PASSWORD</code> 后重启服务。
      </p>
    </form>
  </section>
</template>

<style scoped>
.login-page{min-height:70vh;display:grid;place-items:center;padding:clamp(24px,6vw,64px) 5%;color:var(--fg)}
.login-card{width:min(440px,100%);border:1px solid var(--border);border-radius:var(--radius-md);background:var(--bg-elev);box-shadow:var(--shadow-md);padding:28px 26px}
.eyebrow{color:var(--accent);font-size:12px;letter-spacing:.12em;text-transform:uppercase;margin:0 0 8px}
.login-card h1{display:flex;align-items:center;gap:10px;font:700 clamp(22px,3.4vw,30px) var(--font-serif);margin:0 0 12px}
.lede{color:var(--fg-muted);line-height:1.7;margin:0 0 20px;font-size:13px}
.field{display:grid;gap:6px;margin-bottom:14px}
.field span{font-size:12px;color:var(--fg-muted)}
.field input{width:100%;padding:11px 12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg-sunken);color:var(--fg);font-size:15px;letter-spacing:.08em}
.field input:focus{outline:2px solid var(--accent-line);outline-offset:1px;background:var(--bg-elev)}
.login-submit{width:100%;justify-content:center;margin-top:4px}
.notice{display:flex;align-items:center;gap:7px;font-size:12px;line-height:1.5;color:var(--info);margin:0 0 14px}
.notice.error{color:var(--danger)}
.hint{margin:16px 0 0;color:var(--fg-faint);font-size:11px;line-height:1.7}
code{font-family:var(--font-mono);font-size:11px;background:var(--bg-sunken);padding:1px 4px;border-radius:var(--radius-xs)}
.button-spinner{width:13px;height:13px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:button-spin .7s linear infinite}@keyframes button-spin{to{transform:rotate(360deg)}}
</style>
