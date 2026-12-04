"""matkit - 材料物性値の収集・抽出・検証・分析ツールキット。

CLI と Python API の両方から利用できる。数値計算と単位変換は決定論的に行い、
単位変換・正規化は Go 製 ``unit`` に委譲する。
"""

from matkit.models import (
    SCHEMA_VERSION,
    MaterialDocument,
    PropertyRecord,
    RawRecord,
)

__all__ = [
    "SCHEMA_VERSION",
    "MaterialDocument",
    "PropertyRecord",
    "RawRecord",
    "__version__",
]

__version__ = "0.1.0"
