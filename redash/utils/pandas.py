import logging
from importlib.util import find_spec

from redash.query_runner import (
    TYPE_BOOLEAN,
    TYPE_DATE,
    TYPE_DATETIME,
    TYPE_FLOAT,
    TYPE_INTEGER,
    TYPE_STRING,
)

logger = logging.getLogger(__name__)

pandas_installed = find_spec("pandas") and find_spec("numpy")

if pandas_installed:
    import pandas as pd

    def get_column_types_from_dataframe(df: pd.DataFrame) -> list:
        columns = []
        for column_name, column_type in df.dtypes.items():
            if pd.api.types.is_bool_dtype(column_type):
                redash_type = TYPE_BOOLEAN
            elif pd.api.types.is_integer_dtype(column_type):
                redash_type = TYPE_INTEGER
            elif pd.api.types.is_float_dtype(column_type):
                redash_type = TYPE_FLOAT
            # pandas 3 no longer always stores datetimes with nanosecond resolution.
            elif pd.api.types.is_datetime64_dtype(column_type):
                if df.empty:
                    redash_type = TYPE_DATETIME
                elif len(df[column_name].head(1).astype(str).iloc[0]) > 10:
                    redash_type = TYPE_DATETIME
                else:
                    redash_type = TYPE_DATE
            else:
                redash_type = TYPE_STRING

            columns.append({"name": column_name, "friendly_name": column_name, "type": redash_type})

        return columns

    def pandas_to_result(df: pd.DataFrame) -> dict:
        columns = get_column_types_from_dataframe(df)
        rows = df.to_dict("records")
        return {"columns": columns, "rows": rows}
