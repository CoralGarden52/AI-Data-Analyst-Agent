from __future__ import annotations

import re


class SQLValidator:
    FORBIDDEN = ("drop ", "delete ", "update ", "insert ", "truncate ", "alter ")

    def validate(self, sql: str) -> None:
        normalized = sql.strip().lower()
        if not (normalized.startswith("select") or normalized.startswith("with")):
            raise ValueError("Only SELECT statements are allowed.")

        for keyword in self.FORBIDDEN:
            if keyword in normalized:
                raise ValueError(f"Blocked high-risk SQL keyword: {keyword.strip()}")

        if not re.search(r"\blimit\s+\d+", normalized):
            raise ValueError("SQL must contain a LIMIT clause.")
