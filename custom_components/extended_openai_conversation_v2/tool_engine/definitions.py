"""Declarative definitions of Extended tools exposed to the LLM.

These definitions are intentionally simple JSON-schema-like dicts so they can
be converted both to Home Assistant LLM tools and to OpenAI function tools.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass(frozen=True)
class ExtendedToolDefinition:
    """Definition of a single Extended tool."""

    name: str
    description: str
    parameters: Dict[str, Any]


def _call_service_definition() -> ExtendedToolDefinition:
    """Tool for calling Home Assistant services.

    This is conceptually similar to the legacy `execute_services` function from
    the original extended integration, but simplified to a single call.
    """

    return ExtendedToolDefinition(
        name="extended_call_service",
        description=(
            "Call a Home Assistant service to control devices, scenes or other "
            "entities. Use this ONLY when the user explicitly asks to change "
            "the state of something (turn on/off, set brightness, etc.)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "The Home Assistant domain of the service "
                    "(e.g. 'light', 'switch', 'climate').",
                },
                "service": {
                    "type": "string",
                    "description": "The service name to call within the "
                    "selected domain (e.g. 'turn_on', 'turn_off').",
                },
                "entity_id": {
                    "type": "string",
                    "description": "The target entity_id, taken from the list "
                    "of known Home Assistant entities.",
                },
                "data": {
                    "type": "object",
                    "description": (
                        "Optional extra service data (e.g. brightness, "
                        "temperature)."
                    ),
                    "additionalProperties": True,
                },
            },
            "required": ["domain", "service"],
            "additionalProperties": False,
        },
    )


def _history_definition() -> ExtendedToolDefinition:
    """Tool for retrieving simple state history."""

    return ExtendedToolDefinition(
        name="extended_get_history",
        description=(
            "Retrieve historical state data of one or more entities from "
            "Home Assistant's recorder history."
        ),
        parameters={
            "type": "object",
            "properties": {
                "entity_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of entity_ids to fetch history for.",
                },
                "start_time": {
                    "type": "string",
                    "description": (
                        "ISO8601 start datetime (e.g. "
                        "'2024-01-01T10:00:00+00:00'). "
                        "If omitted, defaults to 24 hours before now."
                    ),
                },
                "end_time": {
                    "type": "string",
                    "description": (
                        "ISO8601 end datetime. If omitted, defaults to "
                        "start_time + 24 hours."
                    ),
                },
                "minimal_response": {
                    "type": "boolean",
                    "description": (
                        "If true, only essential fields are returned to "
                        "reduce payload size."
                    ),
                },
                "no_attributes": {
                    "type": "boolean",
                    "description": (
                        "If true, attributes are not included in the history "
                        "response."
                    ),
                },
                "significant_changes_only": {
                    "type": "boolean",
                    "description": (
                        "If true, only significant state changes are returned."
                    ),
                },
            },
            "required": ["entity_ids"],
            "additionalProperties": False,
        },
    )


def _fetch_url_definition() -> ExtendedToolDefinition:
    """Tool for fetching data from external HTTP endpoints.

    This is a higher level wrapper over the REST/scrape patterns from the
    legacy integration, focused on JSON APIs for now.
    """

    return ExtendedToolDefinition(
        name="extended_fetch_url",
        description=(
            "Perform an HTTP request to an external API or URL and return the "
            "response (usually JSON). Use this to look up information that is "
            "not available inside Home Assistant."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The absolute URL to fetch (https recommended).",
                },
                "method": {
                    "type": "string",
                    "description": "HTTP method to use (GET, POST, PUT, DELETE).",
                    "enum": ["GET", "POST", "PUT", "DELETE"],
                },
                "headers": {
                    "type": "object",
                    "description": "Optional HTTP headers.",
                    "additionalProperties": {"type": "string"},
                },
                "params": {
                    "type": "object",
                    "description": "Optional query string parameters.",
                    "additionalProperties": {"type": "string"},
                },
                "body": {
                    "type": ["object", "string", "null"],
                    "description": (
                        "Optional JSON body (object) or raw string payload "
                        "for POST/PUT requests."
                    ),
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    )


def _create_automation_definition() -> ExtendedToolDefinition:
    """Tool for creating a simple automation from YAML.

    The heavy lifting is delegated to the adapter so the LLM only needs to
    provide a valid YAML string.
    """

    return ExtendedToolDefinition(
        name="extended_create_automation",
        description=(
            "Create a new Home Assistant automation from a YAML configuration. "
            "Use devices and entities that already exist in the system."
        ),
        parameters={
            "type": "object",
            "properties": {
                "automation_yaml": {
                    "type": "string",
                    "description": (
                        "A valid Home Assistant automation in YAML format. "
                        "Newline characters MUST be encoded as \\n."
                    ),
                }
            },
            "required": ["automation_yaml"],
            "additionalProperties": False,
        },
    )


def get_extended_tool_definitions() -> List[ExtendedToolDefinition]:
    """Return the list of all Extended tools supported by this integration."""

    return [
        _call_service_definition(),
        _history_definition(),
        _fetch_url_definition(),
        _create_automation_definition(),
    ]


def get_extended_tool_names() -> List[str]:
    """Convenience helper returning only tool names."""

    return [tool.name for tool in get_extended_tool_definitions()]


