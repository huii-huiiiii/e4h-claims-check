"""The only place that talks to Claude.

- The key comes from E4H_ANTHROPIC_API_KEY in .env (not ANTHROPIC_API_KEY, so it
  can never take over Claude Code's own login). It's never printed or logged.
- Every response is cached on disk, keyed by model + prompt + output schema, so
  re-running costs nothing and the app works offline once a document has been read.
- Every real call is logged with its token counts and cost.
- API failures come out as one AIUnavailable error with a plain message, so the
  app can say what went wrong instead of crashing.
"""

import csv
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import anthropic
from dotenv import dotenv_values

PROJECT_DIR = Path(__file__).resolve().parents[3]
CACHE_DIR = PROJECT_DIR / "outputs" / "ai_cache"
USAGE_LOG = PROJECT_DIR / "outputs" / "ai_usage.csv"

MODEL = "claude-sonnet-5-5"

# Warnings, not hard limits - a person decides whether to go ahead.
SPEND_WARNING = 5.00          # $ logged in total ($40 of credit for this exercise)
DOCUMENT_COST_WARNING = 0.10  # $ for a single document - ours cost about 1 cent each

# $ per million tokens (input, output), from Anthropic's price list, Nov 2026.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


class AIUnavailable(Exception):
    """Claude couldn't be reached or didn't give a usable answer."""


@dataclass
class AIResult:
    output: object          # the parsed, validated output object
    model: str
    from_cache: bool
    input_tokens: int
    output_tokens: int
    cost: float             # $; 0 when it came from the cache


def api_key():
    key = dotenv_values(PROJECT_DIR / ".env").get("E4H_ANTHROPIC_API_KEY")
    key = key or os.environ.get("E4H_ANTHROPIC_API_KEY")
    if not key or "your-key-here" in key:
        raise AIUnavailable("No API key. Put E4H_ANTHROPIC_API_KEY in .env (see .env.example).")
    return key


def cost_of(model, input_tokens, output_tokens):
    input_price, output_price = PRICES.get(model, (0.0, 0.0))
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


def cache_key(model, system, user, output_format):
    # Any change to the prompt, the model or the output form means a fresh call.
    schema = json.dumps(output_format.model_json_schema(), sort_keys=True)
    text = "\n---\n".join([model, system, user, schema])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def log_usage(purpose, model, input_tokens, output_tokens, cost):
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    is_new = not USAGE_LOG.exists()
    with USAGE_LOG.open("a", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        if is_new:
            writer.writerow(["time", "purpose", "model", "input_tokens", "output_tokens", "cost_usd"])
        writer.writerow([datetime.now().isoformat(timespec="seconds"), purpose, model,
                         input_tokens, output_tokens, f"{cost:.5f}"])


def total_spend():
    """Everything logged so far, in $."""
    if not USAGE_LOG.exists():
        return 0.0
    with USAGE_LOG.open(encoding="utf-8") as file:
        return sum(float(row["cost_usd"]) for row in csv.DictReader(file))


def estimated_cost(text, model=MODEL):
    """Rough cost of sending this much text: about 4 characters per token, plus the
    reader's instructions and answer. Only used to warn before a big document."""
    input_tokens = len(text) / 4 + 2500
    output_tokens = 1000
    return cost_of(model, input_tokens, output_tokens)


def saved_answer(cached_file, output_format):
    saved = json.loads(cached_file.read_text(encoding="utf-8"))
    output = output_format.model_validate(saved["output"])
    return AIResult(output, saved["model"], True, saved["input_tokens"], saved["output_tokens"], 0.0)


def save_answer(cached_file, purpose, response):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached_file.write_text(json.dumps({
        "purpose": purpose,
        "model": response.model,
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
        "output": response.parsed_output.model_dump(mode="json"),
    }, indent=2), encoding="utf-8")


def ask(system, user, output_format, model):
    """The API call itself. Every failure comes out as AIUnavailable."""
    client = anthropic.Anthropic(api_key=api_key(), timeout=120.0, max_retries=2)
    try:
        response = client.beta.messages.parse(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=output_format,
            # If the model declines, the API retries on a fallback model itself.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    # "from error" keeps the original error attached, for anyone debugging.
    except anthropic.AuthenticationError as error:
        raise AIUnavailable("The API key was rejected. Check E4H_ANTHROPIC_API_KEY in .env.") from error
    except anthropic.RateLimitError as error:
        raise AIUnavailable("Rate limited by the API. Wait a minute and try again.") from error
    except anthropic.APIConnectionError as error:
        raise AIUnavailable("Couldn't reach the API. Check the internet connection.") from error
    except anthropic.APIStatusError as error:
        raise AIUnavailable(f"The API returned an error ({error.status_code}).") from error
    except ValueError as error:
        # The SDK validates the answer against our form; a mismatch lands here.
        raise AIUnavailable("Claude's answer didn't match the expected form.") from error

    if response.stop_reason == "refusal":
        raise AIUnavailable("Claude declined to answer this request.")
    if response.stop_reason == "max_tokens":
        raise AIUnavailable("Claude's answer was cut off (too long).")
    if response.parsed_output is None:
        raise AIUnavailable("Claude's answer didn't match the expected form.")
    return response


def call_claude(system, user, output_format, purpose, model=MODEL):
    """Ask Claude, get back an instance of output_format (a pydantic model).

    Structured outputs constrain the reply to output_format's schema, so we get
    a validated object rather than free text to parse. A saved answer is used
    when there is one.
    """
    cached_file = CACHE_DIR / f"{cache_key(model, system, user, output_format)}.json"
    if cached_file.exists():
        return saved_answer(cached_file, output_format)

    response = ask(system, user, output_format, model)

    usage = response.usage
    cost = cost_of(response.model, usage.input_tokens, usage.output_tokens)
    log_usage(purpose, response.model, usage.input_tokens, usage.output_tokens, cost)
    save_answer(cached_file, purpose, response)

    return AIResult(response.parsed_output, response.model, False,
                    usage.input_tokens, usage.output_tokens, cost)
