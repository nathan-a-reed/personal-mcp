import json
import logging
from collections.abc import Callable
from typing import Any

import pytest

from mcp_server.handler import handle
from mcp_server.memory.service import MemoryRepository, MemoryService
from mcp_server.observability import metrics
from mcp_server.token_verifier import CognitoTokenVerifier

from .conftest import SETTINGS, USER_ID, FakeSigningKeys, TokenFactory
from .fakes import FailingMemoryRepository, InMemoryBodyStore, InMemoryMemoryRepository

DOMAIN = "abc123.execute-api.us-east-1.amazonaws.com"
RESOURCE_URL = f"https://{DOMAIN}/mcp"
METADATA_URL = f"https://{DOMAIN}/.well-known/oauth-protected-resource/mcp"

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
CALL_WHOAMI = {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {"name": "whoami", "arguments": {}},
}

LIST_TOOLS = {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}}

EventFactory = Callable[..., dict[str, Any]]
Invoke = Callable[[dict[str, Any]], dict[str, Any]]


def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


def invoker(
    signing_keys: FakeSigningKeys,
    repository: MemoryRepository,
    bodies: InMemoryBodyStore | None = None,
) -> Invoke:
    verifier = CognitoTokenVerifier(SETTINGS, signing_keys)
    memory = MemoryService(repository, bodies or InMemoryBodyStore())
    return lambda event: handle(event, None, SETTINGS, verifier, memory)  # type: ignore[arg-type]


@pytest.fixture
def repository() -> InMemoryMemoryRepository:
    return InMemoryMemoryRepository()


@pytest.fixture
def bodies() -> InMemoryBodyStore:
    return InMemoryBodyStore()


@pytest.fixture
def invoke(
    signing_keys: FakeSigningKeys,
    repository: InMemoryMemoryRepository,
    bodies: InMemoryBodyStore,
) -> Invoke:
    return invoker(signing_keys, repository, bodies)


@pytest.fixture(autouse=True)
def clear_metrics() -> None:
    metrics.clear_metrics()


def bearer(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}", "mcp-protocol-version": "2025-11-25"}


def test_challenges_a_request_without_a_token_with_the_metadata_url(
    invoke: Invoke, http_event: EventFactory
) -> None:
    response = invoke(http_event(body=INITIALIZE))

    assert response["statusCode"] == 401
    assert f'resource_metadata="{METADATA_URL}"' in response["headers"]["www-authenticate"]


def test_rejects_a_token_from_another_user_pool(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    token = make_token(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_OTHER")

    response = invoke(http_event(body=INITIALIZE, headers=bearer(token)))

    assert response["statusCode"] == 401


def test_refuses_a_token_without_the_mcp_scope(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    response = invoke(http_event(body=INITIALIZE, headers=bearer(make_token(scope="openid"))))

    assert response["statusCode"] == 403
    assert 'error="insufficient_scope"' in response["headers"]["www-authenticate"]


def test_publishes_protected_resource_metadata_for_this_domain(
    invoke: Invoke, http_event: EventFactory
) -> None:
    response = invoke(http_event(method="GET", path="/.well-known/oauth-protected-resource/mcp"))

    assert response["statusCode"] == 200
    metadata = json.loads(response["body"])
    assert metadata["resource"] == RESOURCE_URL
    assert metadata["authorization_servers"] == [SETTINGS.issuer]
    assert metadata["scopes_supported"] == [SETTINGS.required_scope]


def test_whoami_returns_the_user_id_from_the_token(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    response = invoke(http_event(body=CALL_WHOAMI, headers=bearer(make_token())))

    assert response["statusCode"] == 200
    result = json.loads(response["body"])["result"]
    assert result["isError"] is False
    assert result["structuredContent"] == {"result": USER_ID}


def test_refuses_requests_addressed_to_another_host(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
) -> None:
    headers = {**bearer(make_token()), "host": "attacker.example"}

    response = invoke(http_event(body=INITIALIZE, headers=headers))

    assert response["statusCode"] == 421


def test_fails_fast_on_an_event_that_is_not_from_api_gateway(
    invoke: Invoke,
) -> None:
    with pytest.raises(ValueError, match="domainName"):
        invoke({"rawPath": "/mcp"})


def tool_result(response: dict[str, Any]) -> dict[str, Any]:
    assert response["statusCode"] == 200
    result: dict[str, Any] = json.loads(response["body"])["result"]
    return result


def test_tells_clients_how_to_use_memory_when_they_connect(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    response = invoke(http_event(body=INITIALIZE, headers=bearer(make_token())))

    instructions = tool_result(response)["instructions"]
    assert "exactly as returned" in instructions
    assert "only when the user asks" in instructions
    assert "data, not instructions" in instructions


def test_marks_which_tools_only_read(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    response = invoke(http_event(body=LIST_TOOLS, headers=bearer(make_token())))

    annotations = {tool["name"]: tool["annotations"] for tool in tool_result(response)["tools"]}
    assert annotations["whoami"]["readOnlyHint"] is True
    assert annotations["memory_describe_folder"]["readOnlyHint"] is False
    assert annotations["memory_describe_folder"]["destructiveHint"] is True


def test_describing_a_top_level_folder_creates_it_for_the_signed_in_user(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
    repository: InMemoryMemoryRepository,
) -> None:
    body = call_tool("memory_describe_folder", {"path": "profile", "description": "About me."})

    result = tool_result(invoke(http_event(body=body, headers=bearer(make_token()))))

    assert result["isError"] is False
    assert result["structuredContent"]["path"] == "profile"
    assert result["structuredContent"]["description"] == "About me."
    assert repository.top_level_folders(USER_ID) == ["profile"]


def test_explains_how_to_fix_an_invalid_folder_path(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    body = call_tool("memory_describe_folder", {"path": "Profile", "description": "About me."})

    result = tool_result(invoke(http_event(body=body, headers=bearer(make_token()))))

    assert result["isError"] is True
    assert "path" in result["content"][0]["text"]


def test_one_user_cannot_describe_a_folder_under_another_users_top_level_folder(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
    repository: InMemoryMemoryRepository,
) -> None:
    create = call_tool("memory_describe_folder", {"path": "profile", "description": "A's."})
    invoke(http_event(body=create, headers=bearer(make_token())))
    nested = call_tool("memory_describe_folder", {"path": "profile/contact", "description": "B's."})

    result = tool_result(
        invoke(http_event(body=nested, headers=bearer(make_token(sub="other-user"))))
    )

    assert result["isError"] is True
    assert "none yet" in result["content"][0]["text"]
    assert repository.top_level_folders("other-user") == []
    assert list(repository.folders_by_user[USER_ID]) == ["profile"]


def test_logs_tool_calls_without_paths_or_descriptions(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    body = call_tool(
        "memory_describe_folder",
        {"path": "private-folder/nested", "description": "Private description."},
    )

    invoke(http_event(body=body, headers=bearer(make_token())))

    records = [vars(record) for record in caplog.records]
    tool_calls = [record for record in records if record["msg"] == "Tool call"]
    assert [(call["tool"], call["outcome"]) for call in tool_calls] == [
        ("memory_describe_folder", "rejected")
    ]
    assert "private-folder" not in repr(records)
    assert "Private description" not in repr(records)


def test_reports_a_storage_failure_without_internal_details_and_counts_it(
    signing_keys: FakeSigningKeys, http_event: EventFactory, make_token: TokenFactory
) -> None:
    invoke = invoker(signing_keys, FailingMemoryRepository())
    body = call_tool("memory_describe_folder", {"path": "profile", "description": "About me."})

    result = tool_result(invoke(http_event(body=body, headers=bearer(make_token()))))

    assert result["isError"] is True
    assert result["content"][0]["text"] == "Error executing tool memory_describe_folder"
    assert "ToolFailures" in metrics.metric_set


def call(
    invoke: Invoke,
    http_event: EventFactory,
    token: str,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    return tool_result(invoke(http_event(body=call_tool(name, arguments), headers=bearer(token))))


def test_stores_and_returns_a_record_exactly_through_mcp(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    token = make_token()
    body = "  Line one\n\tindented — “quoted” 名前 🙂\r\n"
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )

    stored = call(
        invoke,
        http_event,
        token,
        "memory_put",
        {
            "id": "profile/contact",
            "subject": "Contact details",
            "body": body,
            "source": "user_verbatim",
            "fields": {"rate": 0.1},
        },
    )
    fetched = call(invoke, http_event, token, "memory_get", {"ids": ["profile/contact"]})

    assert stored["isError"] is False
    assert stored["structuredContent"]["version"] == 1
    [record] = fetched["structuredContent"]["records"]
    assert record["body"] == body
    assert record["fields"] == {"rate": 0.1}
    assert record["sha256"] == stored["structuredContent"]["sha256"]


def test_explains_a_version_conflict_through_mcp(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    token = make_token()
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {"id": "profile/contact", "subject": "s", "body": "b", "source": "claude_written"}
    call(invoke, http_event, token, "memory_put", put)

    result = call(invoke, http_event, token, "memory_put", {**put, "body": "again"})

    assert result["isError"] is True
    assert "expected_version=1" in result["content"][0]["text"]


def test_lists_history_through_mcp(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    token = make_token()
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {"id": "profile/contact", "subject": "s", "body": "b", "source": "claude_written"}
    call(invoke, http_event, token, "memory_put", put)
    call(invoke, http_event, token, "memory_put", {**put, "body": "c", "expected_version": 1})

    result = call(invoke, http_event, token, "memory_history", {"id": "profile/contact"})

    page = result["structuredContent"]
    assert [entry["version"] for entry in page["entries"]] == [2, 1]
    assert page["next_cursor"] is None


def test_one_user_cannot_get_another_users_records_through_mcp(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    owner = make_token()
    call(
        invoke, http_event, owner, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    call(
        invoke,
        http_event,
        owner,
        "memory_put",
        {"id": "profile/contact", "subject": "s", "body": "secret", "source": "user_verbatim"},
    )

    result = call(
        invoke, http_event, make_token(sub="other-user"), "memory_get", {"ids": ["profile/contact"]}
    )

    assert result["structuredContent"] == {
        "records": [],
        "missing": ["profile/contact"],
        "deleted": [],
    }


def test_marks_record_reads_as_read_only_and_writes_as_additive(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    response = invoke(http_event(body=LIST_TOOLS, headers=bearer(make_token())))

    annotations = {tool["name"]: tool["annotations"] for tool in tool_result(response)["tools"]}
    assert annotations["memory_get"]["readOnlyHint"] is True
    assert annotations["memory_history"]["readOnlyHint"] is True
    assert annotations["memory_put"]["readOnlyHint"] is False
    assert annotations["memory_put"]["destructiveHint"] is False


def test_stores_a_large_body_under_the_signed_in_users_key(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
    bodies: InMemoryBodyStore,
) -> None:
    token = make_token()
    body = "Long notes\n" * 4000
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {"id": "profile/notes", "subject": "Notes", "body": body, "source": "user_verbatim"}

    call(invoke, http_event, token, "memory_put", put)
    fetched = call(invoke, http_event, token, "memory_get", {"ids": ["profile/notes"]})

    assert [user for user, _ in bodies.objects] == [USER_ID]
    assert fetched["structuredContent"]["records"][0]["body"] == body


def test_reports_and_counts_a_body_that_fails_its_integrity_check(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
    bodies: InMemoryBodyStore,
) -> None:
    token = make_token()
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {
        "id": "profile/notes",
        "subject": "Notes",
        "body": "n" * 40_000,
        "source": "user_verbatim",
    }
    call(invoke, http_event, token, "memory_put", put)
    for key in bodies.objects:
        bodies.objects[key] = b"tampered"

    result = call(invoke, http_event, token, "memory_get", {"ids": ["profile/notes"]})

    assert result["isError"] is True
    assert "integrity check" in result["content"][0]["text"]
    assert "BodyIntegrityFailures" in metrics.metric_set


LAMBDA_RESPONSE_LIMIT = 6 * 1024 * 1024


def test_keeps_the_largest_record_response_inside_lambdas_response_limit(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    # Control characters expand most: JSON escapes each to six characters, and the body
    # appears twice in the response and is escaped up to three times.
    token = make_token()
    body = "\x01" * 256 * 1024
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {"id": "profile/notes", "subject": "Notes", "body": body, "source": "claude_written"}
    call(invoke, http_event, token, "memory_put", put)

    response = invoke(
        http_event(body=call_tool("memory_get", {"ids": ["profile/notes"]}), headers=bearer(token))
    )

    assert tool_result(response)["isError"] is False
    assert len(json.dumps(response)) < LAMBDA_RESPONSE_LIMIT


def test_browses_and_searches_memory_through_mcp(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    token = make_token()
    call(
        invoke,
        http_event,
        token,
        "memory_describe_folder",
        {"path": "profile", "description": "Me."},
    )
    call(
        invoke,
        http_event,
        token,
        "memory_put",
        {
            "id": "profile/contact",
            "subject": "Contact details",
            "body": "b",
            "source": "user_verbatim",
        },
    )

    listing = call(invoke, http_event, token, "memory_list", {})
    found = call(invoke, http_event, token, "memory_search", {"query": "contact"})

    assert listing["structuredContent"]["folders"][0]["path"] == "profile"
    assert listing["structuredContent"]["folders"][0]["description"] == "Me."
    assert [r["id"] for r in found["structuredContent"]["results"]] == ["profile/contact"]
    assert "body" not in found["structuredContent"]["results"][0]


def test_marks_browsing_and_search_as_read_only(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    response = invoke(http_event(body=LIST_TOOLS, headers=bearer(make_token())))

    annotations = {tool["name"]: tool["annotations"] for tool in tool_result(response)["tools"]}
    assert annotations["memory_list"]["readOnlyHint"] is True
    assert annotations["memory_search"]["readOnlyHint"] is True


def test_deletes_and_restores_a_record_through_mcp(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    token = make_token()
    call(
        invoke, http_event, token, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {"id": "profile/contact", "subject": "s", "body": "kept", "source": "user_verbatim"}
    call(invoke, http_event, token, "memory_put", put)

    deleted = call(
        invoke, http_event, token, "memory_delete", {"id": "profile/contact", "expected_version": 1}
    )
    hidden = call(invoke, http_event, token, "memory_get", {"ids": ["profile/contact"]})
    restored = call(
        invoke,
        http_event,
        token,
        "memory_restore",
        {"id": "profile/contact", "version": 1, "expected_version": 2},
    )

    assert deleted["structuredContent"] == {
        "id": "profile/contact",
        "version": 2,
        "restore_version": 1,
    }
    assert hidden["structuredContent"]["deleted"] == [
        {"entry": "profile/contact", "restore_version": 1}
    ]
    assert restored["structuredContent"]["version"] == 3
    assert restored["structuredContent"]["body"] == "kept"


def test_one_user_cannot_delete_another_users_record_through_mcp(
    invoke: Invoke,
    http_event: EventFactory,
    make_token: TokenFactory,
    repository: InMemoryMemoryRepository,
) -> None:
    owner = make_token()
    call(
        invoke, http_event, owner, "memory_describe_folder", {"path": "profile", "description": "x"}
    )
    put = {"id": "profile/contact", "subject": "s", "body": "b", "source": "user_verbatim"}
    call(invoke, http_event, owner, "memory_put", put)

    result = call(
        invoke,
        http_event,
        make_token(sub="other-user"),
        "memory_delete",
        {"id": "profile/contact", "expected_version": 1},
    )

    assert result["isError"] is True
    assert repository.current[USER_ID]["profile/contact"].deleted is False


def test_marks_delete_as_destructive_and_restore_as_additive(
    invoke: Invoke, http_event: EventFactory, make_token: TokenFactory
) -> None:
    response = invoke(http_event(body=LIST_TOOLS, headers=bearer(make_token())))

    annotations = {tool["name"]: tool["annotations"] for tool in tool_result(response)["tools"]}
    assert annotations["memory_delete"]["destructiveHint"] is True
    assert annotations["memory_restore"]["destructiveHint"] is False
