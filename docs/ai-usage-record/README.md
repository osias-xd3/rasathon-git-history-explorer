# AI Usage Record & Prompt Quality Submission Checklist

Per **RASathon 1.0 Section 6.4 (Prompt Quality — 10 marks)** and **Section 7 (Submission Requirements)**, teams must submit a **complete chat history of every AI tool used** while building the product. Judges specifically evaluate:

- Clear, specific, well-scoped requests providing context and constraints
- Evidence that outputs were reviewed, tested, and improved rather than accepted blindly
- A sensible step-by-step engineering progression
- Completeness (missing transcripts cannot be assessed)

> **Security check before freezing:** Strip or redact any accidental API keys, tokens, or personal credentials if present in any exported transcript before committing or submitting. Never commit `.env` or secret values.

---

## 1. Export Antigravity Build-Time Transcripts

Antigravity CLI stores full conversation transcripts under `~/.gemini/antigravity-cli/brain/`:

1. **Locate your main and subagent conversation IDs** (each session directory is named `<conversation-id>`):
   ```bash
   ls -lt ~/.gemini/antigravity-cli/brain/
   ```
2. **Inspect and copy the compact and full JSONL transcripts** for the main build conversation (and any spawned subagent conversations) into `docs/ai-usage-record/antigravity/`:
   ```bash
   mkdir -p docs/ai-usage-record/antigravity
   # Replace <conversation-id> with the ID(s) used to design, implement, review, and verify this project
   cp ~/.gemini/antigravity-cli/brain/<conversation-id>/.system_generated/logs/transcript.jsonl \
      docs/ai-usage-record/antigravity/<conversation-id>-transcript.jsonl
   cp ~/.gemini/antigravity-cli/brain/<conversation-id>/.system_generated/logs/transcript_full.jsonl \
      docs/ai-usage-record/antigravity/<conversation-id>-transcript_full.jsonl
   ```
3. **Include subagent transcripts** if subagents were invoked during the build (you can find invoked subagent conversation IDs by grepping `invoke_subagent` or `conversationId` in `transcript.jsonl`):
   ```bash
   grep -n "invoke_subagent" docs/ai-usage-record/antigravity/<conversation-id>-transcript.jsonl
   ```
   Copy each referenced subagent's `transcript.jsonl` / `transcript_full.jsonl` into `docs/ai-usage-record/antigravity/subagents/`.
4. **Include planning & review artifacts** (optional supporting evidence of step-by-step verification and code reviews):
   - Check `~/.gemini/antigravity-cli/brain/<conversation-id>/` for any design plans, walkthroughs, or task reports, and reference `.superpowers/sdd/` task briefs/reports if kept outside gitignore or exported here.

---

## 2. Export Any External AI Assistant Logs

If any external AI tools were used (e.g., Claude, ChatGPT, Gemini web UI, Cursor, GitHub Copilot Chat):

1. Export each session in full (JSON, Markdown, or HTML — preserving timestamps, full user prompts, and full model replies):
   - Place them under `docs/ai-usage-record/external/` (e.g., `chatgpt-architecture-discussion.md`, `claude-ui-review.json`).
2. Do **not** summarize or cherry-pick prompts; keep complete unedited turns.

---

## 3. Pre-Submission Verification Checklist

- [ ] `docs/ai-usage-record/antigravity/` contains complete `transcript.jsonl` (and `transcript_full.jsonl` where `truncated_fields` appear) for the primary build session and all subagent sessions.
- [ ] `docs/ai-usage-record/external/` contains complete exports of any other AI assistants used (or explicitly note in a manifest file if Antigravity was the sole AI tool used).
- [ ] Add a brief `docs/ai-usage-record/INDEX.md` mapping each file to the phase of the build it covers (architecture & planning, backend ingestion/DAG/AST/AI grounding, frontend UI, testing & verification).
- [ ] Verify no API keys or credentials appear in any exported transcript (`rg -n "sk-|OPENAI_API_KEY|LLM_API_KEY|ghp_" docs/ai-usage-record/`).
- [ ] Confirm all exported files are committed cleanly before the submission hard freeze.
