"""robots.txt evaluation with `*` and `$` wildcards and longest-match precedence (RFC 9309).

The standard library's urllib.robotparser ignores wildcards, which several marketplaces rely on
(e.g. OLX `Disallow: */ajax/`), so it can't be trusted here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class _Rule:
    allow: bool
    pattern: str
    regex: re.Pattern = field(repr=False)


def _compile(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    return re.compile(regex + ("$" if anchored else ""))


class RobotsRules:
    def __init__(self, text: str, user_agent: str):
        self.rules = self._parse(text, user_agent.lower())

    @staticmethod
    def _parse(text: str, agent: str) -> list[_Rule]:
        groups: list[tuple[list[str], list[_Rule]]] = []
        agents: list[str] = []
        rules: list[_Rule] = []
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            name, value = (part.strip() for part in line.split(":", 1))
            name = name.lower()
            if name == "user-agent":
                if not last_was_agent and (agents or rules):
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
                last_was_agent = True
            elif name in ("allow", "disallow"):
                last_was_agent = False
                if value:  # an empty Disallow means "allow everything"
                    rules.append(_Rule(name == "allow", value, _compile(value)))
        if agents or rules:
            groups.append((agents, rules))

        # A group naming our product token wins over the `*` group.
        specific = [r for a, r in groups if any(x != "*" and x in agent for x in a)]
        if specific:
            return [rule for group in specific for rule in group]
        return [rule for a, r in groups if "*" in a for rule in r]

    def allowed(self, path_and_query: str) -> bool:
        best: _Rule | None = None
        for rule in self.rules:
            if rule.regex.match(path_and_query) and (
                best is None
                or len(rule.pattern) > len(best.pattern)
                or (len(rule.pattern) == len(best.pattern) and rule.allow)
            ):
                best = rule
        return best is None or best.allow
