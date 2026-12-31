"""Strict MCP schemas. Keep wire names and string IDs intact across JSON clients."""

from __future__ import annotations

import re
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import SkipJsonSchema

APP_PATTERN = r"^[a-z0-9_-]{1,48}$"
AppName = Annotated[str, StringConstraints(pattern=APP_PATTERN)]
Text = Annotated[str, StringConstraints(min_length=1)]


def _mid(value: str) -> str:
    if int(value) >= 2**63 - 1:
        raise ValueError("MID is reserved or out of range")
    return value


def _operation_id(value: str) -> str:
    if len(value.encode("utf-8")) > 128:
        raise ValueError("Operation IDs must fit in 128 UTF-8 bytes")
    return value


def _schema_hash(value: str) -> str:
    # The Bus uses zero to disable filtering. Never silently broaden an exact search.
    if int(value) >= 2**64:
        raise ValueError("Expected a nonzero uint64 schema hash")
    return value


Mid = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$"), AfterValidator(_mid)]
SchemaHash = Annotated[
    str, StringConstraints(pattern=r"^[1-9][0-9]{0,19}$"), AfterValidator(_schema_hash)
]
OperationId = Annotated[Text, AfterValidator(_operation_id)]
Argv = Annotated[
    list[str], Field(max_length=255, description="Literal tokens, without the Module name.")
]
ModuleState = Literal[
    "queued", "starting", "running", "stopping", "restart_waiting", "stopped", "failed"
]
ParamType = Literal[
    "bool",
    "string",
    "float",
    "double",
    "int8",
    "uint8",
    "int16",
    "uint16",
    "int32",
    "uint32",
    "int64",
    "uint64",
]


class Arguments(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, alias_generator=to_camel
    )


class Discover(Arguments):
    app: AppName | None = Field(default=None, description="One exact name, or omit to discover.")


class Target(Arguments):
    app: AppName
    app_instance_id: Text = Field(description="Use appInstanceId from vinc_discover for this App.")


class Page(Target):
    cursor: Text | None = Field(
        default=None, description="Use next unchanged with the same filters."
    )


class Types(Page):
    include_system: bool = False


class Modules(Types):
    mid: Mid | None = None
    name: Text | None = None
    type: Text | None = None
    state: ModuleState | None = None


class Module(Target):
    mid: Mid


class Commands(Page):
    mid: Mid


class Search(Page):
    search: str | None = None


class Topics(Search):
    model_config = ConfigDict(json_schema_extra={"not": {"required": ["search", "prefix"]}})
    # Only omission selects the default. An explicit null must never widen a lookup.
    prefix: Text | SkipJsonSchema[None] = Field(
        default_factory=lambda: None,
        description="Nonempty, case-sensitive start of the full Topic name. Omit search.",
    )
    schema_hash: SchemaHash | None = Field(
        default=None, alias="schema", description="Exact nonzero schema hash as a decimal string."
    )

    @model_validator(mode="after")
    def validate_filters(self) -> Self:
        if "prefix" not in self.model_fields_set:
            return self
        if "search" in self.model_fields_set:
            raise ValueError("Choose either prefix or search")
        if self.prefix is None or "\0" in self.prefix:
            raise ValueError("Expected a nonempty Topic prefix without NUL")
        return self


class Endpoints(Page):
    topic: Text


class Topic(Target):
    topic: Text


class Activity(Topic):
    sample_ms: int = Field(default=500, ge=100, le=2000, description="Delay between two samples.")


class Param(Target):
    name: Text = Field(description="Fully qualified Param name, e.g. camera.gain.")


class Operation(Target):
    operation_id: OperationId
    wait_seconds: int = Field(
        default=0, ge=0, le=30, description="0 for one poll. Never resubmits."
    )


class Write(Target):
    operation_id: OperationId = Field(
        description="Record a fresh unique ID before submitting. Poll this ID if interrupted."
    )


class Start(Write):
    type: Text
    args: Argv = Field(default_factory=list)


class Stop(Write):
    mid: Mid


class Command(Stop):
    args: Argv


class SetParam(Write):
    name: Text
    type: ParamType
    value: bool | int | float | str = Field(
        description="Match the declared type. Use decimal strings for int64/uint64."
    )

    @model_validator(mode="after")
    def validate_value(self) -> Self:
        value = self.value
        if self.type == "bool":
            valid = type(value) is bool
        elif self.type == "string":
            valid = isinstance(value, str)
        elif self.type in ("float", "double"):
            valid = type(value) in (float, int) or value in ("nan", "inf", "-inf")
        else:
            # Do not let a JS client's rounding of a JSON number change a 64-bit write.
            bits = int(self.type.split("int")[1])
            signed = self.type.startswith("int")
            if bits == 64:
                if not isinstance(value, str) or not re.fullmatch(r"0|-?[1-9][0-9]{0,19}", value):
                    raise ValueError("Use a decimal string for int64/uint64")
                value = int(value)
            limit = 1 << (bits - int(signed))
            valid = type(value) is int and (0 <= value < limit or signed and -limit <= value < 0)

        if not valid:
            raise ValueError("Value does not match the Param type or is out of range")
        return self
