"""Public argument and result types for the calendar and Mac Reminders tools."""

from typing import Annotated, Generic, Literal, TypeVar

from pydantic import ConfigDict, Field, RootModel
from typing_extensions import NotRequired, TypedDict


WindowStart = Annotated[str, Field(description="Inclusive ISO timestamp with an explicit UTC offset.")]
WindowEnd = Annotated[str, Field(description="Exclusive ISO timestamp with an explicit UTC offset.")]
AgendaLimit = Annotated[int, Field(strict=True, ge=1, le=500)]
AvailabilityLimit = Annotated[int, Field(strict=True, ge=1, le=100)]
DurationMinutes = Annotated[int, Field(strict=True, ge=1, le=1440)]
EventDate = Annotated[str, Field(description="YYYY-MM-DD for all-day events or an ISO timestamp with an explicit UTC offset.")]
EventText = Annotated[str, Field(max_length=16000)]
EventId = Annotated[str, Field(min_length=1, max_length=8192, description="Opaque event_id returned by a calendar read.")]
ETag = Annotated[str, Field(min_length=1, description="Current event ETag returned by calendar_get_event.")]


class Window(TypedDict):
    start: WindowStart
    end: WindowEnd
    end_exclusive: Literal[True]


class Event(TypedDict):
    event_id: str
    uid: str
    etag: str | None
    summary: str
    start: EventDate
    end: EventDate
    all_day: bool
    location: str
    status: NotRequired[str]
    recurrence_id: NotRequired[EventDate | None]
    recurring: bool
    editable: NotRequired[bool]
    description: NotRequired[str]


class AgendaEvent(Event):
    calendar_id: str


class Reminder(TypedDict):
    uid: str
    summary: str
    start: EventDate | None
    due: EventDate | None
    scheduled_at: EventDate
    schedule_basis: Literal["due", "start"]
    all_day: bool
    status: str
    priority: NotRequired[int]
    recurrence_id: NotRequired[EventDate | None]
    recurring: bool
    list_name: NotRequired[str]


class CalendarReminder(Reminder):
    reminder_id: str


class AgendaReminder(CalendarReminder):
    calendar_id: str


class MacReminder(Reminder):
    event_url: str


class CalendarCollection(TypedDict):
    calendar_id: str
    name: str | None
    read_enabled: bool
    write_enabled: bool
    reminder_write_enabled: Literal[False]
    supported_components: list[str]


class AgendaSource(TypedDict):
    calendar_id: str
    supported_components: list[str]
    events_checked: bool
    reminders_checked: bool
    event_count: NotRequired[int]
    reminder_count: NotRequired[int]
    reminder_scope: NotRequired[str]
    reminder_source: NotRequired[str]


class WindowResult(TypedDict):
    status: Literal["ok"]
    timezone: str
    window: Window
    truncated: bool


class CountedWindow(WindowResult):
    total_count: int


class CalendarList(TypedDict):
    status: Literal["ok"]
    timezone: str
    calendars: list[CalendarCollection]


class CalendarAgenda(WindowResult):
    events: list[AgendaEvent]
    reminders: list[AgendaReminder]
    event_count: int
    reminder_count: int
    events_checked: bool
    reminders_checked: bool
    sources: list[AgendaSource]
    reminder_scope: str


class CalendarEvents(CountedWindow):
    calendar_id: str
    events: list[Event]


class CalendarReminders(CountedWindow):
    calendar_id: str
    reminders: list[CalendarReminder]
    scope: str


class AppleRemindersAgenda(CountedWindow):
    reminders: list[MacReminder]
    scope: str
    source: str


class CalendarEvent(TypedDict):
    status: Literal["ok"]
    calendar_id: str
    event: Event


class Slot(TypedDict):
    start: WindowStart
    end: WindowEnd
    available_until: WindowEnd


class CalendarAvailability(CountedWindow):
    slots: list[Slot]
    calendar_ids: list[str]
    excluded_task_collection_ids: list[str]
    duration_minutes: DurationMinutes
    interpretation: str


class EventCreated(TypedDict):
    status: Literal["ok"]
    created: bool
    event: Event


class EventUpdated(TypedDict):
    status: Literal["ok"]
    updated: bool
    event: Event


class EventDeleted(TypedDict):
    status: Literal["ok"]
    deleted: Literal[True]
    uid: str


class EventAlreadyAbsent(TypedDict):
    status: Literal["not_found"]
    deleted: Literal[False]


class ApprovalOutcome(TypedDict):
    status: Literal["approval_required", "declined"]
    message: str


class ReadError(TypedDict):
    status: Literal["error"]
    message: str
    retry_guidance: str


class WriteError(TypedDict):
    status: Literal["error", "uncertain"]
    message: str
    retry_guidance: str


_Result = TypeVar("_Result")


class CalendarResult(RootModel[_Result], Generic[_Result]):
    # All variants are objects. Advertise that explicitly for legacy MCP clients.
    model_config = ConfigDict(strict=True, json_schema_extra={"type": "object"})


ListResult = CalendarResult[CalendarList | ReadError]
AgendaResult = CalendarResult[CalendarAgenda | ReadError]
RemindersResult = CalendarResult[CalendarReminders | ReadError]
EventsResult = CalendarResult[CalendarEvents | ReadError]
EventResult = CalendarResult[CalendarEvent | ReadError]
AvailabilityResult = CalendarResult[CalendarAvailability | ReadError]
CreateResult = CalendarResult[EventCreated | ApprovalOutcome | WriteError]
UpdateResult = CalendarResult[EventUpdated | ApprovalOutcome | WriteError]
DeleteResult = CalendarResult[EventDeleted | EventAlreadyAbsent | ApprovalOutcome | WriteError]
MacRemindersResult = CalendarResult[AppleRemindersAgenda]
