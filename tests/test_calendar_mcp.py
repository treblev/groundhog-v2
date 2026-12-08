"""Calendar service, protocol, and credential tests with synthetic data only."""

import asyncio
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

try:
    from calendar_mcp.audit import AuditLog
    from calendar_mcp.credentials import SecretStore, _os_keyring
    from calendar_mcp.onboarding import select_calendars
    from calendar_mcp.server import approval_request, create_server
    from calendar_mcp.service import CalendarService, event_id, public_event
    from calendar_mcp.settings import CalendarConfig, Settings
    from integrations.icloud_calendar import CalendarError
    from mcp import Client, ClientSession, types
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.shared.exceptions import MCPError
    from langgraph_client.calendar import connect_calendar, terminal_calendar_approval
except ImportError:
    create_server = None


URL = "https://p01-caldav.icloud.com/123/calendars/personal/"
OTHER_URL = "https://p01-caldav.icloud.com/123/calendars/work/"


def settings_for(root):
    return Settings("icloud", "https://caldav.icloud.com/", "America/Phoenix", Path(root) / "credentials.enc",
                    "groundhog-calendar-test", "synthetic-account", Path(root) / "audit.jsonl", "test-owner",
                    (CalendarConfig("personal", URL, True), CalendarConfig("work", OTHER_URL)))


def event(**changes):
    return {"event_url": URL + "event.ics", "uid": "synthetic-uid", "etag": '"v1"',
            "summary": "Original", "start": "2026-11-02T09:00:00-07:00", "end": "2026-11-02T10:00:00-07:00",
            "all_day": False, "description": "Private notes", "location": "Gym", "editable": True,
            "recurring": False, **changes}


@unittest.skipIf(create_server is None, "Install requirements-calendar.txt")
class CalendarServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.settings = settings_for(self.temporary.name)
        self.provider = Mock()
        self.provider.supported_components.return_value = ["VEVENT"]
        self.provider.get_event.return_value = {"event": event()}
        @contextmanager
        def factory(_settings):
            yield self.provider
        self.service = CalendarService(self.settings, provider_factory=factory)

    def test_encrypted_credentials_roundtrip_and_disconnect_without_os_access(self):
        stored = {}
        backend = Mock()
        backend.get_password.side_effect = lambda service, account: stored.get((service, account))
        backend.set_password.side_effect = lambda service, account, value: stored.__setitem__((service, account), value)
        backend.delete_password.side_effect = lambda service, account: stored.pop((service, account))
        store = SecretStore(self.settings, backend=backend)
        store.set("test@example.invalid", "synthetic-secret")
        encrypted = self.settings.credential_file.read_bytes()
        self.assertNotIn(b"synthetic-secret", encrypted)
        self.assertNotIn(b"test@example.invalid", encrypted)
        self.assertEqual(self.settings.credential_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(store.get()["password"], "synthetic-secret")
        self.settings.credential_file.write_bytes(encrypted[:-10] + b"tampered")
        with self.assertRaises(CalendarError):
            store.get()
        store.disconnect()
        self.assertFalse(self.settings.credential_file.exists())
        self.assertEqual(stored, {})

    def test_plaintext_keyring_fallback_is_rejected(self):
        with patch("calendar_mcp.credentials.keyring.get_keyring", return_value=object()):
            with self.assertRaises(CalendarError):
                _os_keyring()

    def test_approval_text_preserves_multiline_notes_without_literal_controls(self):
        preview = {"operation": "calendar_create_event", "calendar_id": "personal",
                   "changes": {"description": "Bring shoes\nWarm up first", "summary": "Training"}}
        message, schema = approval_request(preview)
        self.assertNotIn("\n", message)
        self.assertIn("Bring shoes\\nWarm up first", message)
        self.assertEqual(schema.model_json_schema()["properties"], {})
        with self.assertRaises(CalendarError):
            approval_request({"changes": {"summary": "hidden\u200btext"}})

    def test_confirmation_limit_counts_utf16_and_never_truncates_event_content(self):
        with self.assertRaises(CalendarError):
            approval_request({"changes": {"summary": "\U0001f6b4" * 500}})

    def test_interactive_calendar_selection_preserves_ids_and_unrelated_settings(self):
        path = Path(self.temporary.name) / "config.json"
        path.write_text(json.dumps(asdict(self.settings), default=str))
        self.provider.calendars.return_value = {"calendars": [
            {"name": "Personal", "calendar_url": URL}, {"name": "Work", "calendar_url": OTHER_URL}]}
        answers = iter(["2", ""])
        result = select_calendars(self.settings, path, read_input=lambda _: next(answers), emit=lambda _: None,
                                  provider_factory=self.service.provider_factory)
        saved = Settings.load(path)
        self.assertEqual(result, {"readable_calendars": 1, "writable_calendars": 0})
        self.assertEqual(saved.calendars, (CalendarConfig("work", OTHER_URL, False),))
        self.assertEqual(saved.actor, self.settings.actor)
        self.assertEqual(saved.credential_file, self.settings.credential_file)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_interactive_selection_cannot_enable_writes_to_an_unselected_calendar(self):
        path = Path(self.temporary.name) / "config.json"
        original = json.dumps(asdict(self.settings), default=str)
        path.write_text(original)
        self.provider.calendars.return_value = {"calendars": [
            {"name": "Personal", "calendar_url": URL}, {"name": "Work", "calendar_url": OTHER_URL}]}
        answers = iter(["1", "2"])
        with self.assertRaises(CalendarError):
            select_calendars(self.settings, path, read_input=lambda _: next(answers), emit=lambda _: None,
                             provider_factory=self.service.provider_factory)
        self.assertEqual(path.read_text(), original)

    def test_partial_update_preserves_notes_and_location_and_needs_current_etag(self):
        args = {"calendar_id": "personal", "event_id": event_id(URL + "event.ics"), "etag": '"v1"', "summary": "Renamed"}
        preview, backend = self.service.preview("calendar_update_event", args)
        self.assertEqual(backend["description"], "Private notes")
        self.assertEqual(backend["location"], "Gym")
        self.assertEqual(preview["changes"], {"summary": "Renamed"})
        self.assertNotIn("Private notes", json.dumps(preview))
        with self.assertRaises(CalendarError):
            self.service.write("calendar_update_event", backend, approved=False)
        self.provider.update_event.assert_not_called()
        with self.assertRaises(CalendarError):
            self.service.preview("calendar_update_event", {**args, "etag": '"old"'})

    def test_unselected_or_readonly_calendar_cannot_write(self):
        for calendar_id in ("work", "unknown"):
            with self.subTest(calendar_id=calendar_id), self.assertRaises(CalendarError):
                self.service.preview("calendar_delete_event", {"calendar_id": calendar_id,
                                    "event_id": event_id(URL + "event.ics"), "etag": '"v1"'})
        self.provider.get_event.assert_not_called()

    def test_description_is_omitted_unless_requested(self):
        args = {"calendar_id": "personal", "event_id": event_id(URL + "event.ics")}
        result = self.service.read("calendar_get_event", args)
        self.assertNotIn("description", result["event"])
        self.assertNotIn("event_url", result["event"])
        self.assertEqual(self.service.read("calendar_get_event", {**args, "include_description": True})["event"]["description"], "Private notes")

    def test_availability_unions_calendars_and_ignores_transparent_events(self):
        def agenda(calendar_url, **kwargs):
            return {"truncated": False, "events": (
                [event(start="2026-11-02T09:00:00-07:00", end="2026-11-02T10:30:00-07:00"),
                 event(start="2026-11-02T12:00:00-07:00", end="2026-11-02T13:00:00-07:00", transparency="TRANSPARENT")]
                if calendar_url == URL else
                [event(start="2026-11-02T10:00:00-07:00", end="2026-11-02T11:00:00-07:00")])}
        self.provider.agenda.side_effect = agenda
        result = self.service.read("calendar_find_free_slots", {
            "start": "2026-11-02T08:00:00-07:00", "end": "2026-11-02T13:00:00-07:00", "duration_minutes": 60})
        self.assertEqual([row["start"] for row in result["slots"]], ["2026-11-02T08:00:00-07:00", "2026-11-02T11:00:00-07:00"])
        self.assertEqual(result["slots"][-1]["available_until"], "2026-11-02T13:00:00-07:00")
        self.assertEqual(self.provider.agenda.call_count, 2)

    def test_all_day_busy_or_truncated_results_never_create_false_availability(self):
        self.provider.agenda.return_value = {"truncated": False, "events": [event(start="2026-11-02", end="2026-11-03", all_day=True)]}
        args = {"start": "2026-11-02T08:00:00-07:00", "end": "2026-11-02T13:00:00-07:00", "duration_minutes": 60}
        self.assertEqual(self.service.read("calendar_find_free_slots", args)["slots"], [])
        self.provider.agenda.return_value = {"truncated": True, "events": []}
        with self.assertRaises(CalendarError):
            self.service.read("calendar_find_free_slots", args)

    def test_audit_records_actor_operation_target_outcome_without_event_content(self):
        self.service.audit.append("calendar_update_event", "succeeded", {"calendar_id": "personal",
            "event_id": "opaque-id", "summary": "Private title", "description": "Private notes"}, "test-request")
        text = self.settings.audit_path.read_text()
        row = json.loads(text)
        self.assertEqual(row["actor"], "test-owner")
        self.assertEqual(row["operation"], "calendar_update_event")
        self.assertEqual(row["outcome"], "succeeded")
        self.assertNotIn("Private", text)
        self.assertNotIn("opaque-id", text)


@unittest.skipIf(create_server is None, "Install requirements-calendar.txt")
class CalendarProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.settings = settings_for(self.temporary.name)
        self.service = Mock(settings=self.settings, audit=AuditLog(self.settings))
        self.service.preview.return_value = ({"operation": "create", "summary": "Synthetic event"}, {"frozen": "payload"})
        self.service.write.return_value = {"created": True, "event": public_event(event())}
        self.server = create_server(service=self.service)
        self.arguments = {"calendar_id": "personal", "request_id": "a5d74bac-39e8-4543-b335-257a148d3803",
                          "summary": "Synthetic event", "start": "2026-11-02T09:00:00-07:00", "end": "2026-11-02T10:00:00-07:00", "all_day": False}

    async def test_catalog_is_provider_neutral_and_approval_is_not_a_model_argument(self):
        async with Client(self.server, mode="legacy") as session:
            catalog = await session.list_tools()
        self.assertEqual(len(catalog.tools), 9)
        for name in ("calendar_agenda", "calendar_reminders"):
            tool = next(tool for tool in catalog.tools if tool.name == name)
            self.assertTrue(tool.annotations.read_only_hint)
        self.assertTrue(all(tool.name.startswith("calendar_") for tool in catalog.tools))
        for tool in catalog.tools:
            self.assertEqual(tool.output_schema["type"], "object")
            self.assertNotIn("approved", tool.input_schema.get("properties", {}))
            self.assertNotIn("ctx", tool.input_schema.get("properties", {}))
        self.assertTrue(next(t for t in catalog.tools if t.name == "calendar_delete_event").annotations.destructive_hint)

    async def test_human_approval_reaches_write_and_is_audited(self):
        requests = []
        async def approve(_context, params):
            requests.append(params.message)
            self.assertEqual(params.requested_schema["properties"], {})
            self.assertNotIn("\n", params.message)
            return types.ElicitResult(action="accept", content={})
        async with Client(self.server, mode="legacy", elicitation_callback=approve) as session:
            result = await session.call_tool("calendar_create_event", self.arguments)
        self.assertEqual(result.structured_content["status"], "ok")
        self.assertEqual(result.structured_content, json.loads(result.content[0].text))
        self.assertIn("Synthetic event", requests[0])
        self.service.write.assert_called_once_with("calendar_create_event", {"frozen": "payload"}, approved=True)
        outcomes = [json.loads(line)["outcome"] for line in self.settings.audit_path.read_text().splitlines()]
        self.assertEqual(outcomes, ["requested", "approved", "succeeded"])

    async def test_every_calendar_tool_returns_typed_results(self):
        window = {"start": "2026-11-02T00:00:00-07:00", "end": "2026-11-03T00:00:00-07:00"}
        provider = Mock()
        provider.calendars.return_value = {"calendars": [
            {"calendar_url": URL, "name": "Synthetic calendar", "supported_components": ["VEVENT", "VTODO"]},
        ]}
        provider.supported_components.return_value = ["VEVENT", "VTODO"]
        common = {"timezone": "America/Phoenix", "window": {**window, "end_exclusive": True}, "truncated": False}
        provider.agenda.return_value = {**common, "events": [event()], "total_count": 1}
        provider.reminders.return_value = {**common, "reminders": [], "total_count": 0, "scope": "Synthetic scope"}
        provider.get_event.return_value = {"event": event()}
        provider.create_event.return_value = {"created": False, "event": event()}
        provider.update_event.return_value = {"updated": True, "event": event(summary="Updated event")}
        provider.delete_event.side_effect = [{"deleted": True, "uid": "synthetic-uid"},
                                             {"deleted": False, "status": "not_found"}]

        @contextmanager
        def factory(_settings):
            yield provider

        async def approve(_context, _params):
            return types.ElicitResult(action="accept", content={})

        server = create_server(service=CalendarService(self.settings, provider_factory=factory))
        selected = {"calendar_id": "personal"}
        single = {**selected, "event_id": event_id(event()["event_url"])}
        change = {**single, "etag": '"v1"'}

        async def call(client, name, arguments):
            result = await client.call_tool(name, arguments)
            self.assertFalse(result.is_error, result.content[0].text)
            self.assertEqual(result.structured_content, json.loads(result.content[0].text))
            return result.structured_content

        async with Client(server, mode="2026-07-28") as client:
            self.assertTrue((await call(client, "calendar_list", {}))["calendars"][0]["write_enabled"])
            agenda = await call(client, "calendar_agenda", {**window, "calendar_ids": ["personal"]})
            self.assertEqual(len(agenda["events"]), 1)
            self.assertTrue(agenda["reminders_checked"])
            self.assertEqual((await call(client, "calendar_events", {**window, **selected}))["total_count"], 1)
            self.assertEqual((await call(client, "calendar_reminders", {**window, **selected}))["reminders"], [])
            self.assertNotIn("description", (await call(client, "calendar_get_event", single))["event"])
            event_with_notes = await call(client, "calendar_get_event", {**single, "include_description": True})
            self.assertEqual(event_with_notes["event"]["description"], "Private notes")
            availability = await call(client, "calendar_find_free_slots", {**window, "duration_minutes": 60})
            self.assertTrue(availability["slots"])
            blocked = await call(client, "calendar_create_event", self.arguments)
            self.assertEqual(blocked["status"], "approval_required")
            provider.create_event.assert_not_called()

        async with Client(server, mode="legacy", elicitation_callback=approve) as client:
            self.assertFalse((await call(client, "calendar_create_event", self.arguments))["created"])
            updated = await call(client, "calendar_update_event", {**change, "summary": "Updated event"})
            self.assertEqual(updated["event"]["summary"], "Updated event")
            self.assertTrue((await call(client, "calendar_delete_event", change))["deleted"])
            self.assertEqual(await call(client, "calendar_delete_event", change), {"deleted": False, "status": "not_found"})

    async def test_invalid_agenda_limit_is_rejected_before_service_read(self):
        async with Client(self.server, mode="legacy") as client:
            result = await client.call_tool("calendar_agenda", {
                "start": "2026-11-03T00:00:00-07:00", "end": "2026-11-04T00:00:00-07:00", "limit": 501,
            })
        self.assertTrue(result.is_error)
        self.service.read.assert_not_called()

    async def test_agenda_and_reminder_reads_reach_service_without_approval(self):
        window = {"start": "2026-11-03T00:00:00-07:00", "end": "2026-11-04T00:00:00-07:00"}
        reminder = {
            "reminder_id": "synthetic-reminder", "uid": "task-1", "summary": "Synthetic task",
            "start": None, "due": "2026-11-03", "scheduled_at": "2026-11-03", "schedule_basis": "due",
            "all_day": True, "status": "NEEDS-ACTION", "recurring": False,
        }
        common = {"timezone": "America/Phoenix", "window": {**window, "end_exclusive": True}, "truncated": False}
        self.service.read.side_effect = [
            {
                **common, "events": [], "reminders": [{"calendar_id": "personal", **reminder}],
                "event_count": 0, "reminder_count": 1, "events_checked": False,
                "reminders_checked": True, "sources": [], "reminder_scope": "Synthetic scope",
            },
            {"calendar_id": "personal", "reminders": [reminder], "total_count": 1, "scope": "Synthetic scope", **common},
        ]
        async with Client(self.server, mode="legacy") as session:
            agenda = await session.call_tool("calendar_agenda", window)
            self.assertEqual(agenda.structured_content["reminder_count"], 1)
            self.assertEqual(agenda.structured_content, json.loads(agenda.content[0].text))
            self.service.read.assert_called_with("calendar_agenda", {**window, "calendar_ids": None, "limit": 100})
            result = await session.call_tool("calendar_reminders", {**window, "calendar_id": "personal"})
            self.assertEqual(json.loads(result.content[0].text)["status"], "ok")
            self.service.read.assert_called_with("calendar_reminders", {**window, "calendar_id": "personal", "limit": 100})
        self.service.write.assert_not_called()

    async def test_failed_reminder_read_is_an_error_not_an_empty_agenda(self):
        self.service.read.side_effect = CalendarError("Reminder access unavailable")
        async with Client(self.server, mode="legacy") as session:
            result = await session.call_tool("calendar_agenda", {
                "start": "2026-11-03T00:00:00-07:00", "end": "2026-11-04T00:00:00-07:00"})
        data = json.loads(result.content[0].text)
        self.assertEqual(data["status"], "error")
        self.assertNotIn("reminders", data)

    async def test_unrenderable_confirmation_never_reaches_approval_or_write(self):
        self.service.preview.return_value = ({"description": "x" * 4000}, {"frozen": "payload"})
        approval = AsyncMock()
        async with Client(self.server, mode="legacy", elicitation_callback=approval) as session:
            result = await session.call_tool("calendar_create_event", self.arguments)
        self.assertEqual(json.loads(result.content[0].text)["status"], "error")
        approval.assert_not_awaited()
        self.service.write.assert_not_called()

    async def test_decline_cancel_false_and_missing_confirmation_never_write(self):
        for action, content in (("decline", None), ("cancel", None)):
            async def reject(_context, _params):
                return types.ElicitResult(action=action, content=content)
            async with Client(self.server, mode="legacy", elicitation_callback=reject) as session:
                result = await session.call_tool("calendar_create_event", self.arguments)
                self.assertEqual(json.loads(result.content[0].text)["status"], "declined")
        async with Client(self.server, mode="legacy") as session:
            result = await session.call_tool("calendar_create_event", self.arguments)
            self.assertEqual(json.loads(result.content[0].text)["status"], "approval_required")
        self.service.write.assert_not_called()

    async def test_extra_approval_fields_are_not_accepted_as_empty_form_confirmation(self):
        async def malformed(_context, _params):
            return types.ElicitResult(action="accept", content={"approved": False})
        async with Client(self.server, mode="legacy", elicitation_callback=malformed) as session:
            result = await session.call_tool("calendar_create_event", self.arguments)
        self.assertEqual(json.loads(result.content[0].text)["status"], "approval_required")
        self.service.write.assert_not_called()

    async def test_unavailable_audit_storage_prevents_write(self):
        self.service.audit = Mock()
        self.service.audit.append.side_effect = OSError("private audit unavailable")
        async with Client(self.server, mode="legacy") as session:
            result = await session.call_tool("calendar_create_event", self.arguments)
        self.assertEqual(json.loads(result.content[0].text)["status"], "error")
        self.service.preview.assert_not_called()
        self.service.write.assert_not_called()

    async def test_uncertain_network_outcome_is_never_reported_as_success(self):
        async def approve(_context, _params):
            return types.ElicitResult(action="accept", content={})
        self.service.write.side_effect = TimeoutError("must-not-leak-private-host")
        async with Client(self.server, mode="legacy", elicitation_callback=approve) as session:
            result = await session.call_tool("calendar_create_event", self.arguments)
        text = result.content[0].text
        self.assertEqual(json.loads(text)["status"], "uncertain")
        self.assertNotIn("must-not-leak", text)

    async def test_noninteractive_terminal_cannot_approve(self):
        with patch("langgraph_client.calendar.sys.stdin", io.StringIO("yes\n")):
            result = await terminal_calendar_approval(None, SimpleNamespace(mode="form", requested_schema={"properties": {"approved": {}}}))
        self.assertEqual(result.action, "decline")

    async def test_terminal_approval_requires_an_actual_affirmative_human_reply(self):
        parameters = SimpleNamespace(mode="form", requested_schema={"properties": {}},
                                     message="Approve synthetic event at 9 AM?")
        for reply, action in (("yes\n", "accept"), ("\n", "decline"), ("no\n", "decline")):
            terminal = SimpleNamespace(isatty=lambda: True, readline=lambda: reply)
            output = io.StringIO()
            with patch("langgraph_client.calendar.sys.stdin", terminal), patch("langgraph_client.calendar.sys.stderr", output):
                result = await terminal_calendar_approval(None, parameters)
            self.assertEqual(result.action, action)
            self.assertIn("9 AM", output.getvalue())

    async def test_groundhog_calendar_request_bypasses_workout_history_routing(self):
        from langgraph_client import client
        session = SimpleNamespace(initialize=AsyncMock())
        @asynccontextmanager
        async def transport(_parameters):
            yield (None, None)
        @asynccontextmanager
        async def session_context(*_args, **_kwargs):
            yield session
        approval = AsyncMock()
        tools = [object()]
        with (
            patch.object(client, "stdio_client", transport),
            patch.object(client, "ClientSession", session_context),
            patch.object(client, "RequestTrace"),
            patch.object(client, "connect_calendar", new=AsyncMock(return_value=(tools, "calendar instructions"))) as connect,
            patch.object(client, "_route_question", new=AsyncMock()) as route,
            patch.object(client, "_ask_fallback", new=AsyncMock(return_value="Your calendar is free tomorrow.")) as fallback,
        ):
            answer = await client.ask_question("Schedule a workout tomorrow", routing_enabled=True,
                                              calendar_config="/private/synthetic-calendar.json",
                                              calendar_elicitation_callback=approval)
        self.assertEqual(answer, "Your calendar is free tomorrow.")
        route.assert_not_awaited()
        self.assertEqual(fallback.call_args.args[2].domain, "calendar")
        self.assertEqual(fallback.call_args.kwargs["calendar_tools"], tools)
        self.assertIs(connect.call_args.kwargs["elicitation_callback"], approval)

    async def test_stdio_server_and_groundhog_discovery_work_without_database_or_credentials(self):
        config = Path(self.temporary.name) / "calendar.json"
        config.write_text(json.dumps({
            "provider": "icloud", "provider_url": self.settings.provider_url, "timezone": self.settings.timezone,
            "credential_file": str(self.settings.credential_file), "audit_path": str(self.settings.audit_path),
            "keyring_service": self.settings.keyring_service, "keyring_account": self.settings.keyring_account,
            "actor": self.settings.actor, "calendars": [],
        }))
        # Discovery must not unlock a keyring or contact Apple.
        async with AsyncExitStack() as stack:
            tools, instructions = await connect_calendar(stack, config)
            self.assertEqual(len(tools), 9)
            self.assertIn("America/Phoenix", instructions)
            self.assertTrue(all(tool.name.startswith("calendar_") for tool in tools))


@unittest.skipIf(create_server is None, "Install requirements-calendar.txt")
class CalendarStdioApprovalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.create_args = {
            "calendar_id": "personal", "request_id": "a5d74bac-39e8-4543-b335-257a148d3803",
            "summary": "Synthetic event", "start": "2026-11-02T09:00:00-07:00",
            "end": "2026-11-02T10:00:00-07:00", "all_day": False,
        }

    @asynccontextmanager
    async def session(self, *, modern=True, timeout=120, callback=None, accepts_prompts=True):
        async def unused_callback(*_):
            self.fail("The server sent a reverse request on the modern connection")

        parameters = StdioServerParameters(
            command=sys.executable, args=["-c", _APPROVAL_TEST_SERVER, str(self.root), str(timeout)],
            cwd=str(Path(__file__).resolve().parent.parent),
        )
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(
                read, write, read_timeout_seconds=10,
                elicitation_callback=(callback or unused_callback) if accepts_prompts else None,
            ) as client:
                if modern:
                    self.assertIn("2026-07-28", (await client.discover()).supported_versions)
                else:
                    self.assertLess((await client.initialize()).protocol_version, "2026-07-28")
                yield client

    def writes(self):
        path = self.root / "writes.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def response(self, result):
        self.assertFalse(result.is_error, result.content)
        data = json.loads(result.content[0].text)
        self.assertEqual(result.structured_content, data)
        return data

    async def test_legacy_stdio_approval_still_uses_the_callback(self):
        async def accept(_context, params):
            self.assertIn("Synthetic event", params.message)
            self.assertEqual(params.requested_schema["properties"], {})
            return types.ElicitResult(action="accept", content={})

        async with self.session(modern=False, callback=accept) as client:
            result = await client.call_tool("calendar_create_event", self.create_args)
        self.assertEqual(self.response(result)["status"], "ok")
        self.assertEqual([row["operation"] for row in self.writes()], ["create"])

    async def test_modern_create_update_and_delete_use_the_same_preview_and_audit_id(self):
        target = {"calendar_id": "personal", "event_id": event_id(URL + "event.ics"), "etag": '"v1"'}
        async with self.session() as client:
            for action, args, preview_field, expected in (
                ("create", self.create_args, "changes", "Synthetic event"),
                ("update", {**target, "summary": "Renamed"}, "changes", "Renamed"),
                ("delete", target, "event", "Original"),
            ):
                name = f"calendar_{action}_event"
                pending = await client.call_tool(name, args, allow_input_required=True)
                self.assertIsInstance(pending, types.InputRequiredResult)
                key, prompt = next(iter(pending.input_requests.items()))
                self.assertEqual(prompt.params.requested_schema["properties"], {})
                preview = json.loads(prompt.params.message.split(". ", 2)[2])
                self.assertEqual(preview["operation"], name)
                self.assertEqual(preview["calendar_id"], "personal")
                self.assertEqual(preview[preview_field]["summary"], expected)
                result = await client.call_tool(
                    name, args, request_state=pending.request_state,
                    input_responses={key: types.ElicitResult(action="accept", content={})},
                )
                self.assertEqual(self.response(result)["status"], "ok")
        records = self.writes()
        self.assertEqual([row["operation"] for row in records], ["create", "update", "delete"])
        self.assertEqual(records[1]["arguments"]["summary"], "Renamed")
        audit = [json.loads(line) for line in (self.root / "audit.jsonl").read_text().splitlines()]
        self.assertEqual([row["outcome"] for row in audit], ["requested", "approved", "succeeded"] * 3)
        for index in range(0, len(audit), 3):
            self.assertEqual(len({row["request_id"] for row in audit[index:index + 3]}), 1)

    async def test_modern_approval_rejects_missing_declined_cancelled_and_malformed_answers(self):
        tool = "calendar_create_event"
        async with self.session(accepts_prompts=False) as client:
            result = await client.call_tool(tool, self.create_args)
            self.assertEqual(self.response(result)["status"], "approval_required")
        async with self.session() as client:
            for answer, expected in (
                (None, "approval_required"), (types.ElicitResult(action="decline"), "declined"),
                (types.ElicitResult(action="cancel"), "declined"),
                (types.ElicitResult(action="accept", content={"approved": True}), "approval_required"),
            ):
                with self.subTest(answer=answer):
                    pending = await client.call_tool(tool, self.create_args, allow_input_required=True)
                    key = next(iter(pending.input_requests))
                    result = await client.call_tool(
                        tool, self.create_args, request_state=pending.request_state,
                        input_responses={key: answer} if answer is not None else None,
                    )
                    self.assertEqual(self.response(result)["status"], expected)
                    replay = await client.call_tool(
                        tool, self.create_args, request_state=pending.request_state,
                        input_responses={key: types.ElicitResult(action="accept", content={})},
                    )
                    self.assertEqual(self.response(replay)["status"], "approval_required")
        self.assertEqual(self.writes(), [])

    async def test_modern_approval_binds_arguments_and_concurrent_replays_can_only_write_once(self):
        tool = "calendar_create_event"
        async with self.session() as client:
            pending = await client.call_tool(tool, self.create_args, allow_input_required=True)
            responses = {next(iter(pending.input_requests)): types.ElicitResult(action="accept", content={})}
            with self.assertRaises(MCPError):
                await client.call_tool(tool, {**self.create_args, "summary": "Different event"},
                                       request_state=pending.request_state, input_responses=responses)
            unsolicited = await client.call_tool(tool, self.create_args, input_responses=responses)
            self.assertEqual(self.response(unsolicited)["status"], "approval_required")
            self.assertEqual(self.writes(), [])
            results = await asyncio.gather(*(
                client.call_tool(tool, self.create_args, request_state=pending.request_state, input_responses=responses)
                for _ in range(2)
            ))
            self.assertCountEqual([self.response(result)["status"] for result in results],
                                  ["ok", "approval_required"])
        self.assertEqual(len(self.writes()), 1)

    async def test_modern_expired_approval_cannot_write(self):
        async with self.session(timeout=0.05) as client:
            pending = await client.call_tool("calendar_create_event", self.create_args, allow_input_required=True)
            await asyncio.sleep(0.1)
            with self.assertRaises(MCPError):
                await client.call_tool(
                    "calendar_create_event", self.create_args, request_state=pending.request_state,
                    input_responses={next(iter(pending.input_requests)): types.ElicitResult(action="accept", content={})},
                )
        self.assertEqual(self.writes(), [])

    async def test_modern_update_rechecks_etag_after_human_approval(self):
        args = {"calendar_id": "personal", "event_id": event_id(URL + "event.ics"),
                "etag": '"v1"', "summary": "Renamed"}
        async with self.session() as client:
            pending = await client.call_tool("calendar_update_event", args, allow_input_required=True)
            (self.root / "etag").write_text('"v2"')
            result = await client.call_tool(
                "calendar_update_event", args, request_state=pending.request_state,
                input_responses={next(iter(pending.input_requests)): types.ElicitResult(action="accept", content={})},
            )
            self.assertIn("ETag", self.response(result)["message"])
        self.assertEqual(self.writes(), [])


_APPROVAL_TEST_SERVER = """
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from icalendar import Calendar, Event

from calendar_mcp import server
from calendar_mcp.service import CalendarService
from integrations.icloud_calendar import ICloudCalendar, event_fields
from tests.test_calendar_mcp import URL, event, settings_for

root = Path(sys.argv[1])
server.APPROVAL_TIMEOUT_SECONDS = float(sys.argv[2])

def load(_calendar, _url):
    held_event = Event()
    held_event.add("UID", "synthetic-uid")
    for name, value in event_fields(event()).items():
        held_event.add(name, value)
    calendar = Calendar()
    calendar.add_component(held_event)
    tag = (root / "etag").read_text() if (root / "etag").exists() else '"v1"'
    return SimpleNamespace(get_icalendar_instance=lambda: calendar, url=URL + "event.ics",
                           props={"{DAV:}getetag": tag})

def record_write(operation, arguments):
    with (root / "writes.jsonl").open("a") as stream:
        stream.write(json.dumps({"operation": operation, "arguments": arguments}) + "\\n")
    if operation == "delete":
        return {"deleted": True, "uid": "synthetic-uid"}
    updated = event(summary=arguments["summary"])
    return {"created" if operation == "create" else "updated": True, "event": updated}

settings = settings_for(root)
provider = Mock()
provider.supported_components.return_value = ["VEVENT"]
provider.get_event.return_value = {"event": event()}
provider.create_event.side_effect = lambda **args: record_write("create", args)
provider.update_event.side_effect = lambda **args: record_write("update", args)
provider.delete_event.side_effect = lambda **args: record_write("delete", args)

@contextmanager
def factory(_):
    if (root / "etag").exists():
        dav = Mock()
        adapter = ICloudCalendar(dav, calendar_urls=[URL], writable_calendar_urls=[URL],
                                 display_timezone=settings.timezone)
        adapter._calendar = lambda *_, **__: object()
        adapter._load = load
        dav.put.side_effect = lambda *_, **__: record_write("update", {})
        yield adapter
    else:
        yield provider

server.create_server(service=CalendarService(settings, provider_factory=factory)).run()
"""
