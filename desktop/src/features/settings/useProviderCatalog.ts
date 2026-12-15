import { useEffect, useState } from "react";
import { useApp } from "../../state/AppContext";
import type { ProviderPreset } from "../../types/reef";

export function subscriptionName(provider: string) {
  if (provider === "OpenAI") return "OpenAI · ChatGPT";
  if (provider === "GitHub-Copilot") return "GitHub Copilot";
  return provider;
}

export function useProviderCatalog() {
  const { request, connection } = useApp();
  const [presets, setPresets] = useState<ProviderPreset[] | null>(null);
  useEffect(() => {
    if (!connection.connected) return;
    let active = true;
    void request<{ presets: ProviderPreset[] }>("connections").then(({ result, status }) => {
      if (active) setPresets(status === "known" && Array.isArray(result?.presets) ? result.presets : []);
    }).catch(() => { if (active) setPresets([]); });
    return () => { active = false; };
  }, [request, connection.connected]);
  return presets;
}
