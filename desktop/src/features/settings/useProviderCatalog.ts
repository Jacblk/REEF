import { useEffect, useState } from "react";
import { useApp } from "../../state/AppContext";
import type { ProviderPreset } from "../../types/reef";

export function subscriptionName(provider: string) {
  if (provider === "OpenAI") return "OpenAI · Codex CLI";
  if (provider === "GitHub-Copilot") return "GitHub Copilot";
  if (provider === "Grok") return "Grok Build";
  if (provider === "Kimi-Code") return "Kimi Code";
  return provider;
}

export function cliSetup(provider: string, zh: boolean) {
  if (provider === "OpenAI") return zh
    ? "请在 Linux Core 主机安装官方 Codex CLI。在每个登记的私有 Codex 目录中执行 codex login，并选择 ChatGPT 登录。若 Core 找不到程序，请将 REEF_CODEX_CLI 设为其绝对路径并重启 Core。"
    : "Install the official Codex CLI on the Linux Core host. Run codex login inside each registration's private Codex home and choose ChatGPT. If needed, set REEF_CODEX_CLI to its absolute path and restart Core.";
  const grok = provider === "Grok";
  const name = subscriptionName(provider);
  const location = grok ? "adapters/grok/bin/grok" : "adapters/kimi-code/bin/kimi";
  const variable = grok ? "REEF_GROK_CLI" : "REEF_KIMI_CLI";
  return zh
    ? `请在 Linux Core 主机安装 ${name} 官方 CLI。将可执行文件链接到 Core 目录下的 ${location}，或将 ${variable} 设为其绝对路径，然后重启 Core。`
    : `Install the official ${name} CLI on the Linux Core host. Link it at ${location} under the Core root or set ${variable} to its absolute path, then restart Core.`;
}

export function useProviderCatalog() {
  const { request, connection } = useApp();
  const [presets, setPresets] = useState<ProviderPreset[] | null>(null);
  useEffect(() => {
    if (!connection.connected) return;
    let active = true;
    void request<{ presets: ProviderPreset[] }>("connections").then(({ result, status }) => {
      if (active) setPresets(status === "known" && Array.isArray(result?.presets) ? result.presets.filter((p) =>
        p.provider !== "OpenAI" || p.auth_method !== "oauth" || p.protocol === "codex-cli") : []);
    }).catch(() => { if (active) setPresets([]); });
    return () => { active = false; };
  }, [request, connection.connected]);
  return presets;
}
