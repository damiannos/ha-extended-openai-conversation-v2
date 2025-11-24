"""Runtime dispatcher for Extended tools.

This executor is responsible for running:

* Built-in Extended tools (extended_call_service, extended_get_history, etc.)
* Legacy-style YAML-defined functions from the `functions` option.

YAML functions follow the same structure as the original
`extended_openai_conversation` component: each entry contains a `spec`
(exposed to the LLM) and a `function` backend configuration.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, Mapping
from urllib import parse
import sqlite3

from homeassistant.components import recorder
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.template import Template

from ..const import LOGGER
from .definitions import ExtendedToolDefinition, get_extended_tool_definitions
from .functions_config import FunctionConfig
from . import ha_adapter


class ExtendedToolExecutor:
    """Execute Extended tools for a given Home Assistant instance.

    This class is intentionally small and stateless; it only keeps the mapping
    from tool name to coroutine function and uses the adapter to talk to HA.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        yaml_functions: list[FunctionConfig] | None = None,
        debug: bool = False,
        entity_id: str | None = None,
        eid: str | None = None,
    ) -> None:
        """Initialise the executor.

        :param hass: Home Assistant instance.
        :param yaml_functions: Optional list of functions loaded from the
            YAML configuration (`CONF_FUNCTIONS`). These are made available
            in addition to the built-in Extended tools.
        """
        self._hass = hass
        self._definitions: Mapping[str, ExtendedToolDefinition] = {
            d.name: d for d in get_extended_tool_definitions()
        }
        self._yaml_functions: Mapping[str, FunctionConfig] = {
            f.spec.get("name"): f
            for f in (yaml_functions or [])
            if isinstance(f.spec.get("name"), str)
        }
        self._debug = debug
        self._entity_id = entity_id or "unknown_entity"
        self._eid = eid or "no_eid"
        self._handlers: Mapping[
            str, Callable[[Dict[str, Any]], Awaitable[Any]]
        ] = {
            "extended_call_service": self._handle_call_service,
            "extended_get_history": self._handle_get_history,
            "extended_fetch_url": self._handle_fetch_url,
            "extended_create_automation": self._handle_create_automation,
        }

    @property
    def definitions(self) -> Mapping[str, ExtendedToolDefinition]:
        """Return all known tool definitions keyed by name."""

        return self._definitions

    async def async_execute(self, name: str, arguments: Dict[str, Any]) -> Any:
        """Execute a single tool call.

        This is the main entry point used by the conversation entity when
        handling function/tool calls from the LLM.

        All HomeAssistantError exceptions are caught and converted into a
        structured error payload so that a single bad tool invocation does
        not break the whole Assist pipeline.
        """

        if self._debug and LOGGER.isEnabledFor(10):  # DEBUG
            LOGGER.debug(
                "Extended tool call: %s(%s) [entity=%s eid=%s]",
                name,
                arguments,
                self._entity_id,
                self._eid,
            )

        try:
            handler = self._handlers.get(name)
            if handler is not None:
                return await handler(arguments)

            yaml_func = self._yaml_functions.get(name)
            if yaml_func is not None:
                return await self._execute_yaml_function(yaml_func, arguments)

            LOGGER.warning(
                "Unknown Extended tool requested by model: %s [entity=%s eid=%s]",
                name,
                self._entity_id,
                self._eid,
            )
            return {"error": f"Unknown Extended tool: {name}"}

        except HomeAssistantError as err:
            # Known, expected Home Assistant level errors (e.g. service schema
            # validation failures) are converted into a structured error
            # object so the conversation can continue gracefully.
            LOGGER.warning(
                "Extended tool %s failed: %s [entity=%s eid=%s]",
                name,
                err,
                self._entity_id,
                self._eid,
            )
            return {"error": str(err)}
        except Exception as err:  # noqa: BLE001
            # Any unexpected error is logged with full traceback but still
            # returned as a tool error result instead of bubbling up to the
            # Assist pipeline.
            LOGGER.exception(
                "Unexpected error executing Extended tool %s [entity=%s eid=%s]",
                name,
                self._entity_id,
                self._eid,
            )
            return {"error": f"Unexpected error executing tool {name}: {err}"}

    # Individual handlers -------------------------------------------------

    async def _handle_call_service(self, arguments: Dict[str, Any]) -> Any:
        return await ha_adapter.async_call_service(self._hass, arguments)

    async def _handle_get_history(self, arguments: Dict[str, Any]) -> Any:
        return await ha_adapter.async_get_history(self._hass, arguments)

    async def _handle_fetch_url(self, arguments: Dict[str, Any]) -> Any:
        return await ha_adapter.async_fetch_url(self._hass, arguments)

    async def _handle_create_automation(self, arguments: Dict[str, Any]) -> Any:
        return await ha_adapter.async_create_automation(self._hass, arguments)

    # YAML-backed functions ------------------------------------------------

    async def _execute_yaml_function(
        self, cfg: FunctionConfig, arguments: Dict[str, Any]
    ) -> Any:
        """Execute a function defined in the YAML configuration."""

        backend = cfg.function
        func_type = backend.get("type")
        if func_type == "native":
            return await self._execute_native(backend, arguments)
        if func_type == "template":
            return await self._execute_template(backend, arguments)
        if func_type == "composite":
            return await self._execute_composite(backend, arguments)
        if func_type == "sqlite":
            return await self._execute_sqlite(backend, arguments)

        # Other advanced types from the legacy integration are not yet
        # implemented. We log a warning and return a structured error instead
        # of raising, so the conversation can continue gracefully.
        LOGGER.warning(
            "Unsupported function type in YAML: %s for function %s [entity=%s eid=%s]",
            func_type,
            cfg.spec.get("name"),
            self._entity_id,
            self._eid,
        )
        return {"error": f"Unsupported function type in YAML: {func_type}"}

    async def _execute_native(
        self, backend: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Any:
        """Execute a `native` function from YAML.

        We support a subset of the original native functions:
        * execute_service  - batch service calls (execute_services in spec)
        * add_automation   - create automations from YAML
        * get_history      - read recorder history
        """

        name = backend.get("name")
        if name == "execute_service":
            # Arguments follow the execute_services spec: { "list": [ {domain,
            # service, service_data{entity_id,...}}, ... ] }
            results: list[Any] = []
            for service_arg in arguments.get("list", []):
                if not isinstance(service_arg, dict):
                    continue
                domain = service_arg.get("domain")
                service = service_arg.get("service")
                service_data = service_arg.get(
                    "service_data", service_arg.get("data", {})
                ) or {}
                entity_id = service_data.get(
                    "entity_id", service_arg.get("entity_id")
                )
                call_args: Dict[str, Any] = {
                    "domain": domain,
                    "service": service,
                    "entity_id": entity_id,
                    "data": service_data,
                }
                results.append(
                    await ha_adapter.async_call_service(self._hass, call_args)
                )
            return results

        if name == "add_automation":
            automation_config = backend.get("automation_config_key", "automation_config")
            yaml_str = arguments.get(automation_config)
            if not isinstance(yaml_str, str):
                raise HomeAssistantError(
                    "add_automation requires a string 'automation_config'"
                )
            return await ha_adapter.async_create_automation(
                self._hass, {"automation_yaml": yaml_str}
            )

        if name == "get_history":
            # Pass through arguments more or less directly to the adapter.
            return await ha_adapter.async_get_history(self._hass, arguments)

        LOGGER.warning(
            "Unsupported native function name in YAML: %s [entity=%s eid=%s]",
            name,
            self._entity_id,
            self._eid,
        )
        return {"error": f"Unsupported native function name: {name}"}

    async def _execute_template(
        self, backend: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Any:
        """Execute a `template` function."""

        value_template = backend.get("value_template")
        if not isinstance(value_template, str):
            raise HomeAssistantError("template function requires 'value_template'")

        tpl = Template(value_template, self._hass)
        parse_result = backend.get("parse_result", False)
        return tpl.async_render(arguments, parse_result=parse_result)

    async def _execute_composite(
        self, backend: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Any:
        """Execute a `composite` function (sequence of other functions)."""

        sequence = backend.get("sequence") or []
        if not isinstance(sequence, list):
            raise HomeAssistantError("composite function requires 'sequence' list")

        # We mutate a working copy of the arguments so that response variables
        # can be stored and re-used in subsequent steps.
        work_args: Dict[str, Any] = dict(arguments)
        result: Any = None

        for step in sequence:
            if not isinstance(step, dict):
                continue
            step_type = step.get("type")
            response_var = step.get("response_variable")

            if step_type == "native":
                result = await self._execute_native(step, work_args)
            elif step_type == "template":
                result = await self._execute_template(step, work_args)
            else:
                LOGGER.warning(
                    "Unsupported step type in composite function: %s [entity=%s eid=%s]",
                    step_type,
                    self._entity_id,
                    self._eid,
                )
                result = {"error": f"Unsupported step type: {step_type}"}

            if response_var:
                work_args[response_var] = result

        return result

    async def _execute_sqlite(
        self, backend: Dict[str, Any], arguments: Dict[str, Any]
    ) -> Any:
        """Execute a `sqlite` function.

        This is a simplified port of the legacy SqliteFunctionExecutor. It
        renders the configured SQL query as a Jinja template, forces the
        connection into read-only mode and returns rows as a list of dicts
        (or a single dict if `single: true` is set).
        """

        query_tmpl = backend.get("query", "{{ query }}")
        if not isinstance(query_tmpl, str):
            raise HomeAssistantError("sqlite function requires 'query' string")

        # Default to the main Home Assistant recorder database in read-only mode
        db_file_path = self._hass.config.path(recorder.DEFAULT_DB_FILE)
        default_url = f"file:{db_file_path}?mode=ro"
        db_url = backend.get("db_url", default_url)
        db_url = self._set_url_read_only(str(db_url))

        # Provide some helper functions in the template context. For now we do
        # not restrict queries to exposed entities, but we keep the same helper
        # names so existing configs using `is_exposed_entity_in_query` and
        # `raise` continue to work.
        def _raise(msg: str = "Unexpected error occurred.") -> str:
            raise HomeAssistantError(msg)

        def _always_true(_: Any = None) -> bool:
            return True

        template_args: Dict[str, Any] = {
            "is_exposed": _always_true,
            "is_exposed_entity_in_query": _always_true,
            "raise": _raise,
        }
        template_args.update(arguments)

        tpl = Template(query_tmpl, self._hass)
        sql = tpl.async_render(template_args)

        if self._debug and LOGGER.isEnabledFor(10):
            LOGGER.debug(
                "SQLite rendered query: %s [entity=%s eid=%s]",
                sql,
                self._entity_id,
                self._eid,
            )

        try:
            with sqlite3.connect(db_url, uri=True) as conn:
                cursor = conn.cursor().execute(sql)
                names = [desc[0] for desc in cursor.description]

                if backend.get("single") is True:
                    row = cursor.fetchone()
                    return {name: val for name, val in zip(names, row)} if row else None

                rows = cursor.fetchall()
                result = [{name: val for name, val in zip(names, row)} for row in rows]
                return result
        except HomeAssistantError:
            # Re-raise template/validation errors verbatim
            raise
        except Exception as err:  # noqa: BLE001
            LOGGER.error(
                "Error executing sqlite function: %s [entity=%s eid=%s]",
                err,
                self._entity_id,
                self._eid,
            )
            return {"error": str(err)}

    @staticmethod
    def _set_url_read_only(url: str) -> str:
        """Ensure the SQLite URI is opened in read-only mode."""

        scheme, netloc, path, query_string, fragment = parse.urlsplit(url)
        query_params = parse.parse_qs(query_string)
        query_params["mode"] = ["ro"]
        new_query = parse.urlencode(query_params, doseq=True)
        return parse.urlunsplit((scheme, netloc, path, new_query, fragment))



