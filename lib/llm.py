"""
LLM calling layer for the deployed web app -- OpenRouter only (this app
runs on Vercel's own servers, which have normal outbound internet access,
unlike the sandboxed dev environment this code was originally built in
where OpenRouter's domain was blocked at the network level).

OPENROUTER_API_KEY is read from the environment (set in Vercel's Project
Settings -> Environment Variables) and never appears in this file or
anywhere in the repo -- that's deliberate: it means the key never has to
be shared with anyone helping write the code, only entered directly into
Vercel's own dashboard.
"""

import os
import json
from openai import OpenAI

MODEL = os.environ.get("MINDMAP_MODEL", "anthropic/claude-sonnet-5")
BASE_URL = "https://openrouter.ai/api/v1"

_client = None


def get_client():
    global _client
    if _client is None:
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError(
                "OPENROUTER_API_KEY is not set. Add it in Vercel -> Project Settings -> "
                "Environment Variables, then redeploy."
            )
        _client = OpenAI(base_url=BASE_URL, api_key=key)
    return _client


def complete(system_prompt, messages, use_web_search=False, max_retries=2):
    """
    messages: list of {"role": "user"|"assistant", "content": str}.
    Class A retry policy (§9.1 of the architecture doc): validate-and-retry
    with the actual error fed back to the model, bounded, rather than
    failing the whole request on one transient error.
    """
    client = get_client()
    model = MODEL + (":online" if use_web_search else "")
    last_error = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.chat.completions.create(
                model=model,
                max_tokens=4096,
                messages=[{"role": "system", "content": system_prompt}] + messages,
            )
            return resp.choices[0].message.content
        except Exception as e:
            last_error = e
            if attempt < max_retries:
                messages = messages + [{"role": "user", "content": f"(previous attempt failed: {e}. please retry.)"}]
                continue
    raise RuntimeError(f"LLM call failed after {max_retries + 1} attempts: {last_error}")


def complete_json(system_prompt, messages, use_web_search=False, max_retries=2):
    """Same as complete(), but parses the result as JSON, retrying on a parse failure too."""
    last_error = None
    for attempt in range(max_retries + 1):
        text = complete(system_prompt, messages, use_web_search=use_web_search, max_retries=max_retries)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            last_error = e
            if attempt < max_retries:
                messages = messages + [{"role": "user", "content": f"(your last reply wasn't valid JSON: {e}. reply with ONLY the JSON object.)"}]
                continue
    raise RuntimeError(f"Could not get valid JSON after {max_retries + 1} attempts: {last_error}")
