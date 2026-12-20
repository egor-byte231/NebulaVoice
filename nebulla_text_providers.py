"""Free-only text routes; credentials and user-traffic permission are explicit."""
import os

VAAYA_URL = "https://vaaya.ai/api/llm/v1/chat/completions"
SANDBASE_URL = "https://api.sandbase.ai/v1/chat/completions"
MODELSCOPE_URL = "https://api-inference.modelscope.ai/v1/chat/completions"

NEW_TEXT_ROUTES = [
    ("SandBase GLM 5.3 Flash", "SANDBASE_API_KEY", SANDBASE_URL, "z-ai/glm-5.3-flash:free"),
    ("ModelScope DeepSeek V4 Pro", "MODELSCOPE_API_KEY", MODELSCOPE_URL, "deepseek-ai/DeepSeek-V4-Pro"),
    ("Vaaya DeepSeek V4 Flash", "VAAYA_API_KEY", VAAYA_URL, "deepseek/deepseek-v4-flash:free"),
    ("Vaaya Gemma 4 26B", "VAAYA_API_KEY", VAAYA_URL, "google/gemma-4-26b-a4b-it:free"),
    ("Vaaya GPT-OSS 120B", "VAAYA_API_KEY", VAAYA_URL, "openai/gpt-oss-120b:free"),
    ("Vaaya GPT-OSS 20B", "VAAYA_API_KEY", VAAYA_URL, "openai/gpt-oss-20b:free"),
]
NEW_ROUTE_NAMES = frozenset(route[0] for route in NEW_TEXT_ROUTES)
PRIORITY = {route[0]: i for i, route in enumerate(NEW_TEXT_ROUTES[:3])}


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
    return key or None, url, model


def user_traffic_allowed(name, env=None):
    env = os.environ if env is None else env
    if name.startswith("ModelScope "):
        return env.get("MODELSCOPE_USER_TRAFFIC") == "1"
    return True


def route_priority(route):
    name = route[0]
    if name in PRIORITY:
        return PRIORITY[name], 0
    return (3 if name.startswith("Groq ") else 4 if name == "SenseNova" else
            5 if name == "Vireonix" else 6, int("ALLAM" in name.upper()))


def provider_pace(name):
    """Share rate limits across model IDs on a single API key."""
    if name.startswith("Vaaya "):
        return "Vaaya", 2.1
    if name.startswith("SandBase "):
        return "SandBase", 3.1
    if name.startswith("ModelScope "):
        return "ModelScope", 1.0
    return name, 0.25


def rate_limit_routes(name):
    """429 from a shared quota should not trigger another call on that quota."""
    if name.startswith(("Vaaya ", "SandBase ")):
        provider, _ = provider_pace(name)
        return [r[0] for r in NEW_TEXT_ROUTES if provider_pace(r[0])[0] == provider]
    return [name]


def quota_description(name):
    if name.startswith("Vaaya "):
        return "200k ток./добу спільно (IST)"
    if name.startswith("SandBase "):
        return "200 зап./добу спільно (UTC)"
    if name.startswith("ModelScope "):
        return "Квота акаунта; перевірити"
    return None
