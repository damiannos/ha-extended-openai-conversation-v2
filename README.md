## Extended OpenAI Conversation v2

Custom component for Home Assistant that extends the official
[OpenAI Conversation integration](https://www.home-assistant.io/integrations/openai_conversation/)
with a small, focused set of extra tools. It is heavily inspired by and
feature‑compatible with the legacy
[`jekalmin/extended_openai_conversation`](https://github.com/jekalmin/extended_openai_conversation)
project, but implemented on top of the modern OpenAI **Responses API** used by
Home Assistant Core.

- call Home Assistant services from the LLM,
- read entity history from the recorder,
- fetch data from external HTTP APIs/URLs,
- (optionally) create automations from YAML.

The goal is to stay **fully compatible with the official Conversation / Assist
API**, while re‑introducing the most useful ideas from the legacy
`extended_openai_conversation` project in a clean, modular way.

---

### 1. Relationship to the official `openai_conversation`

This integration started as a **direct copy** of the core
`openai_conversation` integration from the Home Assistant Core repository and
then evolved:

- **What stays the same**
  - Uses the **OpenAI Responses API** (streaming) just like core.
  - Uses the same **subentry model** (conversation + AI task).
  - Integrates with **Conversation / Assist pipeline** identically.
  - Supports **continued conversation** and all the same models/options
    (web search, code interpreter, image generation).

- **What is added**
  - A new configuration flag on the conversation subentry:
    `extended_tools` – when enabled, a set of additional function tools is
    exposed to the LLM:
    - `extended_call_service`
    - `extended_get_history`
    - `extended_fetch_url`
    - `extended_create_automation`
  - A small, self‑contained **tool engine** that executes these tools inside
    Home Assistant.

- **Compatibility guarantee**
  - If `extended_tools` is **disabled** (default), this component behaves as
    close as possible to the original `openai_conversation` – same prompts,
    same options, same behaviour.

---

### 2. Features (Extended tools)

When `extended_tools` is enabled on the conversation subentry, the following
tools are made available to the LLM as OpenAI function tools:

- **`extended_call_service`**
  - Call a Home Assistant service to control entities.
  - Parameters:
    - `domain` (string) – e.g. `"light"`, `"switch"`.
    - `service` (string) – e.g. `"turn_on"`, `"turn_off"`.
    - `entity_id` (string, optional) – target entity.
    - `data` (object, optional) – additional service data (brightness, etc.).

- **`extended_get_history`**
  - Read historical state data from the recorder for one or more entities.
  - Parameters:
    - `entity_ids` (array of strings) – required.
    - `start_time` / `end_time` (ISO8601 strings, optional).
    - `include_start_time_state`, `significant_changes_only`,
      `minimal_response`, `no_attributes` (booleans, optional).
  - Returns a `list[list[dict]]` similar to the legacy extended integration.

- **`extended_fetch_url`**
  - HTTP client for external APIs/URLs (via Home Assistant’s HTTP client).
  - Parameters:
    - `url` (string, required) – must be `http` or `https`.
    - `method` (string, optional; default `"GET"`) – `GET`, `POST`, `PUT`, `DELETE`.
    - `headers` / `params` (object, optional).
    - `body` (object or string, optional) – JSON body or raw payload.
  - Returns JSON when possible, otherwise `{ status_code, body }`.

- **`extended_create_automation`**
  - Create a Home Assistant automation from a YAML string.
  - Parameters:
    - `automation_yaml` (string, required).
  - The YAML is validated and appended to `automations.yaml`, then
    `automation.reload` is called.

All tool schemas live in `tool_engine/definitions.py` and are expressed as
plain JSON‑schema‑like dicts so they can be reused both for OpenAI and
Home Assistant tooling.

---

### 3. YAML functions (legacy Extended-style)

In addition to the built-in Extended tools, this component supports the
**legacy YAML functions format** from `extended_openai_conversation`.

- In the conversation subentry options you will find a multi-line text field:
  - **`functions`** – YAML list of `{ spec, function }` mappings.
- Each entry has:
  - `spec` – function definition exposed to the model (name, description,
    parameters),
  - `function` – backend configuration, including `type` and executor details.

Example:

```yaml
- spec:
    name: execute_services
    description: Use this function to execute service of devices in Home Assistant.
    parameters:
      type: object
      properties:
        list:
          type: array
          items:
            type: object
            properties:
              domain:
                type: string
              service:
                type: string
              service_data:
                type: object
                properties:
                  entity_id:
                    type: string
            required:
              - domain
              - service
              - service_data
  function:
    type: native
    name: execute_service
```

Supported backend types right now:

- `native`
  - `name: execute_service` – calls one or more services (batched via `list`),
  - `name: add_automation` – creates automations from YAML,
  - `name: get_history` – fetches recorder history.
- `template`
  - renders a Jinja template and returns the result (optionally parsed).
- `composite`
  - executes a sequence of other steps (`native`, `template`), with support for
    `response_variable` to pass results between steps.
- `sqlite`
  - executes **read‑only** SQL queries on the Home Assistant recorder database.
    The `query` field is a **Jinja template** that must render to a full SQL
    statement. The connection is opened in `mode=ro` and the result is returned
    as a list of dictionaries (or a single dictionary when `single: true` is
    set). Helper functions like `is_exposed`, `is_exposed_entity_in_query`
    and `raise` are available in the template context, mirroring the original
    Extended component.

> ℹ️ The `functions` field in the options UI is a plain multi‑line text box.
> The YAML is parsed as‑is, and any `value_template` / `query` entries are
> rendered at **runtime** using Jinja. They are *not* pre‑processed by Home
> Assistant’s own Template selector on save.

---

### 4. Architecture overview

At a high level, the flow looks like this:

1. **Home Assistant Conversation** receives user input and routes it to the
   configured conversation agent (this integration).
2. The agent builds a **`conversation.ChatLog`** and passes it to
   `OpenAIBaseLLMEntity._async_handle_chat_log`.
3. `OpenAIBaseLLMEntity`:
   - converts the chat log to the OpenAI Responses native format,
   - configures model options (temperature, reasoning, web search, etc.),
   - if `extended_tools` is enabled, appends Extended tools as function tools,
   - opens a streaming `responses.create(...)` call and converts deltas back
     into `conversation.Content` objects.
4. When the model emits a **tool call**:
   - Built‑in tools (web search, code interpreter, image) are handled just like
     in core.
   - If the tool name matches one of the Extended tools:
     - `ExtendedToolExecutor` is used to execute the tool inside Home Assistant
       (call service, history, HTTP, automation),
     - the result is written back as a `tool_result` into the chat log.
5. The conversation pipeline then continues until the model produces a final
   assistant message, which is returned to the user (and Voice/Assist).

---

### 5. File layout and important classes

**Core glue (based on official integration):**

- `__init__.py`
  - Integration setup, config entry handling and two services:
    - `generate_content`
    - `generate_image`
  - Stores the `AsyncOpenAI` client in `entry.runtime_data`.

- `config_flow.py`
  - Handles initial configuration (API key) and subentry options.
  - For conversation subentries exposes:
    - prompt, LLM Hass API bindings, model settings,
    - **`extended_tools` flag** (on/off).

- `conversation.py`
  - `OpenAIConversationEntity` connects the HA Conversation platform to
    `OpenAIBaseLLMEntity`.
  - Registers itself as the conversation agent and delegates logic to
    `_async_handle_message` + `_async_handle_chat_log`.

- `ai_task.py`
  - `OpenAITaskEntity` reuses the same base entity to provide AI Task entities
    (generate structured data / images).

**LLM / OpenAI layer:**

- `entity.py`
  - `OpenAIBaseLLMEntity` is the central abstraction around the OpenAI
    Responses API:
    - converts `conversation.ChatLog` into Responses input messages,
    - configures reasoning, web search, code interpreter, image tools,
    - **optionally attaches Extended tools** to the tool list,
    - runs the streaming loop (up to `MAX_TOOL_ITERATIONS`),
    - translates stream events back into `conversation.Content` and tool
      results.
  - `_transform_stream(...)` converts every streaming event from OpenAI into:
    - assistant deltas,
    - internal tool calls/results (code interpreter, web search),
    - **Extended tool calls/results** (when enabled).

**Extended tool engine:**

- `tool_engine/definitions.py`
  - `ExtendedToolDefinition` dataclass.
  - `get_extended_tool_definitions()` – returns all tool specs
    (`name`, `description`, `parameters`).

- `tool_engine/ha_adapter.py`
  - Thin adapter layer that knows how to:
    - call HA services (`async_call_service`),
    - talk to recorder (`async_get_history`),
    - use Home Assistant’s HTTPX client (`async_fetch_url`),
    - write/validate automations (`async_create_automation`).

- `tool_engine/executor.py`
  - `ExtendedToolExecutor` – dispatcher for all Extended tools:
    - built-in tools (`extended_call_service`, `extended_get_history`, etc.),
    - YAML-defined functions from the `functions` option.
    - exposes `async_execute(name, arguments)` used by the entity.
- `tool_engine/functions_config.py`
  - Loader for the YAML `functions` option:
    - parses the legacy `{ spec, function }` list into `FunctionConfig` objects,
    - performs basic structural validation (each entry must have `spec` and
      `function` mappings).

---

### 6. Configuration and usage

1. **Install the component**
   - Copy the `extended_openai_conversation_v2` folder into your
     `<config>/custom_components` directory, or install via HACS as a custom
     repository.

2. **Add the integration**
   - Go to **Settings → Devices & services → Add integration**.
   - Search for **Extended OpenAI Conversation v2**.
   - Enter your OpenAI API key (or compatible endpoint).

3. **Configure the conversation subentry**

   1. Open the config entry, go to **Sub‑entries** and select the one with
      type `"conversation"`.

   2. **Initial step (`init`)**

      Here you can set:

      - **Name** – display name of the conversation agent.
      - **Prompt** – the main system prompt. This is a *template* field, so you
        can use Jinja (for example, the long dual‑role prompt).
      - **llm_hass_api** – which Home Assistant LLM APIs to expose
        (e.g. `Assist`).
      - **extended_tools** – enable/disable the built‑in Extended tools
        (`extended_call_*`, `extended_get_history`, etc.).
      - **functions** – optional YAML list of `{spec, function}` mappings for
        custom tools, using the same format as the legacy Extended integration.
      - **extended_debug** – when checked and the logger is set to `debug`,
        the integration will log very detailed information about tool calls
        and Responses API interactions (including an `eid` correlation id).
      - **recommended** – if enabled, the integration uses the **recommended**
        model and token settings and hides the advanced/model steps.  
        If you want to choose a specific model (e.g. `gpt-5.1`) or tweak
        temperatures and tool iteration limits, **uncheck this box and click
        “Next”**.

   3. **Advanced step**

      After unchecking `recommended` and clicking **Next**, you will see:

      - **chat_model** – model id passed to the OpenAI Responses API
        (e.g. `gpt-4.1-mini-2025-04-14`, `gpt-5.1-mini`, etc.).
      - **max_tool_iterations** – maximum number of tool‑call iterations per
        response (safety limit against infinite loops; default `10`).
      - **max_tokens** – maximum number of output tokens per response.
      - **top_p** – nucleus sampling parameter.
      - **temperature** – sampling temperature.

   4. **Model‑specific step**

      Finally, you can configure:

      - **code_interpreter** – enable the OpenAI code interpreter tool.
      - **image_model** – image generation model (for AI Task entities).
      - **web_search** – enable the OpenAI web search tool (disabled for some
        models; see the official docs).
      - **reasoning_effort**, **verbosity**, **search_context_size**,
        **user_location**, **inline_citations** – same semantics as in the
        core `openai_conversation` integration, see the official documentation
        for details.

4. **Use it as a Conversation agent**
   - Go to **Settings → Voice Assistants**.
   - Select your assistant and choose **Extended OpenAI Conversation v2**
     as the Conversation agent.

When `extended_tools` is enabled and/or `functions` is configured, the model
can decide to call these tools whenever it needs to perform an action or query
data. If both are disabled/empty, the behaviour falls back to the official
`openai_conversation` behaviour.

---

### 7. Notes for developers and forking

- The code is structured to make it easy to:
  - add new tools by expanding `tool_engine/definitions.py` and wiring them
    in `tool_engine/executor.py`,
  - change behaviour of existing tools by editing `tool_engine/ha_adapter.py`,
  - keep all LLM‑specific logic inside `entity.py`, without leaking Home
    Assistant details there.

- If you fork this repository:
  - **Do not** modify the original `openai_conversation` or legacy
    `extended_openai_conversation` directories – they are kept as references.
  - Keep all new changes inside `extended_openai_conversation_v2`.
  - Try to keep `_async_handle_chat_log` as close as possible to the official
    version to simplify future rebases against Home Assistant Core.

---

### 8. Disclaimer

This is **not** an official Home Assistant Core integration. It closely follows
the core implementation but:

- uses a custom set of tools that may execute powerful operations,
- relies on internal Home Assistant APIs that can change between releases.

Use with care and review the tool definitions & adapter code before running it
in production environments. You are encouraged to audit and fork the code to
match your own security and UX requirements.

