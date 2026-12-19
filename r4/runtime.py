"""Only the frozen transfer route and the timed cache control differ from R3."""
from evals.pilot.cases import dump
from evals.scale.budget import ScaleClient
from evals.scale.r3 import R3Pilot, decide


def scan():
    """Counterfactual only. No simulated usage is passed to a model or a ledger."""
    for size in (8192, 32768):
        for hit in (0, .5, .9, .99, 1):
            for n in (1, 3, 6, 10, 16):
                usage = dict(prompt_tokens=size,
                             prompt_tokens_details={"cached_tokens": round(hit * size)})
                yield dict(size=size, hit=hit, **decide(
                    usage, dict(input=.8, cached=.1, output=2.7), n, 3))


class Client(ScaleClient):
    def call(self, role, messages, schema):
        # Reuse ScaleClient's actual live preflight. Capture the same size even on a block.
        if self.profiles:
            import secrets
            if not hasattr(self, "prefix_id"):
                self.prefix_id = secrets.token_hex(12)
            first = dict(messages[0], content=f"会话 {self.prefix_id}\n" + messages[0]["content"])
            request = dump([[first, *messages[1:]], schema])
            upper = len(request.encode()) + 512 + 16 * (len(messages) + len(schema))
            self.peak_reservation = max(getattr(self, "peak_reservation", 0),
                                        upper + self.max_tokens + self.quota.args.headroom)
        return super().call(role, messages, schema)


class Pilot(R3Pilot):
    def _build_messages(self):
        if self.arm == "late" and self.prepared and self.decision is None:
            if sum(c["role"] == "main" for c in self.model.calls) >= 2:
                self.decision = dict(action="summarize", reason="fixed_after_two")
                self.model.cache_choice = self.decision
                self._meta(event="cache_decision", **self.decision)
                self.fixed_context = self.summarize_observations(self.data["history_blocks"])
        return super()._build_messages()

    def render(self, path):
        if self.arm != "adaptive":
            return super().render(path)
        rule = self.model.route[self.point]
        size = self.model.counter(self.files[path])
        mode = "full" if size <= rule["limit"] else rule["mode"]
        self.hits["delivery_" + mode] += 1
        self._meta(event="delivery_choice", mode=mode, size=size)
        # Render once with the fixed policy. Do not replace the adaptive tool schema.
        self.arm = mode
        try:
            return super().render(path)
        finally:
            self.arm = "adaptive"
