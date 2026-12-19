"""Idempotent SQLite database migrations using PRAGMA user_version."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping

_log = logging.getLogger(__name__)

LATEST_SCHEMA_VERSION = 16


# Index names are part of the latest-schema contract.  SQLite already creates
# auto-indexes for UNIQUE(mailbox_key, uid), so those columns are deliberately
# not duplicated here.
LATEST_INDEX_CONTRACT = frozenset(
    {
        "idx_emails_pending",
        "idx_invoices_file_hash",
        "idx_invoices_review_order",
        "idx_claim_items_invoice",
        "idx_invoices_soft_fingerprint",
        "idx_evidence_relations_source",
        "idx_invoices_reimbursement_group",
        "idx_export_run_items_invoice",
        "idx_claim_status_events_claim",
        "idx_mailbox_sync_history_account",
    }
)


# The legacy contract describes the stable Invoice Hub identity that existed
# before the current migration chain.  It deliberately does not require the
# latest tables or columns because old backups must be allowed to enter the
# private staging migration path.
LEGACY_SCHEMA_CONTRACT: dict[str, frozenset[str]] = {
    "invoices": frozenset(
        {
            "id",
            "invoice_number",
            "invoice_date",
            "amount",
            "total_amount",
            "seller_name",
            "buyer_name",
            "attachment_path",
        }
    ),
    "emails": frozenset(
        {"uid", "subject", "sender", "mail_date", "is_invoice", "downloaded"}
    ),
    "processed_emails": frozenset(
        {"uid", "subject", "sender", "mail_date", "processed_at"}
    ),
    "trusted_senders": frozenset({"sender"}),
}


# This is the application schema after all migrations have completed.  The
# contract intentionally checks required columns, but permits additional
# columns so that additive, backward-compatible fields do not invalidate an
# otherwise usable database.
LATEST_SCHEMA_CONTRACT: dict[str, frozenset[str]] = {
    "invoices": frozenset(
        {
            "id",
            "mailbox_key",
            "invoice_number",
            "invoice_code",
            "invoice_date",
            "expense_date",
            "date_source",
            "amount",
            "total_amount",
            "seller_name",
            "buyer_name",
            "custom_reason",
            "buyer_tax_id",
            "buyer_tax_id_type",
            "soft_fingerprint",
            "tax_amount",
            "tax_rate",
            "invoice_type",
            "category",
            "category_source",
            "record_role",
            "evidence_required",
            "has_extra",
            "extra_type",
            "missing_extra",
            "mail_uid",
            "mail_subject",
            "mail_date",
            "mail_sender",
            "parse_success",
            "parse_note",
            "attachment_path",
            "extra_paths",
            "download_url",
            "item_name",
            "is_deleted",
            "created_at",
            "review_status",
            "processing_status",
            "currency",
            "exchange_rate",
            "amount_home",
            "file_hash",
            "confirmed_at",
            "confirmed_note",
            "reimbursed_at",
            "reimbursed_group_id",
        }
    ),
    "emails": frozenset(
        {
            "id",
            "mailbox_key",
            "uid",
            "subject",
            "sender",
            "mail_date",
            "is_invoice",
            "classify_by",
            "classify_reason",
            "downloaded",
            "scanned_at",
            "processed_at",
        }
    ),
    "processed_emails": frozenset(
        {
            "id",
            "mailbox_key",
            "uid",
            "subject",
            "sender",
            "mail_date",
            "processed_at",
        }
    ),
    "trusted_senders": frozenset({"sender", "added_at"}),
    "claim_groups": frozenset(
        {"id", "name", "period_start", "period_end", "status", "created_at",
         "reason_category", "reason_detail", "applicant_name", "department",
         "exported_at", "reimbursed_at"}
    ),
    "claim_group_items": frozenset(
        {"id", "claim_id", "invoice_id", "sort_order", "note"}
    ),
    "duplicate_review_candidates": frozenset(
        {"id", "invoice_id", "reference_id", "fingerprint", "decision", "resolved_at"}
    ),
    "seller_category_preferences": frozenset(
        {"seller_name", "preferred_category", "updated_at"}
    ),
    "invoice_evidence_relations": frozenset(
        {"invoice_id", "evidence_id", "created_at"}
    ),
    "export_runs": frozenset(
        {"id", "claim_id", "export_dir", "export_type", "item_count", "created_at"}
    ),
    "export_run_items": frozenset(
        {"id", "export_run_id", "invoice_id"}
    ),
    "claim_status_events": frozenset(
        {"id", "claim_id", "from_status", "to_status", "occurred_at", "export_run_id", "note"}
    ),
    "email_download_failures": frozenset(
        {
            "mailbox_key",
            "uid",
            "reason_code",
            "fail_count",
            "next_retry_at",
            "last_error_at",
            "last_error_summary",
        }
    ),
    "mailbox_sync_history": frozenset(
        {
            "id",
            "mailbox_key",
            "synced_at",
            "status",
            "scanned",
            "new_count",
            "downloaded",
            "duplicates",
            "failed",
            "pending_manual",
            "failure_code",
            "failure_summary",
            "duration_ms",
        }
    ),
}


def _schema_snapshot(conn: sqlite3.Connection) -> tuple[int, dict[str, set[str]]]:
    """Return the user version and columns for every user table."""
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    tables: dict[str, set[str]] = {}
    for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall():
        table = str(row[0])
        quoted_table = table.replace('"', '""')
        columns = {
            str(column[1])
            for column in conn.execute(
                f'PRAGMA table_info("{quoted_table}")'
            ).fetchall()
        }
        tables[table] = columns
    return version, tables


def _validate_schema_snapshot(
    version: int,
    tables: Mapping[str, set[str]],
    contract: Mapping[str, frozenset[str]],
    *,
    expected_version: int | None = None,
) -> None:
    if version < 0 or version > LATEST_SCHEMA_VERSION:
        raise ValueError("所选数据库版本高于当前应用，无法安全恢复")
    if expected_version is not None and version != expected_version:
        raise ValueError("数据库未达到当前应用的架构版本")

    missing_tables = sorted(set(contract) - set(tables))
    missing_columns = {
        table: sorted(set(columns) - tables.get(table, set()))
        for table, columns in contract.items()
        if table in tables and set(columns) - tables.get(table, set())
    }
    if missing_tables or missing_columns:
        details: list[str] = []
        if missing_tables:
            details.append("缺少表 " + ", ".join(missing_tables))
        if missing_columns:
            details.extend(
                f"{table} 缺少字段 {', '.join(columns)}"
                for table, columns in sorted(missing_columns.items())
            )
        raise ValueError("Invoice Hub 数据库架构不完整：" + "；".join(details))


def validate_legacy_schema(conn: sqlite3.Connection) -> None:
    """Validate a supported pre-current-version Invoice Hub database."""
    version, tables = _schema_snapshot(conn)
    _validate_schema_snapshot(version, tables, LEGACY_SCHEMA_CONTRACT)


def validate_latest_schema(conn: sqlite3.Connection) -> None:
    """Validate the exact current version and required application schema."""
    version, tables = _schema_snapshot(conn)
    _validate_schema_snapshot(
        version,
        tables,
        LATEST_SCHEMA_CONTRACT,
        expected_version=LATEST_SCHEMA_VERSION,
    )
    indexes = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        ).fetchall()
    }
    missing_indexes = sorted(LATEST_INDEX_CONTRACT - indexes)
    if missing_indexes:
        raise ValueError(
            "Invoice Hub 数据库架构不完整：缺少索引 "
            + ", ".join(missing_indexes)
        )
    if conn.execute("PRAGMA foreign_key_check(invoice_evidence_relations)").fetchone() is not None:
        raise ValueError("证明材料关联引用了不存在的发票或材料，无法安全恢复")
    if conn.execute("""SELECT 1 FROM invoice_evidence_relations r
        JOIN invoices p ON p.id=r.invoice_id JOIN invoices e ON e.id=r.evidence_id
        WHERE p.record_role='evidence' OR p.invoice_type='待关联证明材料'
        OR (e.record_role!='evidence' AND COALESCE(e.invoice_type,'')!='待关联证明材料') LIMIT 1
    """).fetchone() is not None:
        raise ValueError("证明材料关联角色不一致，无法安全恢复")


def _rebuild_table_for_mailbox_namespace(
    conn: sqlite3.Connection,
    table: str,
    create_sql: str,
    copy_mailbox_sql: str,
    copy_legacy_sql: str,
) -> None:
    """Rebuild one pre-V4 table into the mailbox-key schema.

    The rebuild targets ``<table>_new`` and is restart-safe: when an earlier
    interrupted attempt already dropped the old table, the pending replacement
    is renamed into place instead of failing on the missing source table.
    """
    cursor = conn.cursor()
    cursor.execute(f"PRAGMA table_info({table})")
    columns = {row[1] for row in cursor.fetchall()}
    if "mailbox_key" in columns and "id" in columns:
        # Already migrated (fresh databases are created this way); drop a
        # stale replacement left behind by an interrupted run.
        cursor.execute(f"DROP TABLE IF EXISTS {table}_new")
        return

    cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (f"{table}_new",),
    )
    pending_rebuild = cursor.fetchone() is not None
    if not columns:
        if pending_rebuild:
            # A previous attempt dropped the old table but never renamed the
            # replacement; the rebuilt table already holds the copied rows.
            cursor.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
            _log.info("Completed interrupted rebuild of table [%s]", table)
        else:
            cursor.execute(create_sql.replace(f"{table}_new", table, 1))
            _log.info("Created table [%s] with mailbox namespace", table)
        return

    cursor.execute(f"DROP TABLE IF EXISTS {table}_new")
    cursor.execute(create_sql)
    cursor.execute(copy_mailbox_sql if "mailbox_key" in columns else copy_legacy_sql)
    cursor.execute(f"DROP TABLE {table}")
    cursor.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
    _log.info("Rebuilt table [%s] with mailbox namespace", table)


def _rebuild_emails_tables_for_v4(conn: sqlite3.Connection) -> None:
    """Rebuild ``emails`` and ``processed_emails`` for the V4 migration."""
    _rebuild_table_for_mailbox_namespace(
        conn,
        "emails",
        create_sql="""
            CREATE TABLE IF NOT EXISTS emails_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mailbox_key TEXT NOT NULL DEFAULT 'legacy',
                uid INTEGER NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                sender TEXT NOT NULL DEFAULT '',
                mail_date TEXT NOT NULL DEFAULT '',
                is_invoice INTEGER NOT NULL DEFAULT -1,
                classify_by TEXT NOT NULL DEFAULT '',
                classify_reason TEXT NOT NULL DEFAULT '',
                downloaded INTEGER NOT NULL DEFAULT 0,
                scanned_at TEXT DEFAULT (datetime('now', 'localtime')),
                processed_at TEXT,
                UNIQUE(mailbox_key, uid)
            )
        """,
        copy_mailbox_sql="""
            INSERT OR IGNORE INTO emails_new (
                mailbox_key, uid, subject, sender, mail_date,
                is_invoice, classify_by, classify_reason,
                downloaded, scanned_at, processed_at
            )
            SELECT
                COALESCE(mailbox_key, 'legacy'),
                uid, subject, sender, mail_date,
                is_invoice, classify_by, classify_reason,
                downloaded, scanned_at, processed_at
            FROM emails
        """,
        copy_legacy_sql="""
            INSERT OR IGNORE INTO emails_new (
                mailbox_key, uid, subject, sender, mail_date,
                is_invoice, classify_by, classify_reason,
                downloaded, scanned_at, processed_at
            )
            SELECT
                'legacy',
                uid, subject, sender, mail_date,
                is_invoice, classify_by, classify_reason,
                downloaded, scanned_at, processed_at
            FROM emails
        """,
    )
    _rebuild_table_for_mailbox_namespace(
        conn,
        "processed_emails",
        create_sql="""
            CREATE TABLE IF NOT EXISTS processed_emails_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mailbox_key TEXT NOT NULL DEFAULT 'legacy',
                uid INTEGER NOT NULL,
                subject TEXT,
                sender TEXT,
                mail_date TEXT,
                processed_at TEXT DEFAULT (datetime('now', 'localtime')),
                UNIQUE(mailbox_key, uid)
            )
        """,
        copy_mailbox_sql="""
            INSERT OR IGNORE INTO processed_emails_new (
                mailbox_key, uid, subject, sender, mail_date, processed_at
            )
            SELECT
                COALESCE(mailbox_key, 'legacy'),
                uid, subject, sender, mail_date, processed_at
            FROM processed_emails
        """,
        copy_legacy_sql="""
            INSERT OR IGNORE INTO processed_emails_new (
                mailbox_key, uid, subject, sender, mail_date, processed_at
            )
            SELECT
                'legacy',
                uid, subject, sender, mail_date, processed_at
            FROM processed_emails
        """,
    )


def _supported_schema_version(conn: sqlite3.Connection) -> int:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > LATEST_SCHEMA_VERSION:
        raise RuntimeError(
            f"数据库版本 V{version} 高于当前应用支持的 V{LATEST_SCHEMA_VERSION}；"
            "请升级 Invoice Hub 后再打开此数据库。"
        )
    return version


def prepare_database_open(conn: sqlite3.Connection) -> None:
    """Check compatibility and recover V4 tables before creating base tables.

    An interrupted legacy rebuild may leave the only copy of the mail rows
    in ``*_new``. Creating an empty base table first would hide that state
    from the migration and cause the recovery copy to be discarded.
    """
    if _supported_schema_version(conn) >= 4:
        return
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    pending = [
        table for table in ("emails", "processed_emails")
        if table not in tables and f"{table}_new" in tables
    ]
    if not pending:
        return
    conn.execute("SAVEPOINT invoice_hub_open_recovery")
    try:
        for table in pending:
            conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
        conn.execute("RELEASE invoice_hub_open_recovery")
    except BaseException:
        conn.execute("ROLLBACK TO invoice_hub_open_recovery")
        conn.execute("RELEASE invoice_hub_open_recovery")
        raise


def check_and_migrate(conn: sqlite3.Connection):
    """Run database migrations in a safe, idempotent way using PRAGMA user_version."""
    cursor = conn.cursor()

    # 1. Fetch current schema version
    version = _supported_schema_version(conn)

    _log.debug("Current database user_version: %d", version)

    # 2. Migration to V1: Add invoice review and multi-currency fields
    if version < 1:
        _log.info("Migrating database schema: V0 -> V1")
        try:
            # 2.1 Use PRAGMA table_info to inspect existing columns for invoices table
            cursor.execute("PRAGMA table_info(invoices)")
            existing_cols = {row[1] for row in cursor.fetchall()}

            # Columns requested for invoice review & currency metadata
            required_invoice_fields = [
                ("review_status", "TEXT NOT NULL DEFAULT 'to_review'"),
                ("processing_status", "TEXT NOT NULL DEFAULT ''"),
                ("currency", "TEXT NOT NULL DEFAULT ''"),
                ("exchange_rate", "TEXT NOT NULL DEFAULT ''"),
                ("amount_home", "TEXT NOT NULL DEFAULT ''"),
                ("file_hash", "TEXT NOT NULL DEFAULT ''"),
                ("confirmed_at", "TEXT NOT NULL DEFAULT ''"),
                ("confirmed_note", "TEXT NOT NULL DEFAULT ''"),
            ]

            # Idempotently add each missing column to invoices table
            for col_name, col_def in required_invoice_fields:
                if col_name not in existing_cols:
                    cursor.execute(f"ALTER TABLE invoices ADD COLUMN {col_name} {col_def}")
                    _log.info("Added database column [invoices.%s]", col_name)

            # 2.2 Only update PRAGMA user_version to 1 after successful migration
            cursor.execute("PRAGMA user_version = 1")
            conn.commit()
            _log.info("Database migration to V1 completed successfully.")
        except Exception as e:
            # Note: DDL statements (like ALTER TABLE) are autocommitted in SQLite and cannot be rolled back.
            # We call rollback() here only to roll back any open DML transaction state if applicable.
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V1 failed! Error: %s", e)
            raise e

    # 3. Migration to V2: Add claim group, claim group items, and export runs
    if version < 2:
        _log.info("Migrating database schema: V1 -> V2")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS claim_groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    period_start TEXT DEFAULT '',
                    period_end TEXT DEFAULT '',
                    status TEXT DEFAULT 'draft',
                    created_at TEXT DEFAULT (datetime('now', 'localtime'))
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS claim_group_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    claim_id INTEGER NOT NULL,
                    invoice_id INTEGER NOT NULL,
                    sort_order INTEGER DEFAULT 0,
                    note TEXT DEFAULT '',
                    UNIQUE(claim_id, invoice_id)
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS export_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    claim_id INTEGER,
                    export_dir TEXT NOT NULL,
                    export_type TEXT NOT NULL DEFAULT 'generic_excel',
                    item_count INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now', 'localtime'))
                )
            """)

            cursor.execute("PRAGMA user_version = 2")
            conn.commit()
            _log.info("Database migration to V2 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V2 failed! Error: %s", e)
            raise e

    # 4. Migration to V3: Add is_deleted column to invoices table
    if version < 3:
        _log.info("Migrating database schema: V2 -> V3")
        try:
            cursor.execute("PRAGMA table_info(invoices)")
            existing_cols = {row[1] for row in cursor.fetchall()}
            if "is_deleted" not in existing_cols:
                cursor.execute("ALTER TABLE invoices ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0")
                _log.info("Added database column [invoices.is_deleted]")
            cursor.execute("PRAGMA user_version = 3")
            conn.commit()
            _log.info("Database migration to V3 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V3 failed! Error: %s", e)
            raise e

    # 5. Migration to V4: mailbox namespace support for multiple IMAP accounts
    if version < 4:
        _log.info("Migrating database schema: V3 -> V4")
        # The table rebuilds, the new column and the version bump are one
        # atomic unit.  SQLite's legacy autocommit handling can otherwise
        # persist the DROP separately from the RENAME, so a re-run after an
        # interrupted migration failed with "no such table"; the explicit
        # transaction also makes the rebuild crash-safe (all-or-nothing).
        try:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            _rebuild_emails_tables_for_v4(conn)

            cursor.execute("PRAGMA table_info(invoices)")
            invoice_cols = {row[1] for row in cursor.fetchall()}
            if "mailbox_key" not in invoice_cols:
                cursor.execute("ALTER TABLE invoices ADD COLUMN mailbox_key TEXT NOT NULL DEFAULT 'legacy'")
                cursor.execute("UPDATE invoices SET mailbox_key = 'legacy' WHERE COALESCE(mailbox_key, '') = ''")
                _log.info("Added database column [invoices.mailbox_key]")

            cursor.execute("PRAGMA user_version = 4")
            conn.commit()
            _log.info("Database migration to V4 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V4 failed! Error: %s", e)
            raise e

    # 6. Migration to V5: Add item_name column to invoices table
    if version < 5:
        _log.info("Migrating database schema: V4 -> V5")
        try:
            cursor.execute("PRAGMA table_info(invoices)")
            invoice_cols = {row[1] for row in cursor.fetchall()}
            if "item_name" not in invoice_cols:
                cursor.execute("ALTER TABLE invoices ADD COLUMN item_name TEXT NOT NULL DEFAULT ''")
                _log.info("Added database column [invoices.item_name]")
            cursor.execute("PRAGMA user_version = 5")
            conn.commit()
            _log.info("Database migration to V5 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V5 failed! Error: %s", e)
            raise e

    # 7. Migration to V6: Add expense_date and date_source columns to invoices table
    if version < 6:
        _log.info("Migrating database schema: V5 -> V6")
        try:
            cursor.execute("PRAGMA table_info(invoices)")
            invoice_cols = {row[1] for row in cursor.fetchall()}
            if "expense_date" not in invoice_cols:
                cursor.execute("ALTER TABLE invoices ADD COLUMN expense_date TEXT")
                _log.info("Added database column [invoices.expense_date]")
            if "date_source" not in invoice_cols:
                cursor.execute("ALTER TABLE invoices ADD COLUMN date_source TEXT")
                _log.info("Added database column [invoices.date_source]")

            # Backfill legacy/existing data
            cursor.execute("UPDATE invoices SET expense_date = invoice_date WHERE expense_date IS NULL OR expense_date = ''")
            cursor.execute("UPDATE invoices SET date_source = 'legacy' WHERE date_source IS NULL OR date_source = ''")

            cursor.execute("PRAGMA user_version = 6")
            conn.commit()
            _log.info("Database migration to V6 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V6 failed! Error: %s", e)
            raise e

    # 8. Migration to V7: Persist email download retry cooldowns
    if version < 7:
        _log.info("Migrating database schema: V6 -> V7")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS email_download_failures (
                    mailbox_key TEXT NOT NULL DEFAULT 'legacy',
                    uid INTEGER NOT NULL,
                    reason_code TEXT NOT NULL DEFAULT '',
                    fail_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at TEXT,
                    last_error_at TEXT NOT NULL DEFAULT '',
                    last_error_summary TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(mailbox_key, uid)
                )
            """)
            cursor.execute("PRAGMA user_version = 7")
            conn.commit()
            _log.info("Database migration to V7 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V7 failed! Error: %s", e)
            raise e

    # 9. Migration to V8: indexes for the production review and email queries
    if version < 8:
        _log.info("Migrating database schema: V7 -> V8")
        try:
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_emails_pending "
                "ON emails(mailbox_key, is_invoice, downloaded)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_invoices_file_hash "
                "ON invoices(file_hash)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_invoices_review_order "
                "ON invoices(is_deleted, review_status, expense_date DESC, id DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_claim_items_invoice "
                "ON claim_group_items(invoice_id)"
            )
            cursor.execute("PRAGMA user_version = 8")
            conn.commit()
            _log.info("Database migration to V8 completed successfully.")
        except Exception as e:
            try:
                conn.rollback()
            except sqlite3.OperationalError:
                pass
            _log.exception("CRITICAL: Database migration to V8 failed! Error: %s", e)
            raise e

    # V9: claim reason defaults and nullable per-invoice override.
    # Empty legacy reasons stay unknown; no invented business classification.
    if version < 9:
        cursor.execute("SAVEPOINT claim_reason_v9")
        try:
            for table, columns in {
                "claim_groups": {
                    "reason_category": "TEXT NOT NULL DEFAULT ''",
                    "reason_detail": "TEXT NOT NULL DEFAULT ''",
                    "applicant_name": "TEXT NOT NULL DEFAULT ''",
                    "department": "TEXT NOT NULL DEFAULT ''",
                },
                "invoices": {"custom_reason": "TEXT"},
            }.items():
                existing = {row[1] for row in cursor.execute(f"PRAGMA table_info({table})")}
                for name, definition in columns.items():
                    if name not in existing:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
            cursor.execute("PRAGMA user_version = 9")
            cursor.execute("RELEASE SAVEPOINT claim_reason_v9")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT claim_reason_v9")
            cursor.execute("RELEASE SAVEPOINT claim_reason_v9")
            raise

    # V10: unknown legacy financial values remain NULL.
    if version < 10:
        cursor.execute("SAVEPOINT financial_v10")
        try:
            existing = {row[1] for row in cursor.execute("PRAGMA table_info(invoices)")}
            for name in ("buyer_tax_id", "tax_amount", "tax_rate"):
                if name not in existing:
                    cursor.execute(f"ALTER TABLE invoices ADD COLUMN {name} TEXT")
            cursor.execute("PRAGMA user_version = 10")
            cursor.execute("RELEASE SAVEPOINT financial_v10")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT financial_v10")
            cursor.execute("RELEASE SAVEPOINT financial_v10")
            raise

    # V11: do not infer the ID scheme from historical identifier length.
    if version < 11:
        cursor.execute("SAVEPOINT tax_id_type_v11")
        try:
            existing = {row[1] for row in cursor.execute("PRAGMA table_info(invoices)")}
            if "buyer_tax_id_type" not in existing:
                cursor.execute("ALTER TABLE invoices ADD COLUMN buyer_tax_id_type TEXT NOT NULL DEFAULT 'unknown'")
            cursor.execute("PRAGMA user_version = 11")
            cursor.execute("RELEASE SAVEPOINT tax_id_type_v11")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT tax_id_type_v11")
            cursor.execute("RELEASE SAVEPOINT tax_id_type_v11")
            raise

    # V12: weak duplicate review is independent from invoice review status.
    if version < 12:
        cursor.execute("SAVEPOINT duplicate_review_v12")
        try:
            existing = {row[1] for row in cursor.execute("PRAGMA table_info(invoices)")}
            if "soft_fingerprint" not in existing:
                cursor.execute("ALTER TABLE invoices ADD COLUMN soft_fingerprint TEXT")
            cursor.execute("CREATE TABLE IF NOT EXISTS duplicate_review_candidates ("
                           "id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL, "
                           "reference_id INTEGER NOT NULL, fingerprint TEXT NOT NULL, "
                           "decision TEXT NOT NULL DEFAULT 'pending' "
                           "CHECK(decision IN ('pending', 'distinct', 'duplicate')), resolved_at TEXT, "
                           "UNIQUE(invoice_id, reference_id, fingerprint), "
                           "FOREIGN KEY(invoice_id) REFERENCES invoices(id) ON DELETE CASCADE, "
                           "FOREIGN KEY(reference_id) REFERENCES invoices(id) ON DELETE CASCADE)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_invoices_soft_fingerprint "
                           "ON invoices(soft_fingerprint)")
            cursor.execute("PRAGMA user_version = 12")
            cursor.execute("RELEASE SAVEPOINT duplicate_review_v12")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT duplicate_review_v12")
            cursor.execute("RELEASE SAVEPOINT duplicate_review_v12")
            raise

    # V13: remember explicit category corrections without guessing legacy origins.
    if version < 13:
        cursor.execute("SAVEPOINT seller_preferences_v13")
        try:
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS seller_category_preferences ("
                "seller_name TEXT PRIMARY KEY NOT NULL CHECK(TRIM(seller_name) != ''), "
                "preferred_category TEXT NOT NULL CHECK(TRIM(preferred_category) != ''), "
                "updated_at TEXT NOT NULL)"
            )
            existing = {row[1] for row in cursor.execute("PRAGMA table_info(invoices)")}
            if "category_source" not in existing:
                cursor.execute(
                    "ALTER TABLE invoices ADD COLUMN category_source "
                    "TEXT NOT NULL DEFAULT 'unknown' "
                    "CHECK(category_source IN ('unknown', 'rule', 'seller_preference', 'manual'))"
                )
            cursor.execute("PRAGMA user_version = 13")
            cursor.execute("RELEASE SAVEPOINT seller_preferences_v13")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT seller_preferences_v13")
            cursor.execute("RELEASE SAVEPOINT seller_preferences_v13")
            raise

    if version < 14:
        from .evidence import migrate_shared_evidence
        cursor.execute("SAVEPOINT shared_evidence_v14")
        try:
            migrate_shared_evidence(conn)
            cursor.execute("PRAGMA user_version = 14")
            cursor.execute("RELEASE SAVEPOINT shared_evidence_v14")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT shared_evidence_v14")
            cursor.execute("RELEASE SAVEPOINT shared_evidence_v14")
            raise

    if version < 15:
        cursor.execute("SAVEPOINT reimbursement_state_v15")
        try:
            invoice_columns = {
                str(row[1]) for row in cursor.execute("PRAGMA table_info(invoices)")
            }
            if "reimbursed_at" not in invoice_columns:
                cursor.execute("ALTER TABLE invoices ADD COLUMN reimbursed_at TEXT")
            if "reimbursed_group_id" not in invoice_columns:
                cursor.execute("ALTER TABLE invoices ADD COLUMN reimbursed_group_id INTEGER")

            claim_columns = {
                str(row[1]) for row in cursor.execute("PRAGMA table_info(claim_groups)")
            }
            if "exported_at" not in claim_columns:
                cursor.execute("ALTER TABLE claim_groups ADD COLUMN exported_at TEXT")
            if "reimbursed_at" not in claim_columns:
                cursor.execute("ALTER TABLE claim_groups ADD COLUMN reimbursed_at TEXT")

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS export_run_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    export_run_id INTEGER NOT NULL,
                    invoice_id INTEGER NOT NULL,
                    UNIQUE(export_run_id, invoice_id),
                    FOREIGN KEY(export_run_id) REFERENCES export_runs(id) ON DELETE CASCADE,
                    FOREIGN KEY(invoice_id) REFERENCES invoices(id) ON DELETE RESTRICT
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS claim_status_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    claim_id INTEGER NOT NULL,
                    from_status TEXT NOT NULL,
                    to_status TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    export_run_id INTEGER,
                    note TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(claim_id) REFERENCES claim_groups(id) ON DELETE RESTRICT,
                    FOREIGN KEY(export_run_id) REFERENCES export_runs(id) ON DELETE SET NULL
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_invoices_reimbursement_group "
                "ON invoices(reimbursed_group_id, reimbursed_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_export_run_items_invoice "
                "ON export_run_items(invoice_id, export_run_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_claim_status_events_claim "
                "ON claim_status_events(claim_id, id)"
            )

            # Old application versions recorded successful exports without a
            # claim state. Preserve that history and lock those groups.
            cursor.execute(
                "UPDATE claim_groups SET status='exported', "
                "exported_at=COALESCE(exported_at, (SELECT MIN(created_at) FROM export_runs "
                "WHERE export_runs.claim_id=claim_groups.id)) "
                "WHERE status='draft' AND EXISTS "
                "(SELECT 1 FROM export_runs WHERE export_runs.claim_id=claim_groups.id)"
            )
            cursor.execute(
                "UPDATE claim_groups SET exported_at=COALESCE(exported_at, "
                "(SELECT MIN(created_at) FROM export_runs WHERE export_runs.claim_id=claim_groups.id), "
                "datetime('now','localtime')) WHERE status='exported'"
            )
            cursor.execute(
                "INSERT INTO claim_status_events "
                "(claim_id, from_status, to_status, occurred_at, note) "
                "SELECT c.id, 'draft', 'exported', c.exported_at, "
                "'Migrated from a previously recorded successful export' "
                "FROM claim_groups c WHERE c.status='exported' AND NOT EXISTS "
                "(SELECT 1 FROM claim_status_events e WHERE e.claim_id=c.id)"
            )
            cursor.execute("PRAGMA user_version = 15")
            cursor.execute("RELEASE SAVEPOINT reimbursement_state_v15")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT reimbursement_state_v15")
            cursor.execute("RELEASE SAVEPOINT reimbursement_state_v15")
            raise

    # V16: persist per-account sync outcomes so the workbench can explain the
    # last result and offer one bounded retry/re-authorization path.
    if version < 16:
        cursor.execute("SAVEPOINT mailbox_sync_history_v16")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS mailbox_sync_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mailbox_key TEXT NOT NULL,
                    synced_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'success'
                        CHECK(status IN ('success', 'partial', 'failed', 'unsupported')),
                    scanned INTEGER NOT NULL DEFAULT 0,
                    new_count INTEGER NOT NULL DEFAULT 0,
                    downloaded INTEGER NOT NULL DEFAULT 0,
                    duplicates INTEGER NOT NULL DEFAULT 0,
                    failed INTEGER NOT NULL DEFAULT 0,
                    pending_manual INTEGER NOT NULL DEFAULT 0,
                    failure_code TEXT NOT NULL DEFAULT '',
                    failure_summary TEXT NOT NULL DEFAULT '',
                    duration_ms INTEGER NOT NULL DEFAULT 0
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_mailbox_sync_history_account "
                "ON mailbox_sync_history(mailbox_key, id DESC)"
            )
            cursor.execute("PRAGMA user_version = 16")
            cursor.execute("RELEASE SAVEPOINT mailbox_sync_history_v16")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT mailbox_sync_history_v16")
            cursor.execute("RELEASE SAVEPOINT mailbox_sync_history_v16")
            raise
