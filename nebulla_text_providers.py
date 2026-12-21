"""Free-only text routes; credentials and user-traffic permission are explicit."""
import os

VAAYA_URL = "https://vaaya.ai/api/llm/v1/chat/completions"
SANDBASE_URL = "https://api.sandbase.ai/v1/chat/completions"
MODELSCOPE_URL = "https://api-inference.modelscope.ai/v1/chat/completions"
SILVR_URL = "https://api.silvrai.net/v1/chat/completions"

AETHER_URL = "https://api.aethercomputee.com/v1/chat/completions"
AETHER_ROUTES = [("AetherComputee " + label, "AETHERCOMPUTEE_API_KEY", AETHER_URL, model)
                 for label, model in [("DeepSeek V4.1 Flash", "deepseek-v4.1-flash"),
                     ("GLM 5.4", "glm-5.4"), ("MiMo 2.6 Flash", "mimo-2.6-flash"),
                     ("GLM 5.3 Flash", "glm-5.3-flash"), ("Claude Fable 5.2", "claude-fable-5.2")]]

NEW_TEXT_ROUTES = [
    ("SandBase GLM 5.3 Flash", "SANDBASE_API_KEY", SANDBASE_URL, "z-ai/glm-5.3-flash:free"),
    ("SilvR DeepSeek V4 Pro", "SILVR_API_KEY", SILVR_URL, "deepseek-v4-pro"),
    ("SandBase DeepSeek V4.1 Flash 1214", "SANDBASE_API_KEY", SANDBASE_URL, "deepseek/deepseek-v4.1-flash-1214:free"),
    ("Vaaya DeepSeek V4 Flash", "VAAYA_API_KEY", VAAYA_URL, "deepseek/deepseek-v4-flash:free"),
    ("ModelScope DeepSeek V4 Pro", "MODELSCOPE_API_KEY", MODELSCOPE_URL, "deepseek-ai/DeepSeek-V4-Pro"),
    ("Vaaya Gemma 4 26B", "VAAYA_API_KEY", VAAYA_URL, "google/gemma-4-26b-a4b-it:free"),
    ("Vaaya GPT-OSS 120B", "VAAYA_API_KEY", VAAYA_URL, "openai/gpt-oss-120b:free"),
    ("Vaaya GPT-OSS 20B", "VAAYA_API_KEY", VAAYA_URL, "openai/gpt-oss-20b:free"),
    ("SandBase DeepSeek V4.1 Flash", "SANDBASE_API_KEY", SANDBASE_URL, "deepseek/deepseek-v4.1-flash:free"),
    *AETHER_ROUTES,
]
NEW_ROUTE_NAMES = frozenset(route[0] for route in NEW_TEXT_ROUTES)
PRIORITY = {route[0]: i for i, route in enumerate(NEW_TEXT_ROUTES[:4])}
# Optional free ModelScope Pro remains a backup for SilvR Pro.
PRIORITY["ModelScope DeepSeek V4 Pro"] = PRIORITY["SilvR DeepSeek V4 Pro"]
LOW_REASONING_ROUTES = frozenset({
    "SandBase GLM 5.3 Flash", "SandBase DeepSeek V4.1 Flash 1214",
    "SilvR DeepSeek V4 Pro", "ModelScope DeepSeek V4 Pro", "Vaaya DeepSeek V4 Flash",
    "SandBase DeepSeek V4.1 Flash",
    *(route[0] for route in AETHER_ROUTES),
})


DEEPSEEK_ROUTES = frozenset(route[0] for route in NEW_TEXT_ROUTES if 'deepseek' in route[3].lower())


def generation_limits(name, base_limit):
    """Allow DeepSeek internal reasoning without increasing the visible answer target."""
    if name not in DEEPSEEK_ROUTES:
        return base_limit, base_limit
    return {
        256: (768, 1536),
        512: (1024, 2048),
        1024: (1536, 3072),
        2048: (3072, 4096),
    }.get(base_limit, (base_limit, base_limit))


def generation_after_truncation(limit, ceiling):
    return min(ceiling, limit + max(256, limit // 2))


def new_text_config(route, env=None):
    """Fixed hosts and IDs: never switch a free route to its paid equivalent."""
    env = os.environ if env is None else env
    name, key_name, url, model = route
    key = env.get(key_name, '').strip()
    if name.startswith("ModelScope "):
        # The global catalog may expose a paid third-party provider instead.
        # Enable only after verifying the unsuffixed native free route in the
        # user's account. No DashScope or other commercial provider suffix.
        if env.get("MODELSCOPE_FREE_PRO_ENABLED") != "1":
            key = ""
    elif name.startswith("SilvR "):
        # SilvR uses the same model ID for free grants and topped-up balances.
        # The owner must confirm an unfunded free-plan account; this is not
        # a claim that the gateway has a provider-side free-only switch.
        if env.get("SILVR_FREE_PLAN_CONFIRMED") != "1":
            key = ""
    elif name.startswith("AetherComputee "):
        if env.get("AETHERCOMPUTEE_FREE_PLAN_CONFIRMED") != "1":
            key = ""
    return key or None, url, model


def user_traffic_allowed(name, env=None):
    env = os.environ if env is None else env
    if name.startswith("ModelScope "):
        return env.get("MODELSCOPE_USER_TRAFFIC") == "1"
    if name.startswith("AetherComputee "):
        return env.get("AETHERCOMPUTEE_USER_TRAFFIC") == "1"
    return True


def route_priority(route):
    name = route[0]
    if name in PRIORITY:
        return PRIORITY[name], 0
    if name == "SandBase DeepSeek V4.1 Flash":
        return 3, 1
    if name in NEW_ROUTE_NAMES:
        # All verified new free routes outrank legacy Groq.
        return 3, 2 + [r[0] for r in NEW_TEXT_ROUTES].index(name)
    return (4 if name.startswith("Groq ") else 5 if name == "SenseNova" else
            6 if name == "Vireonix" else 7, int("ALLAM" in name.upper()))


def provider_pace(name):
    """Share rate limits across model IDs on a single API key."""
    if name.startswith("AetherComputee "):
        return "AetherComputee", 0.0  # no local fixed RPM; upstream 429 controls cooldown
    if name.startswith("Vaaya "):
        return "Vaaya", 2.1
    if name.startswith("SandBase "):
        return "SandBase", 3.1
    if name.startswith("ModelScope "):
        return "ModelScope", 1.0
    if name.startswith("SilvR "):
        # No published RPM guarantee; use conservative local pacing.
        return "SilvR", 1.0
    return name, 0.25


def rate_limit_routes(name):
    """429 from a shared quota should not trigger another call on that quota."""
    if name.startswith(("Vaaya ", "SandBase ", "AetherComputee ")):
        provider, _ = provider_pace(name)
        return [r[0] for r in NEW_TEXT_ROUTES if provider_pace(r[0])[0] == provider]
    return [name]


def quota_description(name):
    if name.startswith("AetherComputee "):
        return "1.5M/добу + перенос; до 5M/добу (IST); 46.5M/міс.; фактичний ліміт API"
    if name.startswith("Vaaya "):
        return "200k ток./добу спільно (IST)"
    if name.startswith("SandBase "):
        return "200 зап./добу спільно (UTC)"
    if name.startswith("SilvR "):
        return "$3.50/добу спільно (Free)"
    if name.startswith("ModelScope "):
        return "Квота акаунта; перевірити"
    return None


# Limit the total penalty from unstable new free routes before legacy fallbacks.
NEW_TEXT_BUDGET_SIMPLE = 12.0
NEW_TEXT_BUDGET_NORMAL = 20.0


# One owner probe measured 9.7s / 12.9s / 17.3s respectively. Slow
# reserves should not time out just because an earlier route used the budget.
AETHER_RESERVE_TIMEOUTS = {
    'AetherComputee GLM 5.4': (12, 15),
    'AetherComputee MiMo 2.6 Flash': (15, 18),
    'AetherComputee GLM 5.3 Flash': (18, 20),
    'AetherComputee Claude Fable 5.2': (18, 20),
}


def route_wait_skip(name, simple, remaining):
    if name not in AETHER_RESERVE_TIMEOUTS:
        return None
    if simple:
        return 'повільний резерв: лише звичайні запити'
    if remaining < AETHER_RESERVE_TIMEOUTS[name][0]:
        return 'недостатньо часу для повільного резерву'
    return None


def live_text_timeout(name, simple, remaining):
    if name not in NEW_ROUTE_NAMES:
        return 20
    # Short chat answers should not wait 20 seconds for each unavailable route.
    ceiling = 6 if simple else AETHER_RESERVE_TIMEOUTS.get(name, (0,12))[1]
    return max(0.1, min(ceiling, remaining))
