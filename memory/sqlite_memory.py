"""
SQLite-based memory system for the unified trading system.

Provides persistent storage for trades (L1), exits (L2), reviews (L3),
and feedback (L4). Uses WAL mode for concurrent read safety and
auto-migrates from legacy JSON files on first init.

Database: memory/trading.db (relative to this module's directory)
"""

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

_DB_DIR = Path(__file__).resolve().parent
_DB_PATH = _DB_DIR / "trading.db"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT    NOT NULL,
    direction       TEXT    NOT NULL,
    entry_price     REAL,
    entry_time      TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'open',
    score           INTEGER,
    score_breakdown TEXT,
    funding_rate    REAL,
    oi_change       REAL,
    position_size   REAL,
    leverage        INTEGER
);

CREATE TABLE IF NOT EXISTS exits (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id        TEXT,
    symbol          TEXT    NOT NULL,
    direction       TEXT    NOT NULL,
    entry_price     REAL,
    exit_price      REAL,
    exit_time       TEXT    NOT NULL,
    pnl_pct         REAL,
    pnl_usd         REAL,
    exit_type       TEXT,
    hold_hours      REAL,
    peak_pnl_pct    REAL,
    loss_tags       TEXT
);

CREATE TABLE IF NOT EXISTS reviews (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    review_time     TEXT    NOT NULL,
    total_pnl       REAL,
    win_count       INTEGER,
    loss_count      INTEGER,
    win_rate        REAL,
    avg_win_pct     REAL,
    avg_loss_pct    REAL,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS feedback (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT    NOT NULL,
    direction       TEXT    NOT NULL,
    penalty_score   REAL,
    reason          TEXT,
    created_at      TEXT    NOT NULL
);

-- Indexes for fast lookups
CREATE INDEX IF NOT EXISTS idx_trades_symbol      ON trades(symbol);
CREATE INDEX IF NOT EXISTS idx_trades_direction   ON trades(direction);
CREATE INDEX IF NOT EXISTS idx_trades_entry_time  ON trades(entry_time);
CREATE INDEX IF NOT EXISTS idx_trades_status      ON trades(status);

CREATE INDEX IF NOT EXISTS idx_exits_symbol       ON exits(symbol);
CREATE INDEX IF NOT EXISTS idx_exits_direction    ON exits(direction);
CREATE INDEX IF NOT EXISTS idx_exits_exit_time    ON exits(exit_time);
CREATE INDEX IF NOT EXISTS idx_exits_trade_id     ON exits(trade_id);

CREATE INDEX IF NOT EXISTS idx_reviews_time       ON reviews(review_time);

CREATE INDEX IF NOT EXISTS idx_feedback_symbol    ON feedback(symbol);
CREATE INDEX IF NOT EXISTS idx_feedback_time      ON feedback(created_at);
"""


def _now_iso() -> str:
    """Return current UTC time as ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


class TradingMemory:
    """Thread-safe SQLite-backed trading memory (L1-L4).

    Usage::

        mem = TradingMemory()
        mem.record_trade(symbol="BTCUSDT", direction="LONG", entry_price=68000,
                         entry_time="2026-06-08T12:00:00", score=80,
                         score_breakdown={"rsi": 45}, leverage=10)
        trades = mem.get_recent_trades(limit=10)
    """

    def __init__(self, db_path=None):
        """Initialise the database, run migrations, set WAL mode.

        Args:
            db_path: Override database file path. Defaults to
                     ``<module_dir>/trading.db``.
        """
        self._db_path = str(db_path) if db_path else str(_DB_PATH)
        self._local = threading.local()
        # Initialise schema & migrate on first call
        conn = self._connect()
        conn.executescript(_SCHEMA_SQL)
        self._migrate_json(conn)
        conn.close()

    # ------------------------------------------------------------------
    # Connection helpers
    # ------------------------------------------------------------------

    def _connect(self):
        """Return a thread-local connection with WAL mode enabled."""
        conn = getattr(self._local, "conn", None)
        try:
            if conn is not None:
                conn.execute("SELECT 1")  # health check
        except Exception:
            conn = None
        if conn is None:
            conn = sqlite3.connect(self._db_path, timeout=30)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
        return conn

    # ------------------------------------------------------------------
    # L1 -- Trades
    # ------------------------------------------------------------------

    def record_trade(
        self,
        symbol,
        direction,
        entry_price,
        entry_time=None,
        status="open",
        score=None,
        score_breakdown=None,
        funding_rate=None,
        oi_change=None,
        position_size=None,
        leverage=None,
    ):
        """Insert a new trade record (L1).

        Args:
            symbol:           Trading pair, e.g. ``"BTCUSDT"``.
            direction:        ``"LONG"`` or ``"SHORT"``.
            entry_price:      Entry price.
            entry_time:       ISO timestamp (defaults to now UTC).
            status:           ``"open"`` or ``"closed"``.
            score:            Composite entry score.
            score_breakdown:  Dict of score components (stored as JSON).
            funding_rate:     Funding rate at entry.
            oi_change:        Open-interest change % at entry.
            position_size:    Position size in base asset.
            leverage:         Leverage multiplier.

        Returns:
            The ``id`` of the newly inserted row.
        """
        conn = self._connect()
        cur = conn.execute(
            """
            INSERT INTO trades
                (symbol, direction, entry_price, entry_time, status,
                 score, score_breakdown, funding_rate, oi_change,
                 position_size, leverage)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                symbol,
                direction,
                entry_price,
                entry_time or _now_iso(),
                status,
                score,
                json.dumps(score_breakdown) if score_breakdown else None,
                funding_rate,
                oi_change,
                position_size,
                leverage,
            ),
        )
        conn.commit()
        return cur.lastrowid

    def get_recent_trades(self, limit=20, symbol=None, status=None):
        """Return recent trades, newest first.

        Args:
            limit:  Max rows to return.
            symbol: Optional symbol filter.
            status: Optional status filter (``"open"`` / ``"closed"``).

        Returns:
            List of trade dicts with ``score_breakdown`` parsed from JSON.
        """
        conn = self._connect()
        clauses = []
        params = []
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = "SELECT * FROM trades{} ORDER BY entry_time DESC LIMIT ?".format(where)
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r, json_fields=["score_breakdown"]) for r in rows]

    def update_trade_status(self, trade_id, status):
        """Mark a trade as open/closed.

        Args:
            trade_id: Row id of the trade.
            status:   New status string.
        """
        conn = self._connect()
        conn.execute(
            "UPDATE trades SET status = ? WHERE id = ?", (status, trade_id)
        )
        conn.commit()

    # ------------------------------------------------------------------
    # L2 -- Exits
    # ------------------------------------------------------------------

    def record_exit(
        self,
        symbol,
        direction,
        entry_price,
        exit_price,
        exit_time=None,
        pnl_pct=0.0,
        pnl_usd=0.0,
        exit_type="manual",
        hold_hours=0.0,
        peak_pnl_pct=0.0,
        loss_tags=None,
        trade_id=None,
    ):
        """Insert a new exit record (L2).

        Args:
            symbol:        Trading pair.
            direction:     ``"LONG"`` or ``"SHORT"``.
            entry_price:   Entry price.
            exit_price:    Exit price.
            exit_time:     ISO timestamp (defaults to now UTC).
            pnl_pct:       Realised PnL %.
            pnl_usd:       Realised PnL in USD.
            exit_type:     e.g. ``"tp"``, ``"sl"``, ``"manual"``, ``"auto_close"``.
            hold_hours:    Duration position was held.
            peak_pnl_pct:  Highest unrealised PnL % during the trade.
            loss_tags:     List of loss-reason tags (stored as JSON).
            trade_id:      Foreign key to trades table (optional).

        Returns:
            The ``id`` of the newly inserted row.
        """
        conn = self._connect()
        cur = conn.execute(
            """
            INSERT INTO exits
                (trade_id, symbol, direction, entry_price, exit_price,
                 exit_time, pnl_pct, pnl_usd, exit_type, hold_hours,
                 peak_pnl_pct, loss_tags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(trade_id) if trade_id is not None else None,
                symbol,
                direction,
                entry_price,
                exit_price,
                exit_time or _now_iso(),
                pnl_pct,
                pnl_usd,
                exit_type,
                hold_hours,
                peak_pnl_pct,
                json.dumps(loss_tags) if loss_tags else None,
            ),
        )
        conn.commit()
        return cur.lastrowid

    def get_recent_exits(self, limit=50):
        """Return recent exits, newest first.

        Args:
            limit: Max rows to return.

        Returns:
            List of exit dicts with ``loss_tags`` parsed from JSON.
        """
        conn = self._connect()
        rows = conn.execute(
            "SELECT * FROM exits ORDER BY exit_time DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._row_to_dict(r, json_fields=["loss_tags"]) for r in rows]

    # ------------------------------------------------------------------
    # L2 -- Exit statistics
    # ------------------------------------------------------------------

    def get_exit_stats(self, symbol=None):
        """Compute aggregate exit statistics.

        Args:
            symbol: Optional symbol filter.

        Returns:
            Dict with keys: ``total_exits``, ``wins``, ``losses``,
            ``win_rate``, ``avg_pnl_pct``, ``avg_win_pct``,
            ``avg_loss_pct``, ``total_pnl_usd``, ``avg_hold_hours``.
        """
        conn = self._connect()
        where = "WHERE symbol = ?" if symbol else ""
        params = [symbol] if symbol else []
        row = conn.execute(
            """
            SELECT
                COUNT(*)                           AS total_exits,
                SUM(CASE WHEN pnl_pct > 0 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN pnl_pct <= 0 THEN 1 ELSE 0 END) AS losses,
                ROUND(AVG(pnl_pct), 4)             AS avg_pnl_pct,
                ROUND(AVG(CASE WHEN pnl_pct > 0 THEN pnl_pct END), 4) AS avg_win_pct,
                ROUND(AVG(CASE WHEN pnl_pct <= 0 THEN pnl_pct END), 4) AS avg_loss_pct,
                ROUND(SUM(pnl_usd), 2)             AS total_pnl_usd,
                ROUND(AVG(hold_hours), 2)          AS avg_hold_hours
            FROM exits {}
            """.format(where),
            params,
        ).fetchone()

        total = row["total_exits"] or 0
        wins = row["wins"] or 0
        result = dict(row)
        result["win_rate"] = round(wins / total, 4) if total else 0.0
        return result

    # ------------------------------------------------------------------
    # L2 -- Loss tag analysis
    # ------------------------------------------------------------------

    def get_loss_tags(self, limit=100):
        """Aggregate loss tags from recent losing exits.

        Args:
            limit: Max number of recent exits to scan.

        Returns:
            Dict mapping each loss tag to its count, e.g.
            ``{"small_loss": 5, "revenge_trade": 2}``.
        """
        conn = self._connect()
        rows = conn.execute(
            """
            SELECT loss_tags FROM exits
            WHERE pnl_pct <= 0 AND loss_tags IS NOT NULL
            ORDER BY exit_time DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        tag_counts = {}
        for row in rows:
            try:
                tags = json.loads(row["loss_tags"])
            except (json.JSONDecodeError, TypeError):
                continue
            for tag in tags:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        # Sort by frequency descending
        return dict(sorted(tag_counts.items(), key=lambda x: -x[1]))

    # ------------------------------------------------------------------
    # L3 -- Reviews
    # ------------------------------------------------------------------

    def record_review(
        self,
        total_pnl,
        win_count,
        loss_count,
        win_rate=0.0,
        avg_win_pct=0.0,
        avg_loss_pct=0.0,
        notes="",
        review_time=None,
    ):
        """Insert a periodic review record (L3).

        Returns:
            The ``id`` of the newly inserted row.
        """
        conn = self._connect()
        cur = conn.execute(
            """
            INSERT INTO reviews
                (review_time, total_pnl, win_count, loss_count,
                 win_rate, avg_win_pct, avg_loss_pct, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_time or _now_iso(),
                total_pnl,
                win_count,
                loss_count,
                win_rate,
                avg_win_pct,
                avg_loss_pct,
                notes,
            ),
        )
        conn.commit()
        return cur.lastrowid

    def get_recent_reviews(self, limit=10):
        """Return recent reviews, newest first."""
        conn = self._connect()
        rows = conn.execute(
            "SELECT * FROM reviews ORDER BY review_time DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # L4 -- Feedback / Penalty
    # ------------------------------------------------------------------

    def record_feedback(
        self,
        symbol,
        direction,
        penalty_score,
        reason,
        created_at=None,
    ):
        """Insert a feedback / penalty record (L4).

        Returns:
            The ``id`` of the newly inserted row.
        """
        conn = self._connect()
        cur = conn.execute(
            """
            INSERT INTO feedback
                (symbol, direction, penalty_score, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                symbol,
                direction,
                penalty_score,
                reason,
                created_at or _now_iso(),
            ),
        )
        conn.commit()
        return cur.lastrowid

    def get_recent_feedback(self, symbol=None, limit=50):
        """Return recent feedback records, newest first.

        Args:
            symbol: Optional symbol filter.
            limit:  Max rows.

        Returns:
            List of feedback dicts.
        """
        conn = self._connect()
        if symbol:
            rows = conn.execute(
                "SELECT * FROM feedback WHERE symbol = ? ORDER BY created_at DESC LIMIT ?",
                (symbol, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM feedback ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # JSON -> SQLite migration
    # ------------------------------------------------------------------

    def _migrate_json(self, conn):
        """One-time migration from legacy JSON files.

        Only runs when using the default database path (trading.db).
        Migrates ``trade_memory.json`` -> ``trades`` and
        ``exit_memory.json`` -> ``exits``.  Skips if the target
        table already has rows (idempotent).
        """
        # Only migrate when using the canonical DB path
        if os.path.abspath(self._db_path) != os.path.abspath(str(_DB_PATH)):
            return
        self._migrate_trades_json(conn)
        self._migrate_exits_json(conn)

    def _migrate_trades_json(self, conn):
        json_path = _DB_DIR / "trade_memory.json"
        if not json_path.exists():
            return
        # Skip if we already have data
        count = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
        if count > 0:
            return
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        if not isinstance(data, list):
            return

        migrated = 0
        for t in data:
            try:
                conn.execute(
                    """
                    INSERT INTO trades
                        (symbol, direction, entry_price, entry_time, status,
                         score, score_breakdown, funding_rate, oi_change,
                         position_size, leverage)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t.get("symbol", ""),
                        t.get("direction", ""),
                        t.get("entry_price"),
                        t.get("timestamp", _now_iso()),
                        "closed",  # legacy trades are historical
                        t.get("total_score"),
                        json.dumps(t.get("score_breakdown"))
                        if t.get("score_breakdown")
                        else None,
                        (t.get("score_breakdown") or {}).get("funding_rate"),
                        (t.get("score_breakdown") or {}).get("oi_change"),
                        t.get("quantity"),
                        t.get("leverage"),
                    ),
                )
                migrated += 1
            except Exception:
                continue
        conn.commit()
        if migrated:
            # Rename to .bak so we don't re-migrate
            try:
                json_path.rename(json_path.with_suffix(".json.migrated"))
            except OSError:
                pass

    def _migrate_exits_json(self, conn):
        json_path = _DB_DIR / "exit_memory.json"
        if not json_path.exists():
            return
        count = conn.execute("SELECT COUNT(*) FROM exits").fetchone()[0]
        if count > 0:
            return
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        if not isinstance(data, list):
            return

        migrated = 0
        for e in data:
            try:
                conn.execute(
                    """
                    INSERT INTO exits
                        (trade_id, symbol, direction, entry_price, exit_price,
                         exit_time, pnl_pct, pnl_usd, exit_type, hold_hours,
                         peak_pnl_pct, loss_tags)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        e.get("trade_id"),
                        e.get("symbol", ""),
                        e.get("direction", ""),
                        e.get("entry_price"),
                        e.get("exit_price"),
                        e.get("exit_time", _now_iso()),
                        e.get("pnl_pct"),
                        e.get("pnl_usd"),
                        e.get("exit_type"),
                        e.get("hold_hours"),
                        e.get("peak_pnl_pct"),
                        json.dumps(e.get("loss_tags"))
                        if e.get("loss_tags")
                        else None,
                    ),
                )
                migrated += 1
            except Exception:
                continue
        conn.commit()
        if migrated:
            try:
                json_path.rename(json_path.with_suffix(".json.migrated"))
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_dict(row, json_fields=None):
        """Convert a sqlite3.Row to a dict, parsing JSON fields."""
        d = dict(row)
        for field in json_fields or []:
            if field in d and isinstance(d[field], str):
                try:
                    d[field] = json.loads(d[field])
                except (json.JSONDecodeError, TypeError):
                    pass
        return d

    def close(self):
        """Close the thread-local connection (if open)."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


# ---------------------------------------------------------------------------
# Module-level singleton for convenience
# ---------------------------------------------------------------------------
_instance = None
_lock = threading.Lock()


def get_memory():
    """Return a module-level singleton ``TradingMemory`` instance.

    Thread-safe lazy initialisation.
    """
    global _instance
    if _instance is None:
        with _lock:
            if _instance is None:
                _instance = TradingMemory()
    return _instance
