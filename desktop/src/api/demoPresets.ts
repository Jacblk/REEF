import type { ProviderPreset } from "../types/reef";

// Offline examples only. Connected desktops read the active Core catalog.
const examples: Array<[string, string, string, string, ProviderPreset["auth_method"], string, string | null]> = [
  ["openai", "OpenAI", "OpenAI", "openai-responses", "api_credentials", "OPENAI_API_KEY", null],
  ["anthropic", "Anthropic", "Anthropic", "anthropic", "api_credentials", "ANTHROPIC_API_KEY", "claude-opus-5-5"],
  ["deepseek", "DeepSeek", "DeepSeek", "deepseek-responses", "api_credentials", "DEEPSEEK_API_KEY", "deepseek-flash"],
  ["deepseek-chat", "DeepSeek-Chat", "DeepSeek (Chat Completions)", "openai-chat", "api_credentials", "DEEPSEEK_API_KEY", "deepseek-v4-pro"],
  ["openrouter", "OpenRouter", "OpenRouter", "openai-chat", "api_credentials", "OPENROUTER_API_KEY", "anthropic/claude-opus-5.5"],
  ["gemini", "Gemini", "Google Gemini", "openai-chat", "api_credentials", "GEMINI_API_KEY", "gemini-4-neon"],
  ["kimi", "Kimi", "Moonshot Kimi", "openai-chat", "api_credentials", "MOONSHOT_API_KEY", "kimi-k3.1-pro"],
  ["kimi-cn", "Kimi-CN", "Moonshot Kimi (CN)", "openai-chat", "api_credentials", "MOONSHOT_API_KEY", "kimi-k3.1-pro"],
  ["qwen", "Qwen", "Alibaba Qwen", "openai-chat", "api_credentials", "DASHSCOPE_API_KEY", "qwen3.8-max"],
  ["qwen-cn", "Qwen-CN", "Alibaba Qwen (CN)", "openai-chat", "api_credentials", "DASHSCOPE_API_KEY", "qwen3.8-max"],
  ["zai", "Zai", "Z.ai GLM", "openai-chat", "api_credentials", "ZAI_API_KEY", "glm-5.3"],
  ["zhipu", "Zhipu", "Zhipu GLM (CN)", "openai-chat", "api_credentials", "ZHIPU_API_KEY", "glm-5.3"],
  ["minimax", "MiniMax", "MiniMax", "openai-chat", "api_credentials", "MINIMAX_API_KEY", "MiniMax-M3"],
  ["minimax-cn", "MiniMax-CN", "MiniMax (CN)", "openai-chat", "api_credentials", "MINIMAX_API_KEY", "MiniMax-M3"],
  ["xai", "xAI", "xAI", "openai-chat", "api_credentials", "XAI_API_KEY", "grok-4.7"],
  ["groq", "Groq", "Groq", "openai-chat", "api_credentials", "GROQ_API_KEY", "openai/gpt-oss-120b"],
  ["mistral", "Mistral", "Mistral", "openai-chat", "api_credentials", "MISTRAL_API_KEY", "mistral-large-4"],
  ["ollama", "Ollama", "Ollama (local)", "openai-chat", "none", "", null],
  ["lmstudio", "LMStudio", "LM Studio (local)", "openai-chat", "none", "", null],
  ["codex", "OpenAI", "OpenAI · Codex CLI", "codex-cli", "oauth", "", null],
  ["grok", "Grok", "Grok Build", "grok-cli", "oauth", "", "grok-4.7"],
  ["kimi-code", "Kimi-Code", "Kimi Code", "kimi-code-cli", "oauth", "", "kimi-for-coding"],
  ["github-copilot", "GitHub-Copilot", "GitHub Copilot", "copilot-sdk", "oauth", "", "auto"],
  ["custom", "Custom", "Custom compatible endpoint", "openai-chat", "api_credentials", "", null],
];

const openAiEfforts = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
const anthropicEfforts = ["low", "medium", "high", "max"];

export const demoPresets: ProviderPreset[] = examples.map(
  ([service_id, provider, label, protocol, auth_method, api_key_env, suggested_model]) => ({
    service_id, provider, label, protocol, auth_method, api_key_env, suggested_model,
    reasoning_efforts: auth_method === "oauth" && provider !== "OpenAI" ? [] : protocol === "openai-chat" || provider === "OpenAI"
      ? openAiEfforts : provider === "Anthropic" ? anthropicEfforts : ["none", "low", "high", "max"],
    efforts_by_protocol: provider === "Custom" ? {
      "openai-chat": openAiEfforts, "openai-responses": openAiEfforts, anthropic: anthropicEfforts,
    } : undefined,
  }),
);
