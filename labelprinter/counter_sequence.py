from __future__ import annotations

import re
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class CounterSequence:
    mode: str = "number"
    start: str = "1"
    step: int = 1
    descending: bool = False

    @classmethod
    def from_dict(cls, value: object) -> CounterSequence:
        if not isinstance(value, dict) or value.keys() - {"mode", "start", "step", "descending"}:
            raise ValueError("计数器设置无效")
        mode = value.get("mode", "number")
        start = value.get("start", "A" if mode == "letters" else "1")
        step = value.get("step", 1)
        descending = value.get("descending", False)
        if not isinstance(start, str) or not isinstance(descending, bool):
            raise ValueError("计数器设置无效")
        if type(step) is not int or not 1 <= step <= 9999:
            raise ValueError("计数器步长须为 1 到 9999 的整数")
        start = start.strip()
        if mode == "number":
            if re.fullmatch(r"-?[0-9]{1,12}", start) is None:
                raise ValueError("数字计数器起始值须为整数，最多 12 位数字")
        elif mode == "letters":
            if re.fullmatch(r"(?:[A-Z]{1,6}|[a-z]{1,6})", start) is None:
                raise ValueError("字母计数器起始值须为 1 至 6 个同大小写的英文字母")
        else:
            raise ValueError("未知计数器类型")
        return cls(mode=mode, start=start, step=step, descending=descending)

    def to_dict(self) -> dict:
        return asdict(self)

    def value_at(self, index: int) -> str:
        offset = index * (-self.step if self.descending else self.step)
        if self.mode == "number":
            value = int(self.start) + offset
            digits = self.start.lstrip("-")
            width = len(digits) if digits.startswith("0") else 1
            return ("-" if value < 0 else "") + str(abs(value)).zfill(width)

        base = ord("a" if self.start.islower() else "A")
        value = 0
        for letter in self.start:
            value = value * 26 + ord(letter) - base + 1
        value += offset
        if value < 1:
            raise ValueError("字母倒序已超出 A，请调整起始值、步长或份数")
        letters = []
        while value:
            value, digit = divmod(value - 1, 26)
            letters.append(chr(base + digit))
        return "".join(reversed(letters))
