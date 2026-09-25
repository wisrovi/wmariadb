from typing import Any


def get_sql_type(field: Any) -> str:
    if isinstance(field, str):
        mapping = {"int": "INTEGER", "str": "VARCHAR(255)", "float": "FLOAT", "bool": "TINYINT(1)"}
        return mapping.get(field.lower(), "TEXT")

    annotation = getattr(field, "annotation", field)
    type_mapping = {int: "INTEGER", str: "VARCHAR(255)", float: "FLOAT", bool: "TINYINT(1)"}
    sql_type = type_mapping.get(annotation, "TEXT")
    constraints = []
    description = (getattr(field, "description", "") or "").lower()
    if "primary" in description:
        constraints.append("PRIMARY KEY")
    if "unique" in description:
        constraints.append("UNIQUE")
    if "not null" in description:
        constraints.append("NOT NULL")
    return f"{sql_type} {' '.join(constraints)}".strip()


map_pydantic_to_sql = get_sql_type
