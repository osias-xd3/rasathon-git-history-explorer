import { useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Check,
  ChevronRight,
  Cpu,
  KeyRound,
  RefreshCw,
  Settings,
  X,
} from "lucide-react";
import type { LLMProvider, LLMSettingsResponse } from "../types/explorer";

interface SettingsPopoverProps {
  compact?: boolean;
  settings: LLMSettingsResponse | null;
  loading?: boolean;
  onSave: (payload: {
    llm_provider?: LLMProvider;
    ollama_base_url?: string;
    llm_base_url?: string | null;
    llm_model?: string;
    llm_api_key?: string | null;
    clear_api_key?: boolean;
    allow_oversized_repos?: boolean;
  }) => Promise<void>;
  onRefresh: () => Promise<void>;
}

export function SettingsPopover({
  compact = false,
  settings,
  loading = false,
  onSave,
  onRefresh,
}: SettingsPopoverProps) {
  const [open, setOpen] = useState(false);
  const [provider, setProvider] = useState<LLMProvider>(settings?.llm_provider ?? "ollama");
  const [ollamaUrl, setOllamaUrl] = useState(
    settings?.ollama_base_url ?? "http://localhost:11434",
  );
  const [llmBaseUrl, setLlmBaseUrl] = useState(settings?.llm_base_url ?? "");
  const [model, setModel] = useState(settings?.llm_model ?? "qwen2.5-coder:3b");
  const [apiKey, setApiKey] = useState("");
  const [allowOversized, setAllowOversized] = useState(
    settings?.allow_oversized_repos ?? false,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);

  const syncFromSettings = (current: LLMSettingsResponse | null) => {
    if (!current) return;
    setProvider(current.llm_provider);
    setOllamaUrl(current.ollama_base_url);
    setLlmBaseUrl(current.llm_base_url ?? "");
    setModel(current.llm_model);
    setAllowOversized(current.allow_oversized_repos);
    setApiKey("");
    setError(null);
  };

  const handleToggle = () => {
    const nextOpen = !open;
    if (nextOpen) {
      syncFromSettings(settings);
      setSavedNotice(false);
    }
    setOpen(nextOpen);
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!settings) return;
    setSaving(true);
    setError(null);
    setSavedNotice(false);
    try {
      await onSave({
        llm_provider: provider,
        ollama_base_url: ollamaUrl.trim(),
        llm_base_url: provider === "openai_compatible" ? llmBaseUrl.trim() || null : null,
        llm_model: model.trim(),
        ...(apiKey.trim() ? { llm_api_key: apiKey.trim() } : {}),
        allow_oversized_repos: allowOversized,
      });
      setApiKey("");
      setSavedNotice(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings.");
    } finally {
      setSaving(false);
    }
  };

  const handleClearKey = async () => {
    setSaving(true);
    setError(null);
    try {
      await onSave({ clear_api_key: true });
      setApiKey("");
      setSavedNotice(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to clear API key.");
    } finally {
      setSaving(false);
    }
  };

  const isOllama = (settings?.llm_provider ?? "ollama") === "ollama";
  const llmReady = isOllama
    ? Boolean(settings?.ollama_reachable)
    : Boolean(settings?.llm_base_url?.trim());

  const discoveredModels = settings?.models ?? [];

  return (
    <div className="relative gw-settings">
      <div className="flex items-center gap-2">
        {!compact && <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${
            llmReady
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-amber-500/30 bg-amber-500/10 text-amber-300"
          }`}
          title={
            llmReady
              ? "LLM backend reachable"
              : "LLM offline — deterministic fallback mode active"
          }
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              llmReady ? "bg-emerald-400" : "bg-amber-400"
            }`}
          />
          {llmReady ? "LLM Ready" : "Offline — deterministic mode active"}
        </span>}

        <button
          type="button"
          onClick={handleToggle}
          className={compact ? "gw-floating-action" : "inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-slate-500 hover:bg-slate-800"}
          aria-expanded={open}
          aria-label="Open runtime settings"
        >
          <Settings className="h-3.5 w-3.5 text-slate-400" />
          <span>Settings</span>
          {settings?.llm_model && (
            <span className="hidden rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-400 sm:inline">
              {settings.llm_model}
            </span>
          )}
        </button>
      </div>

      {open && (
        <div
          role="dialog"
          aria-label="Runtime LLM and Repository Settings"
          className="absolute right-0 z-50 mt-2 w-[420px] max-w-[92vw] rounded-xl border border-slate-700/80 bg-slate-900 p-4 shadow-2xl shadow-black/60"
        >
          <div className="mb-3 flex items-center justify-between border-b border-slate-800 pb-2.5">
            <div className="flex items-center gap-2">
              <Cpu className="h-4 w-4 text-sky-400" />
              <h2 className="text-sm font-semibold text-slate-100">
                Runtime AI &amp; Limits Settings
              </h2>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => void onRefresh()}
                disabled={loading}
                className="rounded p-1 text-slate-400 transition hover:bg-slate-800 hover:text-slate-200 disabled:opacity-50"
                title="Probe Ollama / refresh settings"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded p-1 text-slate-400 transition hover:bg-slate-800 hover:text-slate-200"
                aria-label="Close settings"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3 text-xs">
            <div>
              <label className="mb-1 block font-medium text-slate-300" htmlFor="llm-provider">
                LLM Provider
              </label>
              <select
                id="llm-provider"
                value={provider}
                onChange={(e) => setProvider(e.target.value as LLMProvider)}
                className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100 focus:border-sky-500 focus:outline-none"
              >
                <option value="ollama">Local Ollama (privacy-first)</option>
                <option value="openai_compatible">OpenAI-Compatible Endpoint</option>
              </select>
            </div>

            {provider === "ollama" ? (
              <div>
                <label className="mb-1 block font-medium text-slate-300" htmlFor="ollama-url">
                  Ollama Base URL
                </label>
                <input
                  id="ollama-url"
                  type="url"
                  value={ollamaUrl}
                  onChange={(e) => setOllamaUrl(e.target.value)}
                  placeholder="http://localhost:11434"
                  className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
            ) : (
              <>
                <div>
                  <label className="mb-1 block font-medium text-slate-300" htmlFor="llm-base-url">
                    OpenAI-Compatible Base URL
                  </label>
                  <input
                    id="llm-base-url"
                    type="url"
                    value={llmBaseUrl}
                    onChange={(e) => setLlmBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-100 focus:border-sky-500 focus:outline-none"
                  />
                </div>

                <div>
                  <div className="mb-1 flex items-center justify-between">
                    <label className="font-medium text-slate-300" htmlFor="llm-api-key">
                      Runtime API Key (memory only)
                    </label>
                    {settings?.has_api_key && (
                      <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                        <KeyRound className="h-2.5 w-2.5" />
                        Configured
                      </span>
                    )}
                  </div>
                  <div className="flex gap-1.5">
                    <input
                      id="llm-api-key"
                      type="password"
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                      placeholder={
                        settings?.has_api_key
                          ? "Enter new key to replace stored runtime key"
                          : "sk-..."
                      }
                      autoComplete="off"
                      className="flex-1 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-100 focus:border-sky-500 focus:outline-none"
                    />
                    {settings?.has_api_key && (
                      <button
                        type="button"
                        onClick={() => void handleClearKey()}
                        disabled={saving}
                        className="rounded-md border border-rose-500/40 bg-rose-500/10 px-2 py-1 text-rose-300 transition hover:bg-rose-500/20"
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>
              </>
            )}

            <div>
              <label className="mb-1 block font-medium text-slate-300" htmlFor="llm-model">
                Model Name
              </label>
              {provider === "ollama" && discoveredModels.length > 0 && (
                <select
                  aria-label="Discovered Ollama models"
                  value={discoveredModels.includes(model) ? model : ""}
                  onChange={(e) => {
                    if (e.target.value) setModel(e.target.value);
                  }}
                  className="mb-1.5 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-200 focus:border-sky-500 focus:outline-none"
                >
                  <option value="">Select discovered model...</option>
                  {discoveredModels.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              )}
              <input
                id="llm-model"
                type="text"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                placeholder="qwen2.5-coder:3b"
                className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-slate-100 focus:border-sky-500 focus:outline-none"
              />
            </div>

            <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
              <input
                type="checkbox"
                checked={allowOversized}
                onChange={(e) => setAllowOversized(e.target.checked)}
                className="mt-0.5 rounded border-slate-600 bg-slate-900 text-sky-500 focus:ring-sky-500"
              />
              <div>
                <div className="font-medium text-slate-200">
                  Allow oversized repos (up to {settings?.hard_max_repo_size_mb ?? 250} MB)
                </div>
                <div className="text-[11px] text-slate-400">
                  Default safety cap is {settings?.max_repo_size_mb ?? 50} MB.
                </div>
              </div>
            </label>

            {settings?.active_profile && (
              <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-slate-800 bg-slate-950/50 px-2.5 py-1.5 text-[11px] text-slate-400">
                <ChevronRight className="h-3 w-3 text-slate-500" />
                <span>Profile:</span>
                <span className="font-mono text-slate-200">
                  {settings.active_profile.name}
                </span>
                <span>·</span>
                <span>diff {settings.active_profile.max_diff_chars} chars</span>
                <span>·</span>
                <span>ctx {settings.active_profile.num_ctx}</span>
              </div>
            )}

            {error && (
              <div className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-2 text-rose-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                <span>{error}</span>
              </div>
            )}

            {savedNotice && !error && (
              <div className="flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/10 p-2 text-emerald-200">
                <Check className="h-3.5 w-3.5 text-emerald-400" />
                <span>Runtime settings updated in memory.</span>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded-md border border-slate-700 px-3 py-1.5 text-slate-300 transition hover:bg-slate-800"
              >
                Close
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-md bg-sky-600 px-3 py-1.5 font-medium text-white transition hover:bg-sky-500 disabled:opacity-50"
              >
                {saving ? "Saving..." : "Apply Settings"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
