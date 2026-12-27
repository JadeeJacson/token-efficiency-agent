"""CC uses one half-block cell for two pixels. No extra timer or model calls."""

from time import monotonic

from control.state import cache_rate

FACES = {
    "idle": ("CC", "111100100111", "待命"),
    "request": ("..", "000010010000", "请求"),
    "think": ("??", "111001010010", "思考"),
    "answer": (">>", "100010001010", "回答"),
    "tool": ("++", "010111010000", "执行"),
    "approve": ("!!", "010010000010", "确认"),
    "done": ("^^", "010101000000", "完成"),
    "error": ("xx", "101010101000", "异常"),
    "cancel": ("||", "010010010010", "取消"),
    "blink": ("--", "000000111000", "眨眼"),
    "nap": ("zz", "000000101010", "打盹"),
    "cache": ("**", "010111111010", "高命中"),
    "party": ("<3", "101111111010", "三连胜"),
}


class Companion:
    def __init__(self):
        self.wins = 0
        self.play()

    def play(self, effect=None):
        self.since = monotonic()
        self.effect = effect

    def finished(self, obs):
        if obs.phase != "完成":
            self.wins = 0
            self.play("cancel" if obs.cancelled or obs.phase == "已取消" else "error")
            return
        self.wins += 1
        rate = cache_rate(obs.last)
        self.play("party" if not self.wins % 3 else "cache" if rate is not None and rate >= 95 else "done")

    def frame(self, obs, busy, approval, now=None):
        age = max(0, (monotonic() if now is None else now) - self.since)
        animate = obs.settings.animation
        if approval is not None:
            state = "approve"
        elif busy:
            state = (
                "cancel"
                if obs.cancelled
                else "tool"
                if obs.phase.startswith("执行")
                else {"思考中": "think", "回答中": "answer"}.get(obs.phase, "request")
            )
        elif self.effect == "demo" and age < len(FACES):
            state = list(FACES)[int(age)]
        elif age < 4 and self.effect in FACES:
            state = self.effect
        elif animate and age >= 90:
            state = "nap"
        elif animate and age % 7 >= 6.55:
            state = "blink"
        else:
            state = "idle"
        return state, int(age * 2) % 2 if animate else 0


def sprite(palette, state, tick):
    pixels = [["panel"] * 20 for _ in range(16)]

    def box(left, current_top, width, height, color):
        for row in pixels[current_top : current_top + height]:
            row[left : left + width] = [color] * width

    tone = {
        "done": "good",
        "cache": "good",
        "error": "bad",
        "approve": "warn",
        "cancel": "muted",
        "nap": "muted",
        "party": "soft",
    }.get(state, "accent")
    box(9, 1, 2, 3, tone)
    box(8 + tick, 0, 3, 2, "ink" if tick else tone)
    box(5, 3, 10, 11, tone)
    box(3, 4, 14, 9, tone)
    box(4, 5, 12, 7, "bg")
    box(5, 14, 3, 2, tone)
    box(12, 14, 3, 2, tone)
    for index, column in enumerate((1, 17)):
        high = state == "party" or state == "tool" and tick == index
        box(column, 4 if high else 8, 2, 4, tone)
    for column in (6, 11):
        for index, bit in enumerate(FACES[state][1]):
            if bit == "1":
                box(column + index % 3, 7 + index // 3, 1, 1, tone)
    rows = []
    for top_row in range(0, 16, 2):
        rows.append(("", "      "))
        for top, bottom in zip(pixels[top_row], pixels[top_row + 1]):
            rows.append((f"{getattr(palette, top)} bg:{getattr(palette, bottom)}", "▀"))
        rows.append(("", "\n"))
    return rows
