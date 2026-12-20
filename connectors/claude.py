"""One paid question to Claude: which models, what it may cost, and what to do with the answer."""

import json
import logging
from decimal import Decimal
from typing import Any

import anthropic
from anthropic.types.beta import BetaMessage
from pydantic import BaseModel, ValidationError

from contracts.models import Level
from contracts.ports import AgentFailed, Budget

log = logging.getLogger(__name__)


# The only models the factory may use. Nothing above Sonnet, by the owner's decision.
MODELS = {Level.CHEAP: "claude-haiku-5-5", Level.HIGH: "claude-sonnet-5-5"}
FALLBACK = "claude-sonnet-5"
MOST_OUTPUT = 32_000
LEAST_OUTPUT = 8_000  # with less room an answer would probably be cut off, and paid for nothing


def cost(model: str, tokens_in: int, tokens_out: int) -> Decimal:
    """In US dollars, from the prices per million tokens on platform.claude.com."""
    if "haiku" in model:
        prices = ("0.10", "0.50") if tokens_in <= 100_000 else ("0.50", "2.50")
    else:
        prices = ("2", "10")  # both Sonnets
    return (tokens_in * Decimal(prices[0]) + tokens_out * Decimal(prices[1])) / 1_000_000


def _schema(form: type[BaseModel]) -> str:
    return json.dumps(anthropic.transform_schema(form))


def _price_of(message: BetaMessage) -> Decimal:
    """Every attempt counts, also one that was declined before the fallback answered."""
    usage, total = message.usage, Decimal()
    attempts: list[Any] = [*usage.iterations] if usage.iterations else [usage]
    for one in attempts:
        model = str(getattr(one, "model", None) or message.model)
        total += cost(model, one.input_tokens, one.output_tokens)
    return total


def _explained(error: anthropic.APIStatusError) -> Exception:
    """Failures that another attempt can't fix get a message for the ticket."""
    match error:
        case anthropic.AuthenticationError():
            return AgentFailed("Claude doesn't accept the factory's key.")
        case anthropic.PermissionDeniedError():
            return AgentFailed("The factory's key may not use this Claude model.")
        case anthropic.BadRequestError() | anthropic.NotFoundError():
            log.error("claude refused the request: %s", error.message)
            return AgentFailed("Claude didn't accept the request. An admin should look.")
        case _:
            return RuntimeError(f"Claude isn't available now ({error.status_code})")


class Claude:
    def __init__(self, client: anthropic.AsyncAnthropic) -> None:
        self._client = client

    async def _room(
        self, level: Level, model: str, sent: list[str], budget: Budget
    ) -> tuple[int, Decimal]:
        """How long the answer may be so that the ticket stays in its budget, and the most this
        call can then cost. A token is at least one byte, so bytes are a safe upper bound."""
        tokens_in = sum(len(part.encode()) for part in sent) + 2_000
        attempts = 2 if level is Level.HIGH else 1  # the fallback can come on top
        left = await budget.left(level) / attempts
        fixed, per_token = cost(model, tokens_in, 0), cost(model, tokens_in, 1)
        room = min(MOST_OUTPUT, int((left - fixed) / (per_token - fixed)))
        if room < LEAST_OUTPUT:
            raise await budget.used_up(level)
        return room, attempts * cost(model, tokens_in, room)

    async def ask[T: BaseModel](
        self, level: Level, system: str, text: str, form: type[T], budget: Budget
    ) -> tuple[T, str]:
        model = MODELS[level]
        room, most = await self._room(level, model, [system, text, _schema(form)], budget)
        held = await budget.hold(level, most)
        message = None
        try:
            async with self._client.beta.messages.stream(
                model=model,
                max_tokens=room,
                system=system,
                messages=[{"role": "user", "content": text}],
                output_config={
                    "effort": "high",
                    "format": {"type": "json_schema", "schema": anthropic.transform_schema(form)},
                },
                # If Sonnet's safety checks decline, the API tries the previous Sonnet. The model is
                # named because the API's own choice could be a bigger one. Haiku has no fallback.
                betas=["server-side-fallback-2026-07-01"]
                if level is Level.HIGH
                else anthropic.omit,
                fallbacks=[{"model": FALLBACK}] if level is Level.HIGH else anthropic.omit,
            ) as stream:
                message = await stream.get_final_message()
        except anthropic.APIStatusError as error:
            if error.response.status_code >= 400:  # refused before any work, so it is free
                await budget.settle(held, Decimal())
            raise _explained(error) from error
        finally:
            # Without a message, such as after a lost connection, the held amount stays counted.
            if message is not None:
                await budget.settle(held, _price_of(message))
        log.info(
            "claude answered: model=%s stop=%s in=%s out=%s id=%s",
            message.model,
            message.stop_reason,
            message.usage.input_tokens,
            message.usage.output_tokens,
            message.id,
        )
        if message.stop_reason == "refusal":
            raise AgentFailed("Claude declined to work on this ticket.")
        if message.stop_reason == "max_tokens" and room < MOST_OUTPUT:
            raise await budget.used_up(level)
        if message.stop_reason != "end_turn":
            raise ValueError(f"the agent stopped early: {message.stop_reason}")
        # Checked here and not by the SDK, which would lose the usage of an answer it can't read.
        answers = [block.text for block in message.content if block.type == "text"]
        try:
            return form.model_validate_json(answers[-1] if answers else ""), str(message.model)
        except ValidationError:
            # Pydantic's own message would repeat ticket text in the logs.
            raise ValueError("the agent's answer didn't have the agreed form") from None
