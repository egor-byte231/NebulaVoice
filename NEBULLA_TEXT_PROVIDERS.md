# Free text AI routes (Azure VPS)

Live priority is defined once in `TEXT_PRIORITY_ORDER` in
`nebulla_text_providers.py`, covering every configured external text route.
The ranking emphasizes estimated model capability, not provider speed or quota.
Claude Fable 5.2, DeepSeek V4 Pro and DeepSeek V4.1 Flash 1214 lead the
queue when enabled and verified; the exact ordering is approximate. The last nine external reserves are
SenseNova, Requesty, Routeway, DreamPrompting, xKiro, OpenRouter,
Vireonix, Vikasit and Airforce in that order. Local Qwen is the separate
final emergency fallback. SmartMod remains separate.
All existing routes remain present. Unconfigured, rate-limited, or failed routes
are skipped by the existing quality/failover loop. Vaaya also supplies Gemma 4
26B and GPT-OSS 120B/20B as additional fallback routes.

## Credentials and free limits

Configure these in the existing private VPS `.env` file, never in the repository.

- `SANDBASE_API_KEY`: https://www.sandbase.ai/models/z-ai/glm-5.3-flash-free —
  Bronze: 200 requests/day and 20/minute, workspace-wide. The same key and quota
  cover `deepseek/deepseek-v4.1-flash-1214:free`; it is not another 200 calls.
- `SILVR_API_KEY`: https://dashboard.silvrai.net/ — the Free plan advertises
  a renewable $3.50/day grant shared across models. Model: `deepseek-v4-pro`.
  Published tariff: $1.32/M uncached input tokens, $3.96/M output tokens
  (thinking counts too), and $0.044/M cached input. The provider refuses requests
  when an unfunded free balance runs out. Set `SILVR_FREE_PLAN_CONFIRMED=1`
  only on a Free account with no purchased balance or paid plan; never top up
  or enable a paid plan if using this configuration. This local opt-in is
  not a remote billing switch, since the paid and free grant use the same ID.
  Check https://silvrai.net/status — V4 Pro was marked Down at integration
  time, so owner load testing and automatic fallback are essential.
- `VAAYA_API_KEY`: https://vaaya.ai/free-llm-api/key — 200,000 tokens/day
  across the four free models, 30 requests/minute, reset at midnight IST.
  GitHub verification is required. Fixed IDs end in `:free`; no paid variant.
- `MODELSCOPE_API_KEY`: optional, leave unset if card or binding is required.
  Verify native, unsuffixed `deepseek-ai/DeepSeek-V4-Pro` is actually free
  in https://modelscope.ai/ before setting `MODELSCOPE_FREE_PRO_ENABLED=1`.
  Owner load tests can then call it. Set `MODELSCOPE_USER_TRAFFIC=1` only if the
  terms allow traffic from this bot; the mainland-China service has different
  eligibility and non-commercial conditions. No paid provider suffix is used.

The fixed provider URLs prevent a model environment override from accidentally
selecting a paid variant. Shared provider rate pacing and HTTP 429 cooldowns
allow fallback to another provider. SilvR's quota exhaustion (402) and
outages (502/503/504) trigger cooldowns. ModelScope is serialized. No provider
credentials are necessary for the bot's previous routes to keep working.

Use owner /ai_diagnose to check configured model IDs, the existing owner load
test for live calls, and /ai_status for per-route usage, performance and
published quota descriptions. Actual quota is enforced by each provider
and local usage is not a live balance. Live requests require keys and cannot
be verified by offline tests.

## Owner statistics and fallback

Owner Panel → Text AI lists every text route in the configured priority order. All rows start collapsed; open individual models
to see UTC daily usage, measured API outcomes, latency, last result,
cooldown and estimated or published quotas. Telegram /ai_status provides
the same details per individual expandable button. A configured key is
not proof that the upstream model is healthy.

For live requests, new routes have a 6-second (simple) or 12-second
(other) per-call timeout, and share a 12/20-second attempt budget before
the established fallback routes. The overall request can still take
longer, including queueing, an established fallback and quality checks.
A timeout blocks a new route for three minutes; 401 or a confirmed shared-key 403 from Vaaya pauses
its shared key's routes for 15 minutes. An ambiguous 403 pauses only that model. A 404 remains a model-specific
cooldown; it is not a reason to try a paid model. Check Vaaya's free
activation at https://vaaya.ai/free-llm-api/key and LLM router permission.

Use owner-only /ai_diagnose after updating credentials or when upstream
models fail. It checks each configured provider's catalog once and sends
one small synthetic OK request to each configured new model. GET-only
checks are retained for Routeway and Airforce. Successful probes clear the
tested route's existing cooldown; subsequent failures back off
exponentially (up to one hour). A shared-key denial or rate limit stops
further probes on that key. No raw provider error bodies or API keys are
included in diagnostics: fixed labels classify known error patterns.
Model IDs remain pinned to the free variants; a catalog-only alias is
reported, never automatically called or switched to a paid model.
The diagnostic makes real API calls and counts towards available free quotas.

### Verified-only user traffic

New routes remain in the owner panel at their configured priority but do
not receive user messages until a real measured API call returns usable
text. A successful owner /ai_diagnose reactivates the route, while a
subsequent timeout, HTTP error other than a quota/balance response, or
empty/truncated output puts it back into the "requires verification"
state. Automatic recovery checks unavailable authorized routes; the owner can also run /ai_diagnose.
The established providers are not subject to this gate. Existing quota
cooldowns are preserved. This avoids periodically making users wait on
unverified upstreams while bounded synthetic recovery probes are counted against free quotas.

SandBase's additional documented free candidate
`deepseek/deepseek-v4.1-flash:free` (non-1214) is tested using the same
shared account quota, and only becomes eligible after successful verification.
Diagnostics show up to 15 exact free IDs returned by SandBase and skip
POST for a configured model absent from that provider's live catalog.
SandBase GLM 5.3 Flash is suspended for ordinary user traffic and automatic
recovery by default (`SANDBASE_GLM53_USER_TRAFFIC=0`). Manual
`/ai_diagnose sandbase` remains available; once the exact free ID returns
and a real call succeeds, the owner can explicitly enable this route via
`SANDBASE_GLM53_USER_TRAFFIC=1`. The other SandBase routes are unchanged.
SilvR DeepSeek V4 Pro is reset to unverified once on rollout; a successful
manual or automatic probe restores eligibility and persists across restarts.
The configured AetherComputee GLM 5.4 production permission and verification
gate, and Munito's priority and public rollout, remain unchanged.

### AetherComputee (optional)

- Sign up at https://aethercomputee.com/signup and claim the free daily pool
  manually in the developer console. The provider advertises 5M/day and
  **50M/month**, not 50M/day. Set `AETHERCOMPUTEE_API_KEY` and confirm the
  unfunded free plan with `AETHERCOMPUTEE_FREE_PLAN_CONFIRMED=1`. Free is
  advertised for prototyping; enable `AETHERCOMPUTEE_USER_TRAFFIC=1` only
  after confirming permission for live bot traffic, and run
  `/ai_diagnose aethercomputee` to verify the configured routes.
- Five pinned model IDs, no fixed local RPM, up to 5 concurrent in-flight requests, and a shared account cap of
  1.5M tokens/day base allocation with unused local budget carried forward
  within the same calendar month (India time). The daily spend ceiling is 5M
  including carry, monthly ceiling is 46.5M, leaving 3.5M provider headroom.
  Unused accrued balance above the 5M ceiling stays in the carry bank; all
  carry expires at the monthly boundary. Accrual begins when the free account
  is configured or first used, not retroactively before that date. GLM 5.4 and Claude Fable 5.2 also share a local
  900k tokens/day and 950 requests/day cap. No paid fallback or account rotation.
- All completion attempts (including testing) reserve an estimated maximum
  before transmission in SQLite; valid reported usage settles the reservation.
  Unknown usage keeps the reservation. These are local safety budgets, not
  authoritative provider billing numbers. The owner panel includes a shared quota table and per-day history, based on IST.
- Once per Warsaw calendar day at 19:30, the bot DMs the owner a reminder
  and a console link. The actual provider reset is 19:30 winter / 20:30 summer
  and the summer reminder says to claim after the reset. A service restart
  later that evening catches up once; no missed-day spam.
- Free request contents may be logged for 30 days by the provider: review
  privacy requirements before enabling live user traffic.

AetherComputee capability-first model order: Claude Fable 5.2 → GLM 5.4 →
DeepSeek V4.1 Flash → MiMo 2.6 Flash → GLM 5.3 Flash.
Claude still requires a successful probe after HTTP 429.
For normal prompts reserve HTTP timeouts are 15/18/20/20 seconds respectively,
subject to the existing shared 20-second new-provider budget. Higher-ranked slow routes can also serve simple replies, with up to 12 seconds
within the existing shared simple-request budget. Routes are skipped if too little
time remains; DeepSeek keeps the existing 6/12 second caps. Other provider priorities,
shared quota and provider cooldown, and the verified-only and free-plan gates remain intact.

AetherComputee no longer enforces a local 12.1-second interval between calls.
All models share five in-flight slots, and HTTP 429 pauses the shared key
according to Retry-After (or 60s when missing). This is not a guarantee of
provider throughput; the upstream free-tier rate limit still applies.

Automatic recovery uses one synthetic probe at a time, only while the user
text gate is idle. It respects provider cooldowns, local quota estimates,
configured free-plan and user-traffic permissions, and a persistent 5-minute
per-provider gap (24 automatic checks per provider per UTC day). Failed
checks back off 10/20/40/60 minutes; no automatic paid route or user content
is sent. Successful measured probes restore verified status.

### Munito AI (optional, EU)
- https://docs.munito.ai/rate-limits — free per-model quota resets 00:00 UTC.
- Use an unfunded Free organization, with verified phone. Do not add credits:
  flex is a service tier, not a free-only billing switch.
- Set `MUNITO_API_KEY` and `MUNITO_FREE_PLAN_CONFIRMED=1`; run
  `/ai_diagnose munito` in the owner's private chat. The confirmed free plan is
  enabled for public traffic by default; set `MUNITO_USER_TRAFFIC=1` if previously disabled.
  Routes remain verification-gated. Set `MUNITO_USER_TRAFFIC=0` to opt out.
- DeepSeek 1017: 2M/day, 200 RPM; Qwen4 35B-A3B: 4M/day, 150 RPM;
  Gemma 4 12B: 4M/day, 20 RPM; Inkling 2 Mini: 4M/day, 15 RPM;
  DeepSeek 1214: 4M/day, 2.5 RPM. Separate limits (18M theoretical total).
- Per-model local conservative reservation and actual usage reconciliation.
  Upstream quota/capacity always takes precedence; no rollover or paid fallback.
- Preview models can change; free traffic has low priority (429/503 possible).
- Existing provider routing remains as backup.

### Fast and quality routing

Ordinary text requests now try Munito DeepSeek V4.1 Flash 1017, Vaaya
DeepSeek V4 Flash, Munito Qwen4 35B-A3B, Groq 1 (GPT-OSS 120B), then
Groq 2 (GPT-OSS 120B), followed by the remaining existing routes.
A local heuristic selects the original capability-first order for
long, explicitly analytical, chat-history, media, or web-grounded requests.
No extra classifier API calls or changes to quotas are introduced. The
owner panel lists ordinary priority and shows complex priority in model
details; request diagnostics record the routing profile and API attempt times.
