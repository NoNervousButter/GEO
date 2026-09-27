"""Test-only seed helpers kept outside the runtime service module."""

import sqlite3
import uuid

from .model import build_snapshots, dumps, ts


def uid(prefix: str) -> str:
    """Readable IDs for test fixtures only; runtime IDs use UUIDv4."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


snapshots = build_snapshots


def seed_configuration(db: sqlite3.Connection) -> dict[str, str]:
    ids = {name: uid(name) for name in ("operator", "person", "org", "project", "relation", "scope")}
    now = ts()
    db.execute("INSERT INTO operators VALUES (?, ?, ?)", (ids["operator"], "开发者", now))
    db.execute(
        "INSERT INTO entities VALUES (?, 'PERSON', ?, ?, ?, ?, ?)",
        (ids["person"], "示例教师", "teacher-example", "架子鼓教学", now, now),
    )
    db.execute(
        "INSERT INTO entities VALUES (?, 'ORGANIZATION', ?, ?, ?, ?, ?)",
        (ids["org"], "示例琴行", "studio-example", None, now, now),
    )
    db.execute(
        "INSERT INTO projects VALUES (?, ?, ?, ?, 'CONFIRMED_WITH_ALIASES', ?, ?, ?)",
        (ids["project"], ids["operator"], ids["person"], "真实项目验证", now, now, now),
    )
    db.execute(
        "INSERT INTO entity_aliases VALUES (?, ?, ?, ?, 'CONFIRMED', ?, ?, ?)" ,
        (uid("alias"), ids["project"], ids["person"], "示例老师", ids["operator"], now, now),
    )
    db.execute(
        "INSERT INTO entity_relationships VALUES (?, ?, ?, ?, ?, ?, 'CONFIRMED', ?, ?)",
        (ids["relation"], ids["project"], ids["person"], ids["org"], "TEACHES_AT", "教师与琴行分别记录", now, now),
    )
    db.execute(
        """INSERT INTO monitor_scope_versions
           VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 'VERIFIED', ?, ?)""",
        (ids["scope"], ids["project"], "mock-provider", "mock-search-scope", "zh-CN", "CN",
         dumps({"signed_in": False}), dumps({"mode": "mock"}), now, now),
    )
    for ordinal, text in enumerate(("本地架子鼓老师推荐", "附近成人架子鼓课程"), start=1):
        question_id = f"question_{ordinal}"
        version_id = f"question_version_{ordinal}_1"
        db.execute("INSERT INTO questions VALUES (?, ?, 1, ?, ?)", (question_id, ids["project"], now, now))
        db.execute("INSERT INTO question_versions VALUES (?, ?, 1, ?, ?, ?)",
                   (version_id, question_id, text, ids["operator"], now))
    db.commit()
    return ids

__all__ = ["seed_configuration", "snapshots", "uid"]
