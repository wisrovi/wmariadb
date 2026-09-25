import re
from typing import Any, Optional

from wmariadb.exceptions import SQLInjectionError


def validate_identifier(identifier: str) -> None:
    if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", identifier):
        raise SQLInjectionError(f"Invalid identifier: {identifier}")


class QueryBuilder:
    def __init__(self, table_name: str = "default_table"):
        validate_identifier(table_name)
        self.table_name = table_name
        self._where_clauses = []
        self._where_values = []
        self._order_by = None
        self._order_desc = False
        self._limit_value = None
        self._offset_value = None

    def where(self, field: str, operator_or_val: Any, value: Any = None) -> "QueryBuilder":
        validate_identifier(field)
        if value is None:
            operator = "="
            val = operator_or_val
        else:
            operator = str(operator_or_val)
            val = value

        valid_operators = {
            "=",
            "<",
            ">",
            "<=",
            ">=",
            "!=",
            "LIKE",
            "IN",
            "IS NULL",
            "IS NOT NULL",
        }
        if operator.upper() not in valid_operators:
            raise ValueError(f"Invalid operator: {operator}")
        if operator.upper() == "IN" and not isinstance(val, (list, tuple)):
            raise ValueError("IN operator requires a list or tuple")
        if operator.upper() in ("IS NULL", "IS NOT NULL"):
            self._where_clauses.append(f"{field} {operator.upper()}")
        else:
            self._where_clauses.append(f"{field} {operator} %s")
            if operator.upper() == "IN":
                self._where_values.extend(val)
            else:
                self._where_values.append(val)
        return self

    def order_by(self, field: str, descending: bool = False) -> "QueryBuilder":
        validate_identifier(field)
        self._order_by = field
        self._order_desc = descending
        return self

    def limit(self, limit: int) -> "QueryBuilder":
        if limit < 0:
            raise ValueError("Limit must be non-negative")
        self._limit_value = limit
        return self

    def offset(self, offset: int) -> "QueryBuilder":
        if offset < 0:
            raise ValueError("Offset must be non-negative")
        self._offset_value = offset
        return self

    def select(self, fields: str = "*") -> "QueryBuilder":
        self._select_fields = fields
        self._action = "SELECT"
        return self

    def from_table(self, table_name: str) -> "QueryBuilder":
        validate_identifier(table_name)
        self.table_name = table_name
        return self

    def insert(self, table_name: str, data: dict) -> "QueryBuilder":
        validate_identifier(table_name)
        self.table_name = table_name
        self._action = "INSERT"
        self._insert_data = data
        return self

    def update(self, table_name: str, data: dict) -> "QueryBuilder":
        validate_identifier(table_name)
        self.table_name = table_name
        self._action = "UPDATE"
        self._update_data = data
        return self

    def delete(self, table_name: Optional[str] = None) -> "QueryBuilder":
        if table_name:
            validate_identifier(table_name)
            self.table_name = table_name
        self._action = "DELETE"
        return self

    def build(self) -> str:
        action = getattr(self, "_action", "SELECT")
        if action == "SELECT":
            query, _ = self.build_select()
            return query
        elif action == "INSERT":
            data = getattr(self, "_insert_data", {})
            fields = ", ".join(data.keys())
            placeholders = ", ".join(["%s"] * len(data))
            return f"INSERT INTO {self.table_name} ({fields}) VALUES ({placeholders})"
        elif action == "UPDATE":
            data = getattr(self, "_update_data", {})
            fields = ", ".join(f"{k} = %s" for k in data.keys())
            where_clause = f" WHERE {' AND '.join(self._where_clauses)}" if self._where_clauses else ""
            return f"UPDATE {self.table_name} SET {fields}{where_clause}"
        elif action == "DELETE":
            where_clause = f" WHERE {' AND '.join(self._where_clauses)}" if self._where_clauses else ""
            return f"DELETE FROM {self.table_name}{where_clause}"
        return f"SELECT * FROM {self.table_name}"

    def build_select(self) -> tuple[str, tuple]:
        fields = getattr(self, "_select_fields", "*")
        query = f"SELECT {fields} FROM {self.table_name}"
        if self._where_clauses:
            query += " WHERE " + " AND ".join(self._where_clauses)
        if self._order_by:
            direction = "DESC" if self._order_desc else "ASC"
            query += f" ORDER BY {self._order_by} {direction}"
        if self._limit_value is not None:
            query += f" LIMIT {self._limit_value}"
        if self._offset_value is not None:
            query += f" OFFSET {self._offset_value}"
        return query, tuple(self._where_values)

    def build_count(self) -> tuple[str, tuple]:
        query = f"SELECT COUNT(*) FROM {self.table_name}"
        if self._where_clauses:
            query += " WHERE " + " AND ".join(self._where_clauses)
        return query, tuple(self._where_values)

    def build_delete(self) -> tuple[str, tuple]:
        if not self._where_clauses:
            raise ValueError("DELETE requires WHERE clause")
        query = f"DELETE FROM {self.table_name}"
        query += " WHERE " + " AND ".join(self._where_clauses)
        return query, tuple(self._where_values)

    def reset(self) -> "QueryBuilder":
        self._where_clauses = []
        self._where_values = []
        self._order_by = None
        self._order_desc = False
        self._limit_value = None
        self._offset_value = None
        self._action = "SELECT"
        self._select_fields = "*"
        return self
