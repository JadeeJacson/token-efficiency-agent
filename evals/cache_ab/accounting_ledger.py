"""Host-side, offline-first unified accounting. No provider credentials or network client.

A caller supplies a trusted transport returning a buffered HTTP response. Do not
expose the transport or the ledger file to contestants. Live streaming transport,
network wiring and provider tariff verification are separate acceptance gates.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import os
from threading import RLock
from time import monotonic

SYSTEMS = ("tea", "pi", "dsh", "mcode")
MAX_RESPONSE = 8 * 1024 * 1024


class Stopped(RuntimeError):
    """Fail closed: a caller must not retry an uncertain provider request."""


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid token count")
    return value


def money(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid tariff") from None
    if not result.is_finite() or result < 0:
        raise ValueError("invalid tariff")
    return result


@dataclass(frozen=True)
class Pricing:
    """Currency per million tokens; supplied and verified by operator."""

    input: Decimal
    cached: Decimal
    output: Decimal

    def __post_init__(self):
        for key in ("input", "cached", "output"):
            object.__setattr__(self, key, money(getattr(self, key)))

    def charge(self, input_tokens, cached, output_tokens):
        return (
            (input_tokens - cached) * self.input + cached * self.cached + output_tokens * self.output
        ) / Decimal(1000000)


@dataclass(frozen=True)
class Caps:
    requests: int
    tokens: int
    amount: Decimal
    max_input: int
    max_output: int

    def __post_init__(self):
        for key in ("requests", "tokens", "max_input", "max_output"):
            if count(getattr(self, key)) == 0:
                raise ValueError("zero budget")
        object.__setattr__(self, "amount", money(self.amount))


def usage(data):
    current_usage = data.get("usage")
    if not isinstance(current_usage, dict):
        raise ValueError("missing usage")
    inp, out, total = (
        count(current_usage.get(key)) for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    )
    details = current_usage.get("prompt_tokens_details")
    if not isinstance(details, dict):
        raise ValueError("missing cached token accounting")
    cached = count(details.get("cached_tokens"))
    if inp == 0 or cached > inp or inp + out != total:
        raise ValueError("inconsistent usage")
    return dict(input=inp, cached=cached, output=out, total=total)


def parse_response(body: bytes, streaming: bool):
    if len(body) > MAX_RESPONSE:
        raise ValueError("response limit")
    if not streaming:
        row = json.loads(body)
        if not isinstance(row, dict) or "error" in row:
            raise ValueError("invalid provider response")
        choices = row.get("choices", [])
        if not isinstance(choices, list) or not any(choice.get("finish_reason") for choice in choices):
            raise ValueError("missing completion boundary")
        return row["model"], usage(row)
    model = None
    terminal_usage = None
    finished = False
    done = False
    # SSE supports multiple data lines per event; ignore comments and fields.
    content = body.decode("utf8").replace("\r\n", "\n")
    if not content.endswith("\n\n"):
        raise ValueError("incomplete SSE framing")
    for event in content.split("\n\n"):
        parts = [line[5:].lstrip(" ") for line in event.splitlines() if line.startswith("data:")]
        if not parts:
            continue
        item = "\n".join(parts)
        if done:
            raise ValueError("SSE after done")
        if item == "[DONE]":
            done = True
            continue
        row = json.loads(item)
        if not isinstance(row, dict) or "error" in row:
            raise ValueError("invalid SSE item")
        current = row.get("model")
        if not isinstance(current, str) or (model is not None and model != current):
            raise ValueError("inconsistent SSE model")
        model = current
        if terminal_usage is not None:
            raise ValueError("SSE after terminal usage")
        if any(choice.get("finish_reason") for choice in row.get("choices", [])):
            finished = True
        if row.get("usage") is not None:
            if not finished or row.get("choices") != []:
                raise ValueError("nonterminal SSE usage")
            terminal_usage = usage(row)
    if not done or not finished or terminal_usage is None:
        raise ValueError("incomplete SSE/usage")
    return model, terminal_usage


def classify(request):
    messages = request.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("invalid messages")
    if not request.get("tools"):
        first = messages[0]
        if isinstance(first, dict):
            if len(messages) == 1 and first.get("content") == "ping":
                return "provider_ping"
            if "Create a concise title" in str(first.get("content", "")):
                return "session_title"
    return "task"


def input_reservation(req, maximum):
    """Conservative bookkeeping only. A byte proxy is never measured usage."""
    raw = len(json.dumps(req, ensure_ascii=False, separators=(",", ":")).encode())
    overhead = 2048 + 64 * (len(req["messages"]) + len(req.get("tools") or []))
    return min(maximum, max(128000, raw + overhead)), raw


class Ledger:
    """One new file / one owner / one run. Existing files cannot be reopened as
    fresh runs. Unknown/pending records deliberately require external audit.
    Shared by every CLI adapter; identity is assigned by host, not request.
    """

    def __init__(self, path: Path, model: str, caps: Caps, prices: Pricing, *, clamp_output=False):
        if not isinstance(model, str) or not model or len(model) > 128:
            raise ValueError("invalid operator model")
        self.model, self.caps, self.prices = model, caps, prices
        self.clamp_output = clamp_output
        self.lock = RLock()
        self.stopped = False
        self.requests = self.tokens = 0
        self.amount = Decimal(0)
        self.file = Path(path).open("x", encoding="utf8", newline="\n")
        self.write(
            dict(
                event="header",
                schema=1,
                model_hash=self.model_hash(model),
                caps=dict(
                    requests=caps.requests,
                    tokens=caps.tokens,
                    amount=str(caps.amount),
                    max_input=caps.max_input,
                    max_output=caps.max_output,
                ),
                prices={key: str(getattr(prices, key)) for key in ("input", "cached", "output")},
                clamp_output=clamp_output,
            )
        )

    @staticmethod
    def model_hash(model):
        return hashlib.sha256(model.encode("utf8")).hexdigest()

    def write(self, row):
        try:
            self.file.write(json.dumps(row, separators=(",", ":"), ensure_ascii=True) + "\n")
            self.file.flush()
            os.fsync(self.file.fileno())
        except Exception:
            self.stopped = True
            raise Stopped("ledger persistence failure; audit before resuming") from None

    def close(self):
        with self.lock:
            self.file.close()
            self.stopped = True

    def handle(self, system, request, transport):
        """One request. Returns unchanged provider body only on proper accounting.
        Transport is a HOST-owned callable, never derived from JSON. No retry.
        """
        with self.lock:
            if self.stopped:
                raise Stopped("run already stopped")
            if system not in SYSTEMS or not isinstance(request, dict):
                raise ValueError("invalid host identity or request")
            if request.get("model") != self.model:
                self.stopped = True
                self.write(dict(event="stop", reason="requested_model_mismatch"))
                raise Stopped("requested model mismatch")
            req = dict(request)
            cap = self.caps
            if type(req.get("n", 1)) is not int or req.get("n", 1) != 1:
                raise ValueError("unsupported completion bound")
            bound_keys = [field for field in ("max_tokens", "max_completion_tokens") if field in req]
            if len(bound_keys) > 1:
                raise ValueError("unsupported completion bound")
            key = bound_keys[0] if bound_keys else "max_tokens"
            requested_output = count(req.get(key, cap.max_output))
            if not requested_output or (requested_output > cap.max_output and not self.clamp_output):
                raise ValueError("invalid output cap")
            out = min(requested_output, cap.max_output)
            req[key] = out
            stream = req.get("stream", False)
            if type(stream) is not bool:
                raise ValueError("invalid streaming flag")
            if stream:
                req["stream_options"] = {"include_usage": True}
            kind = classify(req)
            reserved_input, raw_bytes = input_reservation(req, cap.max_input)
            reserve_tokens = reserved_input + out
            reserve = self.prices.charge(
                reserved_input, reserved_input if self.prices.cached > self.prices.input else 0, out
            )
            blocked = [
                field
                for field, test in (
                    ("requests", self.requests + 1 > cap.requests),
                    ("tokens", self.tokens + reserve_tokens > cap.tokens),
                    ("cost", self.amount + reserve > cap.amount),
                )
                if test
            ]
            if blocked:
                self.stopped = True
                self.write(
                    dict(
                        event="stop",
                        reason="budget",
                        limits=blocked,
                        request_bytes=raw_bytes,
                        reserved_input=reserved_input,
                        reserved_tokens=reserve_tokens,
                        reserved_amount=str(reserve),
                    )
                )
                raise Stopped("budget reservation exceeds remaining cap")
            seq = self.requests + 1
            self.write(
                dict(
                    event="pending",
                    seq=seq,
                    system=system,
                    kind=kind,
                    streaming=stream,
                    output_key=key,
                    requested_output=requested_output,
                    effective_output=out,
                    request_bytes=raw_bytes,
                    reserved_input=reserved_input,
                    reserved_tokens=reserve_tokens,
                    reserved_amount=str(reserve),
                )
            )
            self.requests += 1
            start = monotonic()
            try:
                response = transport(req)
                if not isinstance(response, bytes):
                    raise ValueError("invalid transport response")
                model, tokens = parse_response(response, stream)
                if model != self.model:
                    raise ValueError("model mismatch")
                charge = self.prices.charge(tokens["input"], tokens["cached"], tokens["output"])
            except Exception:
                # No exception text, body, keys or prompts written to ledger.
                self.stopped = True
                self.write(dict(event="unknown", seq=seq, reason="provider_response_unverified"))
                raise Stopped("provider response unverified; audit before resuming") from None
            self.amount += charge
            self.tokens += tokens["total"]
            exceeded = (
                tokens["input"] > reserved_input
                or tokens["output"] > out
                or tokens["total"] > reserve_tokens
                or charge > reserve
            )
            self.write(
                dict(
                    event="settled",
                    seq=seq,
                    usage=tokens,
                    amount=str(charge),
                    returned_model_hash=self.model_hash(model),
                    ms=round((monotonic() - start) * 1000, 3),
                    exceeded=exceeded,
                )
            )
            if exceeded:
                self.stopped = True
                self.write(dict(event="stop", reason="reservation_exceeded"))
                raise Stopped("provider exceeded configured reservation")
            return response
