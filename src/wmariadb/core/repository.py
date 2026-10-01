"""Main repository class for MariaDB operations."""

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Union

from pydantic import BaseModel

from wmariadb.core.connection import (
    AsyncTransaction,
    Transaction,
    get_async_connection,
    get_connection,
    get_transaction,
)
from wmariadb.core.sync import AsyncTableSync, TableSync
from wmariadb.exceptions import SQLInjectionError, TransactionError

logger = logging.getLogger(__name__)


def validate_identifier(identifier: str) -> None:
    """Validate SQL identifier to prevent SQL injection."""
    if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", identifier):
        raise SQLInjectionError(f"Invalid identifier: {identifier}")


class ForensicModel(BaseModel):
    """Base Pydantic model with forensic audit fields for WMariaDB."""

    create_by: Optional[int] = 1
    create_in: Optional[datetime] = None
    update_by: Optional[int] = None
    update_in: Optional[datetime] = None
    delete_by: Optional[int] = None
    delete_in: Optional[datetime] = None
    status: int = 1


class WMariaDB:
    """MariaDB repository and multi-table manager using Pydantic models."""

    def __init__(
        self,
        target: Optional[Union[type[BaseModel], list[type[BaseModel]], tuple[type[BaseModel], ...], dict]] = None,
        db_config: Optional[dict] = None,
        pool_config: Optional[dict] = None,
        forensic: Optional[bool] = None,
        models: Optional[Union[list[type[BaseModel]], tuple[type[BaseModel], ...]]] = None,
        model: Optional[type[BaseModel]] = None,
    ):
        resolved_db_config = db_config if db_config is not None else {}
        resolved_models: Optional[list[type[BaseModel]]] = list(models) if models is not None else None
        resolved_model: Optional[type[BaseModel]] = model

        if isinstance(target, dict) and not resolved_db_config:
            resolved_db_config = target
        elif isinstance(target, (list, tuple)):
            resolved_models = list(target)
        elif isinstance(target, type) and issubclass(target, BaseModel):
            resolved_model = target

        self.db_config = resolved_db_config
        self.pool_config = pool_config
        self.forensic_setting = forensic

        self._repositories: dict[Union[type[BaseModel], str], "WMariaDB"] = {}
        self._repositories_by_name: dict[str, "WMariaDB"] = {}

        if resolved_models is not None:
            self.is_multi_table = True
            self.model = None
            self.table_name = None
            self.forensic = False
            self._sync = None
            for m in resolved_models:
                self.register_model(m)
        elif resolved_model is not None:
            self.is_multi_table = False
            self.model = resolved_model
            self.table_name = getattr(resolved_model, "__tablename__", resolved_model.__name__.lower())

            if forensic is None:
                self.forensic = (
                    issubclass(resolved_model, ForensicModel)
                    if isinstance(resolved_model, type) and issubclass(resolved_model, BaseModel)
                    else False
                )
            else:
                self.forensic = forensic

            if self.db_config:
                self._sync = TableSync(
                    resolved_model, self.db_config, forensic=self.forensic
                )
                self._sync.create_if_not_exists()
                self._sync.sync_with_model()
            else:
                self._sync = None
            self._register_repository_references(resolved_model, self)
        else:
            self.is_multi_table = True
            self.model = None
            self.table_name = None
            self.forensic = False
            self._sync = None

    def register_model(
        self, model: type[BaseModel], forensic: Optional[bool] = None
    ) -> "WMariaDB":
        use_forensic = forensic if forensic is not None else self.forensic_setting
        repo = WMariaDB(
            model=model,
            db_config=self.db_config,
            pool_config=self.pool_config,
            forensic=use_forensic,
        )
        self._register_repository_references(model, repo)
        return repo

    def register_models(self, *models: Union[type[BaseModel], list[type[BaseModel]], tuple[type[BaseModel], ...]]) -> list["WMariaDB"]:
        registered = []
        for item in models:
            if isinstance(item, (list, tuple)):
                for sub_m in item:
                    registered.append(self.register_model(sub_m))
            elif isinstance(item, type) and issubclass(item, BaseModel):
                registered.append(self.register_model(item))
        return registered

    def _register_repository_references(
        self, model: type[BaseModel], repo: "WMariaDB"
    ) -> None:
        table_name = getattr(model, "__tablename__", model.__name__.lower())
        model_name = model.__name__.lower()

        self._repositories[model] = repo
        self._repositories[model_name] = repo
        self._repositories[table_name] = repo
        self._repositories_by_name[model_name] = repo
        self._repositories_by_name[table_name] = repo

    def __getitem__(self, item: Union[type[BaseModel], str]) -> "WMariaDB":
        if isinstance(item, type) and issubclass(item, BaseModel):
            if item in self._repositories:
                return self._repositories[item]
        elif isinstance(item, str):
            item_lower = item.lower()
            if item_lower in self._repositories:
                return self._repositories[item_lower]

        if not self.is_multi_table and self.model:
            if item == self.model or (
                isinstance(item, str)
                and item.lower() in (self.table_name, self.model.__name__.lower())
            ):
                return self

        raise KeyError(f"Model or table '{item}' is not registered in WMariaDB registry.")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")

        repositories = getattr(self, "_repositories_by_name", {})
        name_lower = name.lower()
        if name_lower in repositories:
            return repositories[name_lower]

        try:
            return object.__getattribute__(self, name)
        except AttributeError:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")

    def table(self, item: Union[type[BaseModel], str]) -> "WMariaDB":
        return self[item]

    def _record_ghost_audit(
        self,
        cursor: Any,
        action_type: str,
        record_id: Optional[Any],
        data_before: Optional[Any],
        data_after: Optional[Any],
        user_id: Optional[int],
    ) -> None:
        if not getattr(self, "forensic", False):
            return

        import json

        before_str = json.dumps(data_before, default=str) if data_before is not None else None
        after_str = json.dumps(data_after, default=str) if data_after is not None else None
        uid = user_id if user_id is not None else 1
        now = datetime.now(timezone.utc)

        query = (
            "INSERT INTO `_forensic_audit_log` "
            "(`table_name`, `action_type`, `record_id`, `data_before`, `data_after`, `create_by`, `create_in`, `status`) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 1)"
        )
        cursor.execute(
            query,
            (
                self.table_name,
                action_type,
                str(record_id) if record_id is not None else None,
                before_str,
                after_str,
                uid,
                now,
            ),
        )

    def insert(self, data: BaseModel, user_id: Optional[int] = None) -> None:
        """Insert a new record into the database."""
        if getattr(self, "is_multi_table", False):
            model_cls = type(data)
            if model_cls in self._repositories:
                return self._repositories[model_cls].insert(data, user_id=user_id)
            raise KeyError(f"No registered repository found for model type '{model_cls.__name__}'.")

        data_dict = data.model_dump()
        if self.forensic:
            data_dict.setdefault("create_by", user_id if user_id is not None else getattr(data, "create_by", 1) or 1)
            data_dict.setdefault("create_in", datetime.now(timezone.utc))
            data_dict.setdefault("status", getattr(data, "status", 1) or 1)

        fields = ", ".join(data_dict.keys())
        placeholders = ", ".join(["%s"] * len(data_dict))
        values = tuple(data_dict.values())

        query = f"INSERT INTO {self.table_name} ({fields}) VALUES ({placeholders})"
        rec_id = data_dict.get("id")
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query, values)
            if self.forensic:
                self._record_ghost_audit(
                    cursor=cursor,
                    action_type="INSERT",
                    record_id=rec_id,
                    data_before=None,
                    data_after=data_dict,
                    user_id=user_id,
                )
            conn.commit()

    def get_all(self) -> list[BaseModel]:
        """Get all records from the table."""
        query = f"SELECT * FROM {self.table_name}"
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()

        return [
            self.model(
                **{
                    key: (value if value is not None else self._default_value(key))
                    for key, value in zip(self.model.model_fields.keys(), row)
                }
            )
            for row in rows
        ]

    def get_by_field(self, **filters) -> list[BaseModel]:
        """Get records filtered by specified fields."""
        if not filters:
            return self.get_all()

        conditions = " AND ".join(f"{key} = %s" for key in filters)
        values = tuple(filters.values())
        query = f"SELECT * FROM {self.table_name} WHERE {conditions}"

        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query, values)
            rows = cursor.fetchall()

        return [
            self.model(
                **{
                    key: (value if value is not None else self._default_value(key))
                    for key, value in zip(self.model.model_fields.keys(), row)
                }
            )
            for row in rows
        ]

    def update(self, record_id: int, data: BaseModel, user_id: Optional[int] = None) -> None:
        """Update a record in the database."""
        if getattr(self, "is_multi_table", False):
            model_cls = type(data)
            if model_cls in self._repositories:
                return self._repositories[model_cls].update(record_id, data, user_id=user_id)
            raise KeyError(f"No registered repository found for model type '{model_cls.__name__}'.")

        data_dict = data.model_dump()
        if self.forensic:
            data_dict.setdefault("update_by", user_id if user_id is not None else getattr(data, "update_by", 1) or 1)
            data_dict.setdefault("update_in", datetime.now(timezone.utc))

        data_before = None
        if self.forensic:
            existing = self.get_by_field(id=record_id)
            if existing:
                data_before = existing[0].model_dump()

        fields = ", ".join(f"{key} = %s" for key in data_dict.keys())
        values = tuple(data_dict.values()) + (record_id,)
        query = f"UPDATE {self.table_name} SET {fields} WHERE id = %s"

        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query, values)
            if self.forensic:
                self._record_ghost_audit(
                    cursor=cursor,
                    action_type="UPDATE",
                    record_id=record_id,
                    data_before=data_before,
                    data_after=data_dict,
                    user_id=user_id,
                )
            conn.commit()

    def delete(self, record_id: int, user_id: Optional[int] = None) -> None:
        """Delete a record from the database."""
        data_before = None
        if self.forensic:
            existing = self.get_by_field(id=record_id)
            if existing:
                data_before = existing[0].model_dump()

        query = f"DELETE FROM {self.table_name} WHERE id = %s"
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query, (record_id,))
            if self.forensic:
                self._record_ghost_audit(
                    cursor=cursor,
                    action_type="DELETE",
                    record_id=record_id,
                    data_before=data_before,
                    data_after=None,
                    user_id=user_id,
                )
            conn.commit()

    def _default_value(self, field: str) -> Any:
        field_type = self.model.model_fields[field].annotation
        if field_type is str:
            return ""
        elif field_type is int:
            return 0
        elif field_type is bool:
            return False
        return None

    def get_paginated(
        self,
        limit: int = 10,
        offset: int = 0,
        order_by: Optional[str] = None,
        order_desc: bool = False,
    ) -> list[BaseModel]:
        validate_identifier(self.table_name)
        if order_by:
            validate_identifier(order_by)
            order_clause = f" ORDER BY {order_by} {'DESC' if order_desc else 'ASC'}"
        else:
            order_clause = ""

        query = f"SELECT * FROM {self.table_name}{order_clause} LIMIT %s OFFSET %s"
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query, (limit, offset))
            rows = cursor.fetchall()

        return [
            self.model(
                **{
                    key: (value if value is not None else self._default_value(key))
                    for key, value in zip(self.model.model_fields.keys(), row)
                }
            )
            for row in rows
        ]

    def get_page(self, page: int = 1, per_page: int = 10) -> list[BaseModel]:
        if page < 1:
            page = 1
        if per_page < 1:
            per_page = 10
        offset = (page - 1) * per_page
        return self.get_paginated(limit=per_page, offset=offset)

    def count(self) -> int:
        validate_identifier(self.table_name)
        query = f"SELECT COUNT(*) FROM {self.table_name}"
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            result = cursor.fetchone()
        return result[0] if result else 0

    def insert_many(self, data_list: list[BaseModel]) -> None:
        if not data_list:
            return
        data_dicts = [data.model_dump() for data in data_list]
        fields = ", ".join(data_dicts[0].keys())
        placeholders = ", ".join(["%s"] * len(data_dicts[0]))
        query = f"INSERT INTO {self.table_name} ({fields}) VALUES ({placeholders})"
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            for data_dict in data_dicts:
                values = tuple(data_dict.values())
                cursor.execute(query, values)
            conn.commit()

    def update_many(self, updates: list[tuple[BaseModel, int]]) -> int:
        if not updates:
            return 0
        validate_identifier(self.table_name)
        total_updated = 0
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            for data, record_id in updates:
                data_dict = data.model_dump()
                fields = ", ".join(f"{key} = %s" for key in data_dict)
                values = tuple(data_dict.values()) + (record_id,)
                query = f"UPDATE {self.table_name} SET {fields} WHERE id = %s"
                cursor.execute(query, values)
                total_updated += cursor.rowcount
            conn.commit()
        return total_updated

    def delete_many(self, record_ids: list[int]) -> int:
        if not record_ids:
            return 0
        validate_identifier(self.table_name)
        with get_connection(self.db_config) as conn:
            cursor = conn.cursor()
            for record_id in record_ids:
                query = f"DELETE FROM {self.table_name} WHERE id = %s"
                cursor.execute(query, (record_id,))
            conn.commit()
        return len(record_ids)

    def execute_transaction(self, operations: list[tuple[str, tuple]]) -> list[Any]:
        results = []
        try:
            with get_transaction(self.db_config) as txn:
                for query, values in operations:
                    result = txn.execute(query, values)
                    if result is not None:
                        results.append(result)
                txn.commit()
                logger.info(f"Transaction completed with {len(operations)} operations")
        except Exception as e:
            logger.error(f"Transaction failed: {e}")
            raise TransactionError(f"Transaction failed: {e}") from e
        return results

    def with_transaction(self, func: Callable[[Transaction], Any]) -> Any:
        try:
            with get_transaction(self.db_config) as txn:
                result = func(txn)
                txn.commit()
                logger.info("Transaction completed successfully")
                return result
        except Exception as e:
            logger.error(f"Transaction failed: {e}")
            raise TransactionError(f"Transaction failed: {e}") from e

    async def insert_async(self, data: BaseModel) -> None:
        data_dict = data.model_dump()
        fields = ", ".join(data_dict.keys())
        placeholders = ", ".join(["%s"] * len(data_dict))
        values = tuple(data_dict.values())
        query = f"INSERT INTO {self.table_name} ({fields}) VALUES ({placeholders})"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query, values)
            await conn.commit()

    async def get_all_async(self) -> list[BaseModel]:
        query = f"SELECT * FROM {self.table_name}"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query)
            rows = await cursor.fetchall()
        return [
            self.model(
                **{
                    key: (value if value is not None else self._default_value(key))
                    for key, value in zip(self.model.model_fields.keys(), row)
                }
            )
            for row in rows
        ]

    async def get_by_field_async(self, **filters) -> list[BaseModel]:
        if not filters:
            return await self.get_all_async()
        conditions = " AND ".join(f"{key} = %s" for key in filters)
        values = tuple(filters.values())
        query = f"SELECT * FROM {self.table_name} WHERE {conditions}"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query, values)
            rows = await cursor.fetchall()
        return [
            self.model(
                **{
                    key: (value if value is not None else self._default_value(key))
                    for key, value in zip(self.model.model_fields.keys(), row)
                }
            )
            for row in rows
        ]

    async def update_async(self, record_id: int, data: BaseModel) -> None:
        data_dict = data.model_dump()
        fields = ", ".join(f"{key} = %s" for key in data_dict)
        values = tuple(data_dict.values()) + (record_id,)
        query = f"UPDATE {self.table_name} SET {fields} WHERE id = %s"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query, values)
            await conn.commit()

    async def delete_async(self, record_id: int) -> None:
        query = f"DELETE FROM {self.table_name} WHERE id = %s"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query, (record_id,))
            await conn.commit()

    async def get_paginated_async(
        self,
        limit: int = 10,
        offset: int = 0,
        order_by: Optional[str] = None,
        order_desc: bool = False,
    ) -> list[BaseModel]:
        validate_identifier(self.table_name)
        if order_by:
            validate_identifier(order_by)
            order_clause = f" ORDER BY {order_by} {'DESC' if order_desc else 'ASC'}"
        else:
            order_clause = ""
        query = f"SELECT * FROM {self.table_name}{order_clause} LIMIT %s OFFSET %s"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query, (limit, offset))
            rows = await cursor.fetchall()
        return [
            self.model(
                **{
                    key: (value if value is not None else self._default_value(key))
                    for key, value in zip(self.model.model_fields.keys(), row)
                }
            )
            for row in rows
        ]

    async def get_page_async(self, page: int = 1, per_page: int = 10) -> list[BaseModel]:
        if page < 1:
            page = 1
        if per_page < 1:
            per_page = 10
        offset = (page - 1) * per_page
        return await self.get_paginated_async(limit=per_page, offset=offset)

    async def count_async(self) -> int:
        validate_identifier(self.table_name)
        query = f"SELECT COUNT(*) FROM {self.table_name}"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            await cursor.execute(query)
            result = await cursor.fetchone()
        return result[0] if result else 0

    async def insert_many_async(self, data_list: list[BaseModel]) -> None:
        if not data_list:
            return
        data_dicts = [data.model_dump() for data in data_list]
        fields = ", ".join(data_dicts[0].keys())
        placeholders = ", ".join(["%s"] * len(data_dicts[0]))
        query = f"INSERT INTO {self.table_name} ({fields}) VALUES ({placeholders})"
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            for data_dict in data_dicts:
                values = tuple(data_dict.values())
                await cursor.execute(query, values)
            await conn.commit()

    async def update_many_async(self, updates: list[tuple[BaseModel, int]]) -> int:
        if not updates:
            return 0
        validate_identifier(self.table_name)
        total_updated = 0
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            for data, record_id in updates:
                data_dict = data.model_dump()
                fields = ", ".join(f"{key} = %s" for key in data_dict)
                values = tuple(data_dict.values()) + (record_id,)
                query = f"UPDATE {self.table_name} SET {fields} WHERE id = %s"
                await cursor.execute(query, values)
                total_updated += cursor.rowcount
            await conn.commit()
        return total_updated

    async def delete_many_async(self, record_ids: list[int]) -> int:
        if not record_ids:
            return 0
        validate_identifier(self.table_name)
        conn = await get_async_connection(self.db_config)
        async with conn:
            cursor = await conn.cursor()
            for record_id in record_ids:
                query = f"DELETE FROM {self.table_name} WHERE id = %s"
                await cursor.execute(query, (record_id,))
            await conn.commit()
        return len(record_ids)

    async def execute_transaction_async(self, operations: list[tuple[str, tuple]]) -> list[Any]:
        results = []
        try:
            conn = await get_async_connection(self.db_config)
            async with conn:
                cursor = await conn.cursor()
                for query, values in operations:
                    await cursor.execute(query, values)
                    if cursor.description:
                        result = await cursor.fetchall()
                        results.append(result)
                await conn.commit()
                logger.info(f"Async transaction completed with {len(operations)} operations")
        except Exception as e:
            logger.error(f"Async transaction failed: {e}")
            raise TransactionError(f"Async transaction failed: {e}") from e
        return results

    async def with_transaction_async(self, func: Callable[[AsyncTransaction], Any]) -> Any:
        try:
            conn = await get_async_connection(self.db_config)
            async with conn:
                txn = AsyncTransaction(self.db_config)
                txn.conn = conn
                result = await func(txn)
                await txn.commit()
                logger.info("Async transaction completed successfully")
                return result
        except Exception as e:
            logger.error(f"Async transaction failed: {e}")
            raise TransactionError(f"Async transaction failed: {e}") from e


Repository = WMariaDB
