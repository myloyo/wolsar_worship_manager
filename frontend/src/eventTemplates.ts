import type { Dayjs } from "dayjs";
import { inferEventKind } from "./eventKinds";
export type TeamSlot = {
  ministry_role_id: number;
  slot_number: number;
  user_ministry_role_id: number | null;
};
export type EventTemplate = {
  id: string;
  name: string;
  start_time: string | null;
  event_kind: string | null;
  reminders_enabled: boolean;
  additional_info: string | null;
  rehearsal_offset_minutes: number | null;
  role_slots: TeamSlot[];
};
export type EventDraft = {
  event_kind?: string;
  event_name: string;
  starts_at: string;
  rehearsal_at: string | null;
  reminders_enabled: boolean;
  timezone: string;
  additional_info: string | null;
  role_slots: TeamSlot[];
};
export function withStartTime(day: Dayjs, startTime: string) {
  const [hours, minutes] = startTime.split(":").map(Number);
  return day.hour(hours).minute(minutes).second(0).millisecond(0);
}

export function applyTemplate(template: EventTemplate, day?: Dayjs | null) {
  const startsAt =
    day && template.start_time ? withStartTime(day, template.start_time) : day;
  return {
    event_name: template.name,
    event_kind: template.event_kind ?? inferEventKind(template.name),
    starts_at: startsAt ?? null,
    reminders_enabled: template.reminders_enabled,
    additional_info: template.additional_info,
    role_slots: template.role_slots.map((slot) => ({ ...slot })),
    rehearsal_at:
      startsAt && template.rehearsal_offset_minutes != null
        ? startsAt.subtract(template.rehearsal_offset_minutes, "minute")
        : null,
  };
}
export function numberSlots(slots: TeamSlot[]): TeamSlot[] {
  const counts = new Map<number, number>();
  return slots.map((slot) => {
    const number = (counts.get(slot.ministry_role_id) || 0) + 1;
    counts.set(slot.ministry_role_id, number);
    return {
      ...slot,
      slot_number: number,
      user_ministry_role_id: slot.user_ministry_role_id ?? null,
    };
  });
}
