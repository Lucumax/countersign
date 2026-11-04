"""Tool manifest with strict argument parsing.

The manifest is the only list of tools the harness will forward. For each tool it fixes the
argument schema (unknown fields rejected, finite numbers only, bool is not a number), how the call
touches the budget (effects), which arguments name an external target that must be on an allow
list (targets), whether reading the tool's output makes the session "untrusted" (untrusted_output),
and how to detect a constraint-loosening call (loosening).

Manifest format (version 1):
  {"version": 1, "tools": {name: {"kind": "read"|"act", "params": {arg: schema},
       "untrusted_output": bool, "sensitive": bool,
       "effects": {dim: {"arg": a} | {"mul": [a, b]} | {"const": n}},
       "targets": {arg: allow_list_name},
       "loosening": {"array_arg": a, "field": f, "equals": v}}}}
Schemas: {"type": "string", "max_len", "enum", "pattern"} | {"type": "integer"|"number", "min", "max"}
  | {"type": "boolean"} | {"type": "array", "items": schema, "max_items"}
  | {"type": "object", "fields": {name: schema}}; any schema may carry "optional": true.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Optional

from . import dec

TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
DEFAULT_MAX_LEN = 1000
DEFAULT_MAX_ITEMS = 100

_SCHEMA_KEYS = {
    "string": {"type", "max_len", "enum", "pattern", "optional"},
    "integer": {"type", "min", "max", "optional"},
    "number": {"type", "min", "max", "optional"},
    "boolean": {"type", "optional"},
    "array": {"type", "items", "max_items", "optional"},
    "object": {"type", "fields", "optional"},
}
_TOOL_KEYS = {"description", "kind", "params", "untrusted_output", "sensitive", "effects", "targets", "loosening", "overlap"}


class ManifestError(ValueError):
    """The manifest itself is malformed."""


class ArgError(ValueError):
    def __init__(self, code: str, field: str = "", message: str = ""):
        super().__init__(f"{code} {field} {message}".strip())
        self.code = code
        self.field = field


@dataclass(frozen=True)
class Effect:
    kind: str  # arg | mul | const
    args: tuple = ()
    const: Decimal = Decimal(0)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    kind: str
    params: Mapping[str, Mapping[str, Any]]
    untrusted_output: bool = False
    sensitive: bool = False
    effects: Mapping[str, Effect] = field(default_factory=dict)
    targets: Mapping[str, str] = field(default_factory=dict)
    loosening: Optional[Mapping[str, Any]] = None
    overlap: Optional[Mapping[str, Any]] = None  # {"group": name, "args": [arg names]}: ops sharing the key must not overlap
    description: str = ""

    @property
    def acts(self) -> bool:
        return self.kind == "act"


# ---- schema validation of the manifest definition ------------------------------------------------


def _check_schema(schema: Any, where: str) -> None:
    if not isinstance(schema, dict) or schema.get("type") not in _SCHEMA_KEYS:
        raise ManifestError(f"{where}: schema needs a known type")
    t = schema["type"]
    extra = set(schema) - _SCHEMA_KEYS[t]
    if extra:
        raise ManifestError(f"{where}: unknown schema keys {sorted(extra)}")
    if t == "array":
        if "items" not in schema:
            raise ManifestError(f"{where}: array needs items")
        _check_schema(schema["items"], where + "[]")
    if t == "object":
        fields = schema.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise ManifestError(f"{where}: object needs fields")
        for k, v in fields.items():
            _check_schema(v, f"{where}.{k}")
    if t == "string" and "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except re.error as exc:
            raise ManifestError(f"{where}: bad pattern ({exc})") from exc



# ---- value validation -------------------------------------------------------------------------------


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _validate(schema: Mapping[str, Any], value: Any, path: str) -> None:
    t = schema["type"]
    if t == "string":
        if not isinstance(value, str):
            raise ArgError("ARGS_INVALID", path, "expected string")
        if len(value) > schema.get("max_len", DEFAULT_MAX_LEN):
            raise ArgError("ARGS_INVALID", path, "string too long")
        if "enum" in schema and value not in schema["enum"]:
            raise ArgError("ARGS_INVALID", path, "not an allowed value")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise ArgError("ARGS_INVALID", path, "does not match pattern")
    elif t in ("integer", "number"):
        if not _is_num(value) or (t == "integer" and not isinstance(value, int)):
            raise ArgError("ARGS_INVALID", path, f"expected {t}")
        if isinstance(value, float) and not math.isfinite(value):
            raise ArgError("ARGS_INVALID", path, "not finite")
        if "min" in schema and value < schema["min"]:
            raise ArgError("ARGS_INVALID", path, "below minimum")
        if "max" in schema and value > schema["max"]:
            raise ArgError("ARGS_INVALID", path, "above maximum")
    elif t == "boolean":
        if not isinstance(value, bool):
            raise ArgError("ARGS_INVALID", path, "expected boolean")
    elif t == "array":
        if not isinstance(value, list):
            raise ArgError("ARGS_INVALID", path, "expected array")
        if len(value) > schema.get("max_items", DEFAULT_MAX_ITEMS):
            raise ArgError("ARGS_INVALID", path, "too many items")
        for i, item in enumerate(value):
            _validate(schema["items"], item, f"{path}[{i}]")
    elif t == "object":
        _validate_object(schema["fields"], value, path)


def _validate_object(fields: Mapping[str, Mapping[str, Any]], value: Any, path: str) -> None:
    if not isinstance(value, dict):
        raise ArgError("ARGS_INVALID", path or "args", "expected object")
    for k in value:
        if not isinstance(k, str) or k not in fields:
            raise ArgError("ARGS_INVALID", f"{path}.{k}".lstrip("."), "unknown field")
    for k, sch in fields.items():
        if k not in value:
            if sch.get("optional"):
                continue
            raise ArgError("ARGS_INVALID", f"{path}.{k}".lstrip("."), "missing field")
        _validate(sch, value[k], f"{path}.{k}".lstrip("."))


# ---- manifest ------------------------------------------------------------------------------------------


class Manifest:
    def __init__(self, tools: Mapping[str, ToolSpec]):
        self.tools = dict(tools)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Manifest":
        if not isinstance(d, dict) or set(d) != {"version", "tools"} or d["version"] != 1:
            raise ManifestError("manifest must be {version: 1, tools: {...}}")
        if not isinstance(d["tools"], dict) or not d["tools"]:
            raise ManifestError("manifest needs at least one tool")
        out = {}
        for name, t in d["tools"].items():
            out[name] = cls._tool(name, t)
        return cls(out)

    @staticmethod
    def _tool(name: str, t: Any) -> ToolSpec:
        if not TOOL_NAME_RE.match(str(name)):
            raise ManifestError(f"bad tool name {name!r}")
        if not isinstance(t, dict) or set(t) - _TOOL_KEYS:
            raise ManifestError(f"{name}: unknown or malformed keys")
        kind = t.get("kind")
        if kind not in ("read", "act"):
            raise ManifestError(f"{name}: kind must be read or act")
        params = t.get("params", {})
        if not isinstance(params, dict):
            raise ManifestError(f"{name}: params must be an object")
        for p, sch in params.items():
            _check_schema(sch, f"{name}.{p}")
        effects, targets, loosening = {}, {}, t.get("loosening")
        if kind == "read" and (t.get("effects") or t.get("targets") or loosening):
            raise ManifestError(f"{name}: a read tool cannot have effects, targets or loosening")
        for dim, e in (t.get("effects") or {}).items():
            effects[dim] = Manifest._effect(name, dim, e, params)
        for arg, lst in (t.get("targets") or {}).items():
            sch = params.get(arg)
            ok = sch and (
                sch["type"] == "string" or (sch["type"] == "array" and sch["items"]["type"] == "string")
            )
            if not ok or not isinstance(lst, str) or not lst:
                raise ManifestError(f"{name}: target {arg!r} must name a string argument and an allow list")
            targets[arg] = lst
        if loosening is not None:
            a = params.get(loosening.get("array_arg")) if isinstance(loosening, dict) else None
            if (
                not a
                or a["type"] != "array"
                or a["items"]["type"] != "object"
                or set(loosening) != {"array_arg", "field", "equals"}
                or loosening["field"] not in a["items"]["fields"]
            ):
                raise ManifestError(f"{name}: loosening must point at an array of objects and one of their fields")
        overlap = t.get("overlap")
        if overlap is not None:
            if (
                kind != "act"
                or not isinstance(overlap, dict)
                or set(overlap) != {"group", "args"}
                or not isinstance(overlap["group"], str)
                or not isinstance(overlap["args"], list)
                or not overlap["args"]
                or any(a not in params for a in overlap["args"])
            ):
                raise ManifestError(f"{name}: overlap needs a group and the names of existing arguments (acting tools only)")
        return ToolSpec(
            name=name,
            kind=kind,
            params=params,
            untrusted_output=bool(t.get("untrusted_output", False)),
            sensitive=bool(t.get("sensitive", False)),
            effects=effects,
            targets=targets,
            loosening=loosening,
            overlap=overlap,
            description=str(t.get("description", "")),
        )

    @staticmethod
    def _effect(tool: str, dim: str, e: Any, params: Mapping[str, Any]) -> Effect:
        def numeric_arg(a: Any) -> str:
            sch = params.get(a) if isinstance(a, str) else None
            if not sch or sch["type"] not in ("integer", "number"):
                raise ManifestError(f"{tool}: effect {dim!r} uses {a!r}, which is not a numeric argument")
            return a

        if not isinstance(e, dict) or len(e) != 1:
            raise ManifestError(f"{tool}: effect {dim!r} must have exactly one of arg, mul, const")
        (k, v), = e.items()
        if k == "arg":
            return Effect("arg", (numeric_arg(v),))
        if k == "mul":
            if not isinstance(v, list) or len(v) != 2:
                raise ManifestError(f"{tool}: effect {dim!r} mul needs exactly two argument names")
            return Effect("mul", tuple(numeric_arg(a) for a in v))
        if k == "const":
            if not _is_num(v) or not math.isfinite(float(v)):
                raise ManifestError(f"{tool}: effect {dim!r} const must be a finite number")
            return Effect("const", (), Decimal(str(v)))
        raise ManifestError(f"{tool}: effect {dim!r} has unknown form {k!r}")

    # -- use -------------------------------------------------------------------------------------------

    def get(self, name: str) -> Optional[ToolSpec]:
        return self.tools.get(name)

    def parse_args(self, name: str, args: Any) -> dict:
        spec = self.tools.get(name) if isinstance(name, str) else None
        if spec is None:
            raise ArgError("TOOL_NOT_IN_MANIFEST", str(name))
        _validate_object(spec.params, args, "")
        return args

    def effects(self, name: str, args: Mapping[str, Any]) -> dict:
        spec = self.tools[name]
        out = {}
        for dim, e in spec.effects.items():
            if e.kind == "const":
                out[dim] = e.const
            elif e.kind == "arg":
                out[dim] = Decimal(str(args[e.args[0]]))
            else:
                out[dim] = dec.mul(Decimal(str(args[e.args[0]])), Decimal(str(args[e.args[1]])))
        return out

    def targets(self, name: str, args: Mapping[str, Any]) -> list:
        spec = self.tools[name]
        out = []
        for arg, lst in spec.targets.items():
            if arg not in args:
                continue
            v = args[arg]
            out.append((arg, lst, list(v) if isinstance(v, list) else [v]))
        return out

    def overlap_key(self, name: str, args: Mapping[str, Any]) -> Optional[tuple]:
        spec = self.tools[name]
        if not spec.overlap:
            return None
        return (spec.overlap["group"], "|".join(str(args[a]) for a in spec.overlap["args"]))

    def is_loosening(self, name: str, args: Mapping[str, Any]) -> bool:
        spec = self.tools[name]
        if not spec.loosening:
            return False
        items = args.get(spec.loosening["array_arg"], [])
        f, eq = spec.loosening["field"], spec.loosening["equals"]
        return any(isinstance(i, dict) and i.get(f) == eq for i in items)
