# Free text AI routes (Azure VPS)

Live priority: **GLM-5.3 Flash (SandBase) → DeepSeek V4 Pro (ModelScope) →
DeepSeek V4 Flash (Vaaya)**, followed by existing providers and local Qwen.
All existing routes remain present. Unconfigured, rate-limited, or failed routes
are skipped by the existing quality/failover loop. Vaaya also supplies Gemma 4
26B and GPT-OSS 120B/20B as additional fallback routes.

## Credentials and free limits

Configure these in the existing private VPS `.env` file, never in the repository.

- `SANDBASE_API_KEY`: https://www.sandbase.ai/models/z-ai/glm-5.3-flash-free —
  Bronze: 200 requests/day and 20/minute, workspace-wide.
- `VAAYA_API_KEY`: https://vaaya.ai/free-llm-api/key — 200,000 tokens/day
  across the four free models, 30 requests/minute, reset at midnight IST.
  GitHub verification is required. Fixed IDs end in `:free`; no paid variant.
- `MODELSCOPE_API_KEY`: https://modelscope.ai/ — verify in the account's
  Inference panel that the native unsuffixed `deepseek-ai/DeepSeek-V4-Pro` is
  actually free and usable from the account. The international model card can
  list a paid DashScope provider instead. Set `MODELSCOPE_FREE_PRO_ENABLED=1`
  only if the exact native route is confirmed free. Owner load tests can then
  call it. Set `MODELSCOPE_USER_TRAFFIC=1` only if the account's free terms allow
  traffic from this bot; the mainland-China service has different eligibility
  and non-commercial conditions. Otherwise it remains test-only or disabled.
  No paid provider suffix is used. The stated international limit of up to
  2,000 calls/day across models is not a guaranteed allowance for V4 Pro.

The fixed provider URLs prevent a model environment override from accidentally
selecting a paid variant. Shared provider rate pacing and HTTP 429 cooldowns
allow fallback to another provider. ModelScope is serialized. No provider
credentials are necessary for the bot's previous routes to keep working.

Use owner /ai_diagnose to check configured model IDs, the existing owner load
test for live calls, and /ai_status for per-route usage, performance and
published quota descriptions. Actual quota is enforced by each provider
and local usage is not a live balance. Live requests require keys and cannot
be verified by offline tests.
