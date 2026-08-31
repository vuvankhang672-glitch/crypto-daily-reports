"""Phase 2 mechanical classification for the Phase 1 inventory.

The scanner reads files selected from the inventory registry and records only
observable routing metadata. It does not perform semantic analysis, create
concepts, infer algorithms, judge effectiveness, or modify raw files.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REGISTRY_ROOT = Path(__file__).resolve().parent.parent
CORPUS_ROOT = REGISTRY_ROOT.parent
DATABASE_PATH = REGISTRY_ROOT / "research.db"

ALLOWED_ARTIFACT_TYPES = {
    "indicator",
    "strategy",
    "library",
    "alert_system",
    "example",
    "dataset",
    "tool",
    "documentation",
    "unknown",
}
ALLOWED_SCOPES = {"single_symbol", "multi_symbol", "multi_timeframe", "unknown"}

EXTENSION_LANGUAGE = {
    ".pine": "pine",
    ".pinescript": "pine",
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".json": "json",
    ".jsonc": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".rst": "markdown",
    ".sql": "sql",
    ".sh": "shell",
    ".bat": "shell",
    ".html": "html",
    ".css": "css",
}

TAG_PATTERNS = {
    "moving_average": r"\b(?:moving\s+average|ta\.(?:ema|sma|wma)|ema|sma|wma)\b",
    "ema": r"\b(?:ta\.)?ema\b",
    "sma": r"\b(?:ta\.)?sma\b",
    "wma": r"\b(?:ta\.)?wma\b",
    "rsi": r"\b(?:ta\.)?rsi\b|\bRSI\b",
    "macd": r"\b(?:ta\.)?macd\b|\bMACD\b",
    "stochastic": r"\b(?:ta\.)?stoch(?:astic)?\b|\bStochRSI\b",
    "adx": r"\b(?:ta\.)?adx\b|\bADX\b",
    "atr": r"\b(?:ta\.)?atr\b|\bATR\b",
    "bollinger_bands": r"\bbollinger\b|\b(?:upper|lower)BB\b|\bBB\b",
    "keltner_channels": r"\bkeltner\b|\bKeltner\b|\bKC\b",
    "vwap": r"\bvwap\b|\bVWAP\b",
    "volume_profile": r"\bvolume\s+profile\b|\bVolumeProfile\b|\bVPVR\b",
    "volume_delta": r"\bvolume\s+delta\b|\bdelta\s+volume\b|\bCVD\b",
    "obv": r"\b(?:ta\.)?obv\b|\bOBV\b",
    "money_flow": r"\bmoney\s+flow\b|\bMFI\b|\bCMF\b",
    "support_resistance": r"support.?resistance|\bS/R\b",
    "swing": r"\bswing\b|swing_high|swing_low",
    "pivot": r"\bpivot\b|pivot_high|pivot_low",
    "fibonacci": r"\bfib(?:onacci)?\b",
    "trendline": r"trend.?line",
    "candlestick": r"candle|candlestick|heikin.?ashi",
    "market_regime": r"market.?regime|regime",
    "position_sizing": r"position.?siz|qty|quantity",
    "stop_loss": r"stop.?loss|\bSL\b",
    "take_profit": r"take.?profit|\bTP\b",
    "trailing_stop": r"trailing.?stop|trail",
    "alerts": r"alertcondition|alert\s*\(",
    "backtest": r"backtest|strategy\.\s*(?:entry|exit|close|order)",
    "multi_timeframe": r"request\.security|request\.security_lower_tf|timeframe\s*\(",
    "multi_symbol": r"(?:input\.symbol|ticker\s*=|ticker\.new|symbol\s*=)",
    "arrays": r"array\.(?:new|push|pop|get|set|size|shift|unshift)",
    "tables": r"table\.new|table\.cell",
    "labels": r"label\.new|label\.set",
    "plots": r"plot\s*\(|plotshape\s*\(|plotchar\s*\(",
}

DOMAIN_TAGS = {
    "trend": {"moving_average", "ema", "sma", "wma", "trendline"},
    "momentum": {"rsi", "macd", "stochastic", "adx"},
    "oscillator": {"rsi", "macd", "stochastic", "adx", "obv", "money_flow"},
    "volatility": {"atr", "bollinger_bands", "keltner_channels"},
    "volume": {"volume_profile", "volume_delta", "obv", "money_flow"},
    "market_structure": {"support_resistance", "swing", "pivot", "fibonacci", "trendline"},
    "statistics": {"backtest"},
    "cycles": {"market_regime"},
    "filters": {"bollinger_bands", "keltner_channels", "atr"},
    "risk": {"position_sizing", "stop_loss", "take_profit", "trailing_stop"},
    "execution": {"backtest", "alerts", "stop_loss", "take_profit"},
}

RISK_PATTERNS = {
    "request.security() detected": r"request\.security\s*\(",
    "request.security_lower_tf() detected": r"request\.security_lower_tf\s*\(",
    "lookahead-related argument detected": r"lookahead\s*=|barmerge\.lookahead",
    "barmerge-related argument detected": r"barmerge\.",
    "realtime/bar-state dependency detected": r"barstate\.|timenow\b",
    "external symbol dependency detected": r"(?:input\.symbol|ticker\.(?:new|heikinashi|modify))",
    "external timeframe dependency detected": r"request\.security|request\.security_lower_tf|timeframe\s*=",
    "strategy order logic detected": r"strategy\.(?:entry|exit|order|close|close_all)\s*\(",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def first_match_locator(pattern: str, text: str, relative_path: str) -> str:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return relative_path
    line = text.count("\n", 0, match.start()) + 1
    return f"{relative_path}:L{line}"


def classify_pine(text: str) -> dict[str, Any]:
    version_match = re.search(r"//@version\s*=\s*(\d+)", text, re.IGNORECASE)
    pine_version = f"v{version_match.group(1)}" if version_match else "unknown"

    declarations = []
    if re.search(r"\b(?:indicator|study)\s*\(", text):
        declarations.append("indicator")
    if re.search(r"\bstrategy\s*\(", text):
        declarations.append("strategy")
    if re.search(r"\blibrary\s*\(", text):
        declarations.append("library")

    tags = sorted(
        tag for tag, pattern in TAG_PATTERNS.items()
        if re.search(pattern, text, re.IGNORECASE)
    )
    domains = sorted(
        domain for domain, domain_tags in DOMAIN_TAGS.items()
        if domain_tags.intersection(tags)
    )
    risk_observations = sorted(
        label for label, pattern in RISK_PATTERNS.items()
        if re.search(pattern, text, re.IGNORECASE)
    )

    has_symbol_dependency = any(
        label in risk_observations
        for label in (
            "external symbol dependency detected",
        )
    )
    has_timeframe_dependency = any(
        label in risk_observations
        for label in (
            "request.security() detected",
            "request.security_lower_tf() detected",
            "external timeframe dependency detected",
        )
    )
    if has_symbol_dependency:
        scope = "multi_symbol"
    elif has_timeframe_dependency:
        scope = "multi_timeframe"
    else:
        scope = "unknown"

    if len(declarations) == 1:
        artifact_type = declarations[0]
        classification_status = "candidate"
    elif declarations:
        artifact_type = "unknown"
        classification_status = "candidate"
    else:
        artifact_type = "unknown"
        classification_status = "candidate"

    return {
        "pine_version": pine_version,
        "artifact_type": artifact_type,
        "artifact_type_candidates": declarations,
        "domains": domains,
        "basic_tags": tags,
        "scope": scope,
        "observable_risk": risk_observations,
        "risk_status": "requires_review" if risk_observations else "none_observed",
        "classification_status": classification_status,
    }


def classify_non_pine(relative_path: str, extension: str, language: str) -> dict[str, Any]:
    path_lower = relative_path.lower()
    name_lower = Path(relative_path).name.lower()
    if extension in {".md", ".rst"} or name_lower.startswith(("readme", "license")):
        artifact_type = "documentation"
    elif extension in {".csv", ".json", ".jsonc"} and any(
        marker in path_lower for marker in ("data", "dataset", "result", "output")
    ):
        artifact_type = "dataset"
    elif any(marker in path_lower for marker in ("backtest", "validate", "scraper", "scanner")):
        artifact_type = "tool"
    else:
        artifact_type = "unknown"

    return {
        "pine_version": "unknown",
        "artifact_type": artifact_type,
        "artifact_type_candidates": [artifact_type] if artifact_type != "unknown" else [],
        "domains": [],
        "basic_tags": [],
        "scope": "unknown",
        "observable_risk": [],
        "risk_status": "none_observed",
        "classification_status": "candidate",
    }


def ensure_columns(connection: sqlite3.Connection) -> None:
    existing = {
        row[1] for row in connection.execute("PRAGMA table_info(files)").fetchall()
    }
    columns = {
        "pine_version": "TEXT NOT NULL DEFAULT 'unknown'",
        "artifact_type": "TEXT NOT NULL DEFAULT 'unknown'",
        "artifact_type_candidates": "TEXT NOT NULL DEFAULT '[]'",
        "domains": "TEXT NOT NULL DEFAULT '[]'",
        "basic_tags": "TEXT NOT NULL DEFAULT '[]'",
        "scope": "TEXT NOT NULL DEFAULT 'unknown'",
        "observable_risk": "TEXT NOT NULL DEFAULT '[]'",
        "risk_status": "TEXT NOT NULL DEFAULT 'none_observed'",
        "classification_status": "TEXT NOT NULL DEFAULT 'candidate'",
        "classification_method": "TEXT NOT NULL DEFAULT 'deterministic_rule'",
        "classified_at": "TEXT",
    }
    for name, definition in columns.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE files ADD COLUMN {name} {definition}")

    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS artifacts (
            artifact_id INTEGER PRIMARY KEY,
            file_id INTEGER NOT NULL REFERENCES files(file_id),
            name TEXT NOT NULL,
            artifact_type TEXT NOT NULL,
            language TEXT,
            version TEXT,
            scope TEXT NOT NULL,
            status TEXT NOT NULL,
            locator TEXT NOT NULL,
            method TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (file_id, artifact_type, locator)
        );

        CREATE TABLE IF NOT EXISTS observations (
            observation_id INTEGER PRIMARY KEY,
            file_id INTEGER NOT NULL REFERENCES files(file_id),
            source_file_id INTEGER NOT NULL REFERENCES files(file_id),
            source_snapshot_id INTEGER NOT NULL REFERENCES source_snapshots(snapshot_id),
            relative_path TEXT NOT NULL,
            kind TEXT NOT NULL,
            value TEXT NOT NULL,
            locator TEXT NOT NULL,
            content_hash TEXT,
            method TEXT NOT NULL,
            status TEXT NOT NULL,
            limitations TEXT,
            created_at TEXT NOT NULL,
            agent_or_tool TEXT NOT NULL,
            UNIQUE (file_id, kind, value, locator, content_hash, method)
        );

        CREATE INDEX IF NOT EXISTS idx_artifacts_file_id ON artifacts(file_id);
        CREATE INDEX IF NOT EXISTS idx_artifacts_type ON artifacts(artifact_type);
        CREATE INDEX IF NOT EXISTS idx_observations_file_id ON observations(file_id);
        CREATE INDEX IF NOT EXISTS idx_observations_kind ON observations(kind);
        """
    )

    observation_columns = {
        "source_file_id": "INTEGER",
        "source_snapshot_id": "INTEGER",
        "relative_path": "TEXT",
    }
    existing_observation_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(observations)").fetchall()
    }
    for name, definition in observation_columns.items():
        if name not in existing_observation_columns:
            connection.execute(f"ALTER TABLE observations ADD COLUMN {name} {definition}")

    connection.execute(
        """
        UPDATE observations
        SET source_file_id = file_id,
            source_snapshot_id = (
                SELECT snapshot_id FROM files WHERE files.file_id = observations.file_id
            ),
            relative_path = (
                SELECT relative_path FROM files WHERE files.file_id = observations.file_id
            )
        WHERE source_file_id IS NULL
           OR source_snapshot_id IS NULL
           OR relative_path IS NULL
        """
    )


def insert_artifact(
    connection: sqlite3.Connection,
    file_id: int,
    name: str,
    artifact_type: str,
    language: str,
    version: str,
    scope: str,
    locator: str,
    created_at: str,
) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO artifacts (
            file_id, name, artifact_type, language, version, scope, status,
            locator, method, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'candidate', ?, 'deterministic_rule', ?)
        """,
        (file_id, name, artifact_type, language, version, scope, locator, created_at),
    )


def insert_observation(
    connection: sqlite3.Connection,
    file_id: int,
    source_snapshot_id: int,
    relative_path: str,
    content_hash: str | None,
    kind: str,
    value: str,
    locator: str,
    status: str,
    created_at: str,
    limitations: str = "",
) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO observations (
            file_id, source_file_id, source_snapshot_id, relative_path,
            kind, value, locator, content_hash, method, status,
            limitations, created_at, agent_or_tool
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'deterministic_rule', ?, ?, ?, 'classification.py')
        """,
        (
            file_id,
            file_id,
            source_snapshot_id,
            relative_path,
            kind,
            value,
            locator,
            content_hash,
            status,
            limitations,
            created_at,
        ),
    )


def record_phase2_entities(
    connection: sqlite3.Connection,
    file_id: int,
    source_snapshot_id: int,
    relative_path: str,
    content_hash: str | None,
    language: str,
    result: dict[str, Any],
    source_text: str,
    created_at: str,
) -> None:
    name = Path(relative_path).stem
    candidates = result["artifact_type_candidates"] or ["unknown"]
    for artifact_type in candidates:
        declaration_pattern = {
            "indicator": r"\b(?:indicator|study)\s*\(",
            "strategy": r"\bstrategy\s*\(",
            "library": r"\blibrary\s*\(",
        }.get(artifact_type, "")
        locator = first_match_locator(declaration_pattern, source_text, relative_path)
        insert_artifact(
            connection,
            file_id,
            name,
            artifact_type,
            language,
            result["pine_version"],
            result["scope"],
            locator,
            created_at,
        )
        insert_observation(
            connection,
            file_id,
            source_snapshot_id,
            relative_path,
            content_hash,
            "classification_observation",
            f"artifact_type:{artifact_type}",
            locator,
            "candidate",
            created_at,
        )

    for domain in result["domains"]:
        tags = DOMAIN_TAGS.get(domain, set())
        patterns = [TAG_PATTERNS[tag] for tag in tags if tag in TAG_PATTERNS]
        locator = relative_path
        for pattern in patterns:
            if re.search(pattern, source_text, re.IGNORECASE):
                locator = first_match_locator(pattern, source_text, relative_path)
                break
        insert_observation(
            connection,
            file_id,
            source_snapshot_id,
            relative_path,
            content_hash,
            "classification_observation",
            f"domain:{domain}",
            locator,
            "candidate",
            created_at,
        )

    for tag in result["basic_tags"]:
        locator = first_match_locator(TAG_PATTERNS[tag], source_text, relative_path)
        insert_observation(
            connection,
            file_id,
            source_snapshot_id,
            relative_path,
            content_hash,
            "tag_observation",
            f"tag:{tag}",
            locator,
            "candidate",
            created_at,
        )

    for risk in result["observable_risk"]:
        locator = first_match_locator(RISK_PATTERNS[risk], source_text, relative_path)
        insert_observation(
            connection,
            file_id,
            source_snapshot_id,
            relative_path,
            content_hash,
            "risk_observation",
            risk,
            locator,
            "requires_review",
            created_at,
            "Observation only; requires Phase 3 review.",
        )


def update_file(connection: sqlite3.Connection, file_id: int, result: dict[str, Any], classified_at: str) -> None:
    connection.execute(
        """
        UPDATE files
        SET pine_version = ?, artifact_type = ?, artifact_type_candidates = ?,
            domains = ?, basic_tags = ?, scope = ?, observable_risk = ?,
            risk_status = ?, classification_status = ?,
            classification_method = 'deterministic_rule', classified_at = ?
        WHERE file_id = ?
        """,
        (
            result["pine_version"],
            result["artifact_type"],
            json_text(result["artifact_type_candidates"]),
            json_text(result["domains"]),
            json_text(result["basic_tags"]),
            result["scope"],
            json_text(result["observable_risk"]),
            result["risk_status"],
            result["classification_status"],
            classified_at,
            file_id,
        ),
    )


def run() -> int:
    classified_at = utc_now()
    with sqlite3.connect(DATABASE_PATH) as connection:
        ensure_columns(connection)
        rows = connection.execute(
            """
            SELECT file_id, snapshot_id, relative_path, extension, language, source_status
            FROM files
            ORDER BY file_id
            """
        ).fetchall()

        counts = {"processed": 0, "present": 0, "inaccessible": 0, "pine": 0}
        for file_id, source_snapshot_id, relative_path, extension, language, source_status in rows:
            if source_status != "present":
                result = classify_non_pine(relative_path, extension, language or "unknown")
                result["classification_status"] = "candidate"
                update_file(connection, file_id, result, classified_at)
                record_phase2_entities(
                    connection, file_id, relative_path, None, language or "unknown",
                    source_snapshot_id, result, "", classified_at
                )
                counts["inaccessible"] += 1
                counts["processed"] += 1
                continue

            path = CORPUS_ROOT / Path(relative_path)
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except (OSError, PermissionError):
                result = classify_non_pine(relative_path, extension, language or "unknown")
                result["classification_status"] = "candidate"
                update_file(connection, file_id, result, classified_at)
                record_phase2_entities(
                    connection, file_id, relative_path, None, language or "unknown",
                    source_snapshot_id, result, "", classified_at
                )
                counts["inaccessible"] += 1
                counts["processed"] += 1
                continue

            if language == "pine" or extension in {".pine", ".pinescript"}:
                result = classify_pine(text)
                counts["pine"] += 1
            else:
                result = classify_non_pine(relative_path, extension, language or "unknown")
            update_file(connection, file_id, result, classified_at)
            content_hash = connection.execute(
                "SELECT content_hash FROM files WHERE file_id = ?", (file_id,)
            ).fetchone()[0]
            record_phase2_entities(
                connection, file_id, relative_path, content_hash, language or "unknown",
                source_snapshot_id, result, text, classified_at
            )
            counts["present"] += 1
            counts["processed"] += 1

        print(
            f"processed={counts['processed']} present={counts['present']} "
            f"inaccessible={counts['inaccessible']} pine={counts['pine']}"
        )
        print(f"database={DATABASE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
