"""YAML loader for legacy-style function specifications.

This module parses the YAML provided in the `functions` option for the
conversation subentry. The format is intentionally compatible with the
original `extended_openai_conversation` integration:

- A top-level list of mappings.
- Each mapping has:
  - `spec`: OpenAI/LLM-visible function specification.
  - `function`: backend configuration, including `type` and executor-specific
    settings.

We keep the structure as a plain list[dict[str, Any]] so it can be consumed
both by the OpenAI tool declarations and by the execution engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List

import yaml
from homeassistant.exceptions import HomeAssistantError


@dataclass
class FunctionConfig:
    """Parsed configuration of a single function/tool."""

    spec: dict[str, Any]
    function: dict[str, Any]


def load_functions(raw: str | None) -> List[FunctionConfig]:
    """Parse YAML functions configuration into a structured list.

    The function is intentionally lenient: if the YAML is empty or invalid
    at the top level, it returns an empty list rather than failing the whole
    conversation. Detailed validation is deferred to the executor layer.
    """

    if not raw:
        return []

    try:
        loaded = yaml.safe_load(raw)
    except yaml.YAMLError as err:
        raise HomeAssistantError(f"Failed to parse functions YAML: {err}") from err

    if loaded is None:
        return []

    if not isinstance(loaded, list):
        raise HomeAssistantError("Functions configuration must be a YAML list")

    functions: List[FunctionConfig] = []

    for idx, item in enumerate(loaded):
        if not isinstance(item, dict):
            raise HomeAssistantError(
                f"Each function entry must be a mapping (index {idx})"
            )
        spec = item.get("spec")
        function_cfg = item.get("function")
        if not isinstance(spec, dict) or not isinstance(function_cfg, dict):
            raise HomeAssistantError(
                f"Each function entry must contain 'spec' and 'function' mappings (index {idx})"
            )

        functions.append(FunctionConfig(spec=spec, function=function_cfg))

    return functions


