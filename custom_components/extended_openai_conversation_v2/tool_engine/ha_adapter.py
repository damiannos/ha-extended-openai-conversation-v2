"""Home Assistant adapter for Extended tools.

This module contains thin, focused helpers that translate high-level tool
intent (call a service, read history, fetch a URL, create an automation)
into concrete Home Assistant API calls.
"""

from __future__ import annotations

from datetime import timedelta
import json
from typing import Any, Dict, List
from urllib.parse import urlparse

import httpx

from homeassistant.components import recorder
from homeassistant.components.automation import config as automation_config
from homeassistant.config import AUTOMATION_CONFIG_PATH
from homeassistant.const import SERVICE_RELOAD
from homeassistant.core import HomeAssistant, ServiceNotFound
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.template import Template
import homeassistant.util.dt as dt_util


async def async_call_service(hass: HomeAssistant, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Call a Home Assistant service.

    Expected arguments:
    - domain: str
    - service: str
    - entity_id: Optional[str]
    - data: Optional[dict]
    """

    domain = arguments.get("domain")
    service = arguments.get("service")
    if not domain or not service:
        raise HomeAssistantError("Both 'domain' and 'service' are required.")

    service_data: Dict[str, Any] = dict(arguments.get("data") or {})
    entity_id = arguments.get("entity_id")
    if entity_id:
        service_data.setdefault("entity_id", entity_id)

    if not hass.services.has_service(domain, service):
        raise ServiceNotFound(domain, service)

    try:
        await hass.services.async_call(
            domain=domain,
            service=service,
            service_data=service_data,
        )
    except HomeAssistantError as err:
        raise HomeAssistantError(f"Error calling service {domain}.{service}: {err}") from err

    return {"success": True}


async def async_get_history(hass: HomeAssistant, arguments: Dict[str, Any]) -> List[List[Dict[str, Any]]]:
    """Retrieve state history for one or more entities.

    This mirrors the capabilities of the legacy get_history native function,
    but keeps the interface slightly simpler.
    """

    entity_ids: List[str] = arguments.get("entity_ids") or []
    if not entity_ids:
        raise HomeAssistantError("At least one 'entity_ids' entry is required.")

    start_time_str: str | None = arguments.get("start_time")
    end_time_str: str | None = arguments.get("end_time")
    include_start_time_state: bool = arguments.get("include_start_time_state", True)
    significant_changes_only: bool = arguments.get("significant_changes_only", True)
    minimal_response: bool = arguments.get("minimal_response", True)
    no_attributes: bool = arguments.get("no_attributes", True)

    now = dt_util.utcnow()
    one_day = timedelta(days=1)

    if start_time_str:
        start_time = _parse_datetime(start_time_str, "start_time not valid")
    else:
        start_time = now - one_day

    if end_time_str:
        end_time = _parse_datetime(end_time_str, "end_time not valid")
    else:
        end_time = start_time + one_day

    with recorder.util.session_scope(hass=hass, read_only=True) as session:
        result = await recorder.get_instance(hass).async_add_executor_job(
            recorder.history.get_significant_states_with_session,
            hass,
            session,
            start_time,
            end_time,
            entity_ids,
            None,
            include_start_time_state,
            significant_changes_only,
            minimal_response,
            no_attributes,
        )

    # recorder returns mapping entity_id -> list[State|dict]; normalise to list[list[dict]]
    serialised: List[List[Dict[str, Any]]] = []
    for states in result.values():
        entity_list: List[Dict[str, Any]] = []
        for state in states:
            if hasattr(state, "as_dict"):
                entity_list.append(state.as_dict())
            else:
                entity_list.append(dict(state))
        serialised.append(entity_list)

    return serialised


def _parse_datetime(value: str, error_msg: str):
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        raise HomeAssistantError(error_msg)
    return dt_util.as_utc(parsed)


async def async_fetch_url(hass: HomeAssistant, arguments: Dict[str, Any]) -> Any:
    """Fetch data from an external HTTP endpoint.

    This is intentionally conservative: only http/https URLs are allowed and
    the response body is returned as either JSON (if possible) or text.
    """

    url = arguments.get("url")
    if not url:
        raise HomeAssistantError("'url' is required for extended_fetch_url")

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HomeAssistantError("Only http and https URLs are allowed.")

    method: str = (arguments.get("method") or "GET").upper()
    headers: Dict[str, str] = arguments.get("headers") or {}
    params: Dict[str, str] = arguments.get("params") or {}
    body = arguments.get("body")

    client: httpx.AsyncClient = get_async_client(hass)

    try:
        response = await client.request(
            method,
            url,
            headers=headers,
            params=params,
            json=body if isinstance(body, (dict, list)) else None,
            content=body if isinstance(body, str) else None,
            timeout=30,
        )
    except httpx.HTTPError as err:
        raise HomeAssistantError(f"HTTP error while fetching {url}: {err}") from err

    content_type = response.headers.get("Content-Type", "")
    text = response.text

    if "application/json" in content_type:
        try:
            return response.json()
        except json.JSONDecodeError:
            # fall back to raw text
            return {"raw": text}

    return {"status_code": response.status_code, "body": text}


async def async_create_automation(hass: HomeAssistant, arguments: Dict[str, Any]) -> str:
    """Create an automation from YAML.

    This roughly mirrors the behaviour of the legacy add_automation helper:
    * the YAML string is validated as an automation config
    * it is appended to the configured automations file
    * automation.reload is called
    """

    automation_yaml: str | None = arguments.get("automation_yaml")
    if not automation_yaml:
        raise HomeAssistantError("'automation_yaml' is required")

    # Render as template to allow simple substitutions if desired in the future.
    # For now we treat it as a plain string.
    try:
        config = Template(automation_yaml, hass).async_render(parse_result=False)
    except HomeAssistantError as err:
        raise HomeAssistantError(f"Error rendering automation YAML: {err}") from err

    try:
        parsed = automation_config._yaml.load_yaml(config)  # type: ignore[attr-defined]
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"Invalid automation YAML: {err}") from err

    # Normalise to list of automations
    if isinstance(parsed, dict):
        automations = [parsed]
    elif isinstance(parsed, list):
        automations = parsed
    else:
        raise HomeAssistantError("automation_yaml must define a dict or list of automations")

    # Validate each automation using the same logic as core
    for automation_cfg in automations:
        await automation_config._async_validate_config_item(  # type: ignore[attr-defined]
            hass, automation_cfg, True, False
        )

    path = hass.config.path(AUTOMATION_CONFIG_PATH)

    # Append to the automations.yaml file
    def _append() -> None:
        existing: Any | None
        try:
            existing = automation_config._yaml.load_yaml(path)  # type: ignore[attr-defined]
        except FileNotFoundError:
            existing = None

        with open(path, "a" if existing else "w", encoding="utf-8") as file:
            automation_config._yaml.yaml.safe_dump(  # type: ignore[attr-defined]
                automations,
                file,
                allow_unicode=True,
                sort_keys=False,
            )

    await hass.async_add_executor_job(_append)

    # Reload automations
    await hass.services.async_call("automation", SERVICE_RELOAD, {})

    return "Automation created"


