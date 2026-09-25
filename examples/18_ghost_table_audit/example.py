"""Enterprise Forensic Automation & Ghost Table Audit Example for WMariaDB.

Demonstrates:
1. Defining Pydantic models inheriting from `ForensicModel`.
2. Multi-table registration with WMariaDB.
3. Automatic ghost audit table (`_forensic_audit_log`) management.
4. Mutation tracking for INSERT, UPDATE, and DELETE operations.
"""

from typing import Optional
from pydantic import BaseModel
from wmariadb import ForensicModel, WMariaDB


class User(ForensicModel):
    """User entity with forensic metadata."""

    id: Optional[int] = None
    username: str
    email: str


class Order(ForensicModel):
    """Order entity with forensic metadata."""

    id: Optional[int] = None
    total: float
    status_code: str


def main():
    print("=== WMariaDB Enterprise Forensic Automation Example ===")

    # Database configuration
    db_config = {
        "host": "localhost",
        "user": "root",
        "password": "password",
        "database": "test_db",
    }

    # Initialize WMariaDB with multi-table support and forensic mode enabled
    app = WMariaDB(models=[User, Order], db_config=db_config, forensic=True)

    print(f"Registered User repository table: {app.user.table_name}")
    print(f"Registered Order repository table: {app.order.table_name}")
    print(f"Forensic mode active for User: {app.user.forensic}")

    # Note: Actual DB execution requires active MariaDB server connection.
    # Inserting user automatically records audit log entry into `_forensic_audit_log`
    # app.user.insert(User(username="alice", email="alice@example.com"), user_id=42)

    print("=== Example completed successfully ===")


if __name__ == "__main__":
    main()
