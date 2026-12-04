"""Go 製 `unit` とのブリッジ。

matkit は単位換算を実装しない。`unit normalize --batch` に JSON 行を渡し、
結果（十進文字列）をそのまま保存する。次元検証・qualifier・範囲の解釈は
すべて `unit` の責務であり、matkit はそのエラーコードを検証結果へ引き継ぐ。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from matkit.errors import ToolError
from matkit.models import ToolInfo

INSTALL_HINT = "go install github.com/mame7743/unit/cmd/unit@latest"


@dataclass(frozen=True)
class NormalizeRequest:
    """`unit normalize --batch` の 1 行。"""

    id: str
    value: str
    property: str
    from_unit: str | None = None
    to_unit: str | None = None

    def to_record(self) -> dict[str, str]:
        record = {"id": self.id, "value": self.value, "property": self.property}
        if self.from_unit:
            record["from_unit"] = self.from_unit
        if self.to_unit:
            record["to_unit"] = self.to_unit
        return record


@dataclass(frozen=True)
class NormalizeOutcome:
    """1 行分の結果。失敗時は error_code / error_message が入る。"""

    id: str
    ok: bool
    qualifier: str | None = None
    values: tuple[str, ...] = ()
    unit: str | None = None
    name: str | None = None
    raw: str | None = None
    error_code: str | None = None
    error_message: str | None = None

    @property
    def as_request_value(self) -> str:
        return " ".join(self.values)


class UnitBridge:
    """`unit` 実行ファイルの薄いラッパー。"""

    def __init__(self, binary: str | Path, *, timeout_s: float = 60.0) -> None:
        self.binary = str(binary)
        self.timeout_s = timeout_s
        self._properties: list[dict[str, str]] | None = None

    # --- 検出 ---
    @classmethod
    def discover(cls, explicit: str | None = None, *, timeout_s: float = 60.0) -> UnitBridge:
        if explicit:
            candidate = Path(explicit).expanduser()
            if not candidate.exists():
                raise ToolError(
                    f"unit binary not found: {candidate}",
                    hint=f"MATKIT_UNIT に実行ファイルのパスを指定するか、{INSTALL_HINT}",
                )
            return cls(candidate, timeout_s=timeout_s)
        found = shutil.which("unit")
        if not found:
            raise ToolError(
                "the `unit` command is required for normalization but was not found in PATH",
                hint=f"{INSTALL_HINT} / or set MATKIT_UNIT to the binary path",
            )
        return cls(found, timeout_s=timeout_s)

    # --- 呼び出し ---
    def _run(
        self, args: list[str], stdin_text: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(  # noqa: S603 - 実行ファイルは利用者が指定する
                [self.binary, *args],
                input=stdin_text,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ToolError(f"cannot execute unit: {self.binary}", hint=INSTALL_HINT) from exc
        except subprocess.TimeoutExpired as exc:
            raise ToolError(f"unit timed out after {self.timeout_s}s: {' '.join(args)}") from exc

    def probe(self) -> list[dict[str, str]]:
        """`unit properties --json` で能力を確認する。

        古い `unit`（normalize サブコマンドを持たない版）を明確に弾くための入口。
        """
        if self._properties is not None:
            return self._properties
        result = self._run(["properties", "--json"])
        if result.returncode != 0:
            raise ToolError(
                "`unit properties --json` failed: the installed unit lacks the normalize "
                "subcommand used by matkit",
                hint=f"update unit: {INSTALL_HINT}",
            )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise ToolError(f"unit properties returned invalid JSON: {exc}") from exc
        if not isinstance(payload, list) or not payload:
            raise ToolError("unit properties returned an empty property table", hint=INSTALL_HINT)
        self._properties = payload
        return payload

    def tool_info(self) -> ToolInfo:
        properties = self.probe()
        canonical = json.dumps(properties, sort_keys=True, separators=(",", ":"))
        return ToolInfo(
            name="unit",
            path=self.binary,
            catalog_sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            properties_url=None,
        )

    def property_keys(self) -> set[str]:
        return {str(p["key"]) for p in self.probe()}

    def property_table(self) -> dict[str, dict[str, str]]:
        return {str(p["key"]): p for p in self.probe()}

    def convert(self, value: str, from_unit: str, to_unit: str) -> str:
        """``unit <value> <from> <to>`` で単発変換し、数値部分を返す。

        温度のように物性キーを経由しない換算（例: ``20 °C`` → ``K``）で使う。
        """
        result = self._run([value, from_unit, to_unit])
        if result.returncode != 0:
            raise ToolError(
                f"unit could not convert {value} {from_unit} to {to_unit}: "
                f"{result.stderr.strip() or 'no stderr'}"
            )
        text = result.stdout.strip()
        number, _, _unit = text.partition(" ")
        if not number:
            raise ToolError(f"unexpected unit output: {text!r}")
        return number

    def normalize_many(self, requests: list[NormalizeRequest]) -> dict[str, NormalizeOutcome]:
        """まとめて正規化する。入力順・重複 id はそのまま尊重する。"""
        if not requests:
            return {}
        stdin_text = (
            "\n".join(json.dumps(r.to_record(), ensure_ascii=False) for r in requests) + "\n"
        )
        result = self._run(["normalize", "--batch", "--json"], stdin_text=stdin_text)
        outcomes: dict[str, NormalizeOutcome] = {}
        parse_errors: list[str] = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                parse_errors.append(line)
                continue
            outcome = _outcome_from_payload(payload)
            outcomes[outcome.id] = outcome
        if not outcomes and result.returncode != 0:
            raise ToolError(
                "unit normalize produced no output "
                f"(exit {result.returncode}): {result.stderr.strip() or 'no stderr'}",
                hint=INSTALL_HINT,
            )
        missing = [r.id for r in requests if r.id not in outcomes]
        if missing:
            raise ToolError(
                "unit normalize did not return results for "
                f"{len(missing)} record(s): {', '.join(missing[:5])}"
                + (f" (unparsable lines: {len(parse_errors)})" if parse_errors else "")
            )
        return outcomes

    def resolve_target_unit(self, property_key: str) -> str | None:
        """物性キーの保存単位（`unit` の物性表が唯一の情報源）。"""
        return self.property_table().get(property_key, {}).get("unit")


def _outcome_from_payload(payload: dict[str, object]) -> NormalizeOutcome:
    record_id = str(payload.get("id", ""))
    error = payload.get("error")
    if isinstance(error, dict):
        return NormalizeOutcome(
            id=record_id,
            ok=False,
            error_code=str(error.get("code", "error")),
            error_message=str(error.get("message", "")),
        )
    values = payload.get("values")
    if not isinstance(values, list) or not values:
        return NormalizeOutcome(
            id=record_id,
            ok=False,
            error_code="invalid_tool_output",
            error_message="unit normalize returned no values",
        )
    return NormalizeOutcome(
        id=record_id,
        ok=True,
        qualifier=str(payload.get("qualifier", "exact")),
        values=tuple(str(v) for v in values),
        unit=str(payload.get("unit", "")),
        name=payload.get("name") and str(payload["name"]),
        raw=payload.get("raw") and str(payload["raw"]),
    )
