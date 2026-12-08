import { render, screen } from "@testing-library/react";
import { SettingsPopover } from "../SettingsPopover";
import type { LLMSettingsResponse } from "../../types/explorer";

function makeOpenAISettings(
  overrides: Partial<LLMSettingsResponse> = {},
): LLMSettingsResponse {
  return {
    llm_provider: "openai_compatible",
    ollama_base_url: "http://localhost:11434",
    llm_base_url: "http://localhost:1234/v1",
    llm_model: "local-coder",
    has_api_key: false,
    allow_oversized_repos: false,
    max_repo_size_mb: 50,
    hard_max_repo_size_mb: 250,
    active_profile: {
      name: "openai_compatible",
      max_diff_chars: 24000,
      num_ctx: 16384,
      max_evidence: 15,
      max_concurrent: 3,
    },
    ollama_reachable: false,
    models: [],
    ...overrides,
  };
}

describe("SettingsPopover", () => {
  test("shows LLM Ready badge for keyless local OpenAI-compatible servers", () => {
    const { rerender } = render(
      <SettingsPopover
        settings={makeOpenAISettings({ llm_base_url: "http://localhost:1234/v1", has_api_key: false })}
        onSave={vi.fn()}
        onRefresh={vi.fn()}
      />,
    );
    expect(screen.getByText("LLM Ready")).toBeInTheDocument();

    rerender(
      <SettingsPopover
        settings={makeOpenAISettings({ llm_base_url: null, has_api_key: false })}
        onSave={vi.fn()}
        onRefresh={vi.fn()}
      />,
    );
    expect(screen.getByText(/Offline — deterministic mode active/i)).toBeInTheDocument();
  });
});
