import sqlite3
import os
import json
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "submission_history.db")


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            issues_json TEXT NOT NULL,
            total_issues INTEGER NOT NULL,
            quality_score INTEGER NOT NULL,
            lines_of_code INTEGER,
            submission_type TEXT NOT NULL DEFAULT 'review',
            exam_data_json TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_file ON submissions(user_id, filename)")

    # Migrations for databases created before these columns existed. Each is independently
    # guarded: safe to run on every startup, a no-op ("duplicate column name") once applied.
    for ddl in (
        "ALTER TABLE submissions ADD COLUMN lines_of_code INTEGER",
        "ALTER TABLE submissions ADD COLUMN submission_type TEXT NOT NULL DEFAULT 'review'",
        "ALTER TABLE submissions ADD COLUMN exam_data_json TEXT",
    ):
        try:
            conn.execute(ddl)
        except sqlite3.OperationalError:
            pass

    conn.commit()
    conn.close()


def save_submission(user_id: str, filename: str, issues: list, quality_score: int, lines_of_code: int = 0):
    """Records a code-review submission (from /analyze). For exam-grading submissions,
    use save_exam_submission instead — the two share a table but have different shapes,
    distinguished by submission_type."""
    conn = get_connection()
    conn.execute(
        "INSERT INTO submissions "
        "(user_id, filename, timestamp, issues_json, total_issues, quality_score, lines_of_code, submission_type, exam_data_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            filename,
            datetime.now(timezone.utc).isoformat(),
            json.dumps(issues),
            len(issues),
            quality_score,
            lines_of_code,
            "review",
            None,
        ),
    )
    conn.commit()
    conn.close()


def save_exam_submission(user_id: str, filename: str, evaluation_response: dict):
    """Records a teacher's exam-grading run (from /evaluate-exam) in the same history
    table as code review submissions, so it shows up in /history and /history/{id} too.

    quality_score here holds the numeric grade out of 20 (higher is better), unlike the
    severity-weighted code-review score (lower is better) stored by save_submission — the
    frontend distinguishes the two using submission_type, since they share one column.
    total_issues holds the count of constraint violations plus failed test cases, as a
    rough analogue of "problems found" for the history list.
    """
    violations = evaluation_response.get("constraint_violations") or []
    test_results = evaluation_response.get("test_results") or []
    failed_tests = [t for t in test_results if not t.get("passed")]
    total_issues = len(violations) + len(failed_tests)

    grade = (evaluation_response.get("evaluation") or {}).get("grade_out_of_20")
    # The column is an integer; a fractional grade is rounded for the history list only —
    # the exact value is preserved in exam_data_json and shown by the detail view.
    quality_score = round(grade) if isinstance(grade, (int, float)) else 0

    conn = get_connection()
    conn.execute(
        "INSERT INTO submissions "
        "(user_id, filename, timestamp, issues_json, total_issues, quality_score, lines_of_code, submission_type, exam_data_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            filename,
            datetime.now(timezone.utc).isoformat(),
            "[]",
            total_issues,
            quality_score,
            0,
            "exam",
            json.dumps(evaluation_response),
        ),
    )
    conn.commit()
    conn.close()


def get_previous_submission(user_id: str, filename: str):
    """Returns this user's most recent PRIOR code-review submission of this same filename,
    or None if it's their first. Restricted to submission_type='review' so an exam-mode
    submission with a coincidentally identical filename is never compared against a code
    review (the two scales aren't compatible)."""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM submissions WHERE user_id = ? AND filename = ? AND submission_type = 'review' "
        "ORDER BY id DESC LIMIT 1",
        (user_id, filename),
    ).fetchone()
    conn.close()
    if row is None:
        return None
    return {
        "id": row["id"],
        "timestamp": row["timestamp"],
        "issues": json.loads(row["issues_json"]),
        "total_issues": row["total_issues"],
        "quality_score": row["quality_score"],
    }


def get_user_history(user_id: str, filename: str = None, limit: int = 20):
    """Returns this user's submission history — both code-review and exam-grading entries,
    most recent first — optionally filtered to one filename."""
    conn = get_connection()
    if filename:
        rows = conn.execute(
            "SELECT * FROM submissions WHERE user_id = ? AND filename = ? ORDER BY id DESC LIMIT ?",
            (user_id, filename, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM submissions WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    conn.close()
    return [
        {
            "id": r["id"],
            "filename": r["filename"],
            "timestamp": r["timestamp"],
            "total_issues": r["total_issues"],
            "quality_score": r["quality_score"],
            "submission_type": r["submission_type"],
        }
        for r in rows
    ]


def get_submission_by_id(user_id: str, submission_id: int):
    """Returns one full submission if it belongs to user_id, else None. Shape depends on
    submission_type: a 'review' entry includes issues + lines_of_code; an 'exam' entry
    includes the full exam evaluation payload instead."""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM submissions WHERE id = ? AND user_id = ?",
        (submission_id, user_id),
    ).fetchone()
    conn.close()
    if row is None:
        return None

    base = {
        "id": row["id"],
        "filename": row["filename"],
        "timestamp": row["timestamp"],
        "total_issues": row["total_issues"],
        "quality_score": row["quality_score"],
        "submission_type": row["submission_type"],
    }

    if row["submission_type"] == "exam":
        base["exam_data"] = json.loads(row["exam_data_json"]) if row["exam_data_json"] else None
    else:
        base["issues"] = json.loads(row["issues_json"])
        base["lines_of_code"] = row["lines_of_code"] if row["lines_of_code"] is not None else 0

    return base


if __name__ == "__main__":
    init_db()
    print(f"Database initialized at: {os.path.abspath(DB_PATH)}")