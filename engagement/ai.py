import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings


class AIConfigurationError(Exception):
    pass


class AIProviderError(Exception):
    pass


def complete_chat(system_prompt, user_prompt):
    endpoint = getattr(settings, "PLAYTRACE_AI_API_URL", "")
    api_key = getattr(settings, "PLAYTRACE_AI_API_KEY", "")
    model = getattr(settings, "PLAYTRACE_AI_MODEL", "")
    if not endpoint or not api_key or not model:
        raise AIConfigurationError(
            "AI assistance is not configured. Ask an administrator to configure a provider."
        )

    payload = json.dumps({
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }).encode("utf-8")
    request = Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise AIProviderError(f"The configured AI provider returned HTTP {exc.code}.") from exc
    except URLError as exc:
        raise AIProviderError("The configured AI provider could not be reached.") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AIProviderError("The configured AI provider returned an invalid response.") from exc

    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIProviderError("The configured AI provider returned an unsupported response.") from exc
    if not isinstance(content, str) or not content.strip():
        raise AIProviderError("The configured AI provider returned an empty response.")
    return content.strip()
