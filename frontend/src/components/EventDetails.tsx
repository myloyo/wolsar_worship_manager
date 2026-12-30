import AssignmentStatus from "./AssignmentStatus";
import EventEdit, { type EventEditValues } from "./EventEdit";
import { useEffect, useState } from "react";
import { EditOutlined } from "@ant-design/icons";
import {
  Button,
  Alert,
  Select,
  Descriptions,
  Drawer,
  Input,
  Popconfirm,
  Space,
  Switch,
  message,
} from "antd";
import { readableEventNotes } from "../eventText";
import { roleAllowsEvent } from "../eventKinds";
import { api, json } from "../api";
import { serviceDate } from "../calendarDates";
import type { CalendarEvent, Member, Profile, Slot } from "../types";

type Props = {
  event: CalendarEvent | null;
  members: Member[];
  profile: Profile;
  canManage: boolean;
  canAssign: boolean;
  ministryId: number | undefined;
  onAssign: (slot: Slot, value: number | undefined) => Promise<void>;
  canParticipate: boolean;
  demo: boolean;
  onClose: () => void;
  onRefresh: (eventId: number, updated?: CalendarEvent) => Promise<void>;
  onDeleted: () => void;
};
export default function EventDetails({
  event,
  members,
  profile,
  canManage,
  canAssign,
  ministryId,
  onAssign,
  canParticipate,
  demo,
  onClose,
  onRefresh,
  onDeleted,
}: Props) {
  const [saving, setSaving] = useState(false);
  const [editingEvent, setEditingEvent] = useState<CalendarEvent | null>(null);
  const [roles, setRoles] = useState<{ id: number; name: string }[]>([]);
  const [roleId, setRoleId] = useState<number>();
  const [personRoleId, setPersonRoleId] = useState<number>();
  const [failure, setFailure] = useState("");
  const [canEditContent, setCanEditContent] = useState(false);
  const [songsText, setSongsText] = useState("");
  const [clothingText, setClothingText] = useState("");
  const [notificationsEnabled, setNotificationsEnabled] = useState(false);
  const [notificationsLoading, setNotificationsLoading] = useState(true);
  const assignmentKey = event?.role_slots
    .map((slot) => `${slot.id}:${slot.user_ministry_role_id}`)
    .join(",");
  useEffect(() => {
    let active = true;
    setNotificationsLoading(true);
    if (!event) return;
    if (demo) {
      setNotificationsEnabled(true);
      setNotificationsLoading(false);
      return;
    }
    void api<{ enabled: boolean }>(
      `/portal/events/${event.event_id}/notifications`,
    )
      .then((result) => {
        if (active) setNotificationsEnabled(result.enabled);
      })
      .catch((error) => {
        if (active) setFailure(error.message);
      })
      .finally(() => {
        if (active) setNotificationsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [event?.event_id, assignmentKey, demo]);
  const toggleNotifications = async (enabled: boolean) => {
    if (!event || demo) return;
    setNotificationsLoading(true);
    try {
      await api(
        `/portal/events/${event.event_id}/notifications`,
        json("PUT", { enabled }),
      );
      setNotificationsEnabled(enabled);
    } catch (error) {
      notice.error((error as Error).message);
    } finally {
      setNotificationsLoading(false);
    }
  };
  const deleteEvent = async () => {
    if (!event || demo) return;
    setSaving(true);
    try {
      await api(`/portal/events/${event.event_id}`, { method: "DELETE" });
      notice.success("Событие удалено");
      onClose();
      onDeleted();
    } catch (error) {
      notice.error((error as Error).message);
    } finally {
      setSaving(false);
    }
  };
  useEffect(() => {
    setSongsText(event?.songs_text || "");
    setClothingText(event?.clothing_text || "");
  }, [
    event?.event_id,
    event?.content_revision,
    event?.songs_text,
    event?.clothing_text,
  ]);
  useEffect(() => {
    setCanEditContent(false);
    if (!event || demo) return;
    let active = true;
    void api<{ can_edit: boolean }>(
      `/portal/events/${event.event_id}/content-permission`,
    )
      .then((result) => {
        if (active) setCanEditContent(result.can_edit);
      })
      .catch((error) => {
        if (active) setFailure(error.message);
      });
    return () => {
      active = false;
    };
  }, [event?.event_id, assignmentKey, demo]);
  const saveContent = async () => {
    if (!event) return;
    setSaving(true);
    setFailure("");
    try {
      await api(
        `/portal/events/${event.event_id}/content`,
        json("PUT", {
          revision: event.content_revision || 0,
          songs_text: songsText,
          clothing_text: clothingText,
        }),
      );
      notice.success(
        "Информация сохранена. Уведомления поставлены в очередь участникам",
      );
      await onRefresh(event.event_id);
    } catch (error) {
      setFailure(
        error instanceof Error ? error.message : "Не удалось сохранить",
      );
    } finally {
      setSaving(false);
    }
  };
  const saveDetails = async (values: EventEditValues) => {
    if (!editingEvent?.revision) return;
    setSaving(true);
    const eventId = editingEvent.event_id;
    try {
      const updated = await api<CalendarEvent>(
        `/portal/events/${eventId}`,
        json("PUT", { ...values, revision: editingEvent.revision }),
      );
      await onRefresh(eventId, updated);
      setEditingEvent(null);
      notice.success("Событие сохранено");
    } catch (error) {
      if ((error as { status?: number }).status === 409) {
        await onRefresh(eventId);
      }
      throw error;
    } finally {
      setSaving(false);
    }
  };
  useEffect(() => {
    setEditingEvent(null);
    setRoleId(undefined);
    setPersonRoleId(undefined);
    setFailure("");
    if (!event || !ministryId) return;
    if (demo) {
      setRoles([
        ...new Map(
          members.flatMap((member) =>
            member.roles.map(
              (role) => [role.id, { id: role.id, name: role.name }] as const,
            ),
          ),
        ).values(),
      ]);
    } else {
      void api<{ id: number; name: string }[]>(
        `/portal/ministries/${ministryId}/roles`,
      )
        .then(setRoles)
        .catch((error) => setFailure(error.message));
    }
  }, [event?.event_id, ministryId, demo]);
  const addParticipant = async () => {
    if (!event || !roleId) return;
    if (demo) {
      notice.info("Назначения в демо не сохраняются");
      return;
    }
    setSaving(true);
    setFailure("");
    try {
      await api(
        `/portal/events/${event.event_id}/role-slots`,
        json("POST", {
          ministry_role_id: roleId,
          user_ministry_role_id: personRoleId ?? null,
        }),
      );
      notice.success(
        personRoleId
          ? "Служитель назначен на событие"
          : "Место добавлено в состав",
      );
      setRoleId(undefined);
      setPersonRoleId(undefined);
      await onRefresh(event.event_id);
    } catch (error) {
      setFailure(
        error instanceof Error
          ? error.message
          : "Не удалось назначить служителя",
      );
    } finally {
      setSaving(false);
    }
  };
  const [notice, contextHolder] = message.useMessage();
  const participation = async (slot: Slot, withdraw = false) => {
    if (!event) return;
    if (demo) {
      notice.info("Участие в демо не сохраняется");
      return;
    }
    setSaving(true);
    try {
      if (withdraw) {
        const assignments = await api<{ slot_id: number; revision: string }[]>(
          "/portal/me/assignments",
        );
        const assignment = assignments.find((item) => item.slot_id === slot.id);
        if (!assignment)
          throw new Error("Назначение изменилось. Обновите событие");
        await api(
          `/portal/me/assignments/${slot.id}`,
          json("PUT", { accept: false, revision: assignment.revision }),
        );
      } else
        await api(
          `/events/${event.event_id}/participation${withdraw ? "/" + slot.ministry_role_id : ""}`,
          withdraw
            ? { method: "DELETE" }
            : json("PUT", { ministry_role_id: slot.ministry_role_id }),
        );
      await onRefresh(event.event_id);
    } catch (error) {
      notice.error((error as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const drawer = {
    className: "event-details-drawer",
    open: !!event,
    onClose: () => {
      setEditingEvent(null);
      onClose();
    },
    width: "min(100vw, 430px)",
  };
  if (canManage && editingEvent && editingEvent.event_id === event?.event_id) {
    return (
      <Drawer {...drawer} title="Редактировать событие">
        {contextHolder}
        <EventEdit
          event={editingEvent}
          saving={saving}
          onSave={saveDetails}
          onCancel={() => setEditingEvent(null)}
        />
      </Drawer>
    );
  }

  return (
    <Drawer {...drawer} title={event?.event_name}>
      {contextHolder}
      {canManage && event?.revision && !demo && (
        <Button
          block
          icon={<EditOutlined />}
          disabled={saving}
          style={{ marginBottom: 16 }}
          onClick={() => setEditingEvent(event)}
        >
          Редактировать событие
        </Button>
      )}
      {event && (
        <Descriptions
          size="small"
          column={1}
          items={[
            {
              key: "date",
              label: "Начало",
              children: serviceDate(event.starts_at).format(
                "D MMMM YYYY, HH:mm",
              ),
            },
            ...(event.rehearsal_at
              ? [
                  {
                    key: "rehearsal",
                    label: "Репетиция",
                    children: serviceDate(event.rehearsal_at).format(
                      "D MMMM, HH:mm",
                    ),
                  },
                ]
              : []),
            ...(event.additional_info
              ? [
                  {
                    key: "notes",
                    label: "Заметки для команды",
                    children: (
                      <div className="event-notes">
                        {readableEventNotes(event.additional_info)}
                      </div>
                    ),
                  },
                ]
              : []),
          ]}
        />
      )}
      <section className="event-notifications-control">
        <span>Уведомления об этом событии</span>
        <Switch
          size="small"
          aria-label="Уведомления об этом событии"
          checked={notificationsEnabled}
          loading={notificationsLoading}
          disabled={demo || notificationsLoading}
          onChange={(value) => void toggleNotifications(value)}
        />
      </section>
      {(canEditContent || event?.songs_text || event?.clothing_text) && (
        <h3>Песни и одежда</h3>
      )}
      {canEditContent && (
        <>
          <label htmlFor="event-songs">Список песен</label>
          <Input.TextArea
            id="event-songs"
            rows={5}
            maxLength={10000}
            value={songsText}
            onChange={(change) => setSongsText(change.target.value)}
          />
          <label htmlFor="event-clothing">Одежда</label>
          <Input.TextArea
            id="event-clothing"
            rows={3}
            maxLength={4000}
            value={clothingText}
            onChange={(change) => setClothingText(change.target.value)}
          />
          <Button
            style={{ marginTop: 12 }}
            loading={saving}
            onClick={() => void saveContent()}
          >
            Сохранить и уведомить участников
          </Button>
        </>
      )}
      {!canEditContent && event?.songs_text && (
        <>
          <strong>Список песен</strong>
          <p className="event-notes">{event.songs_text}</p>
        </>
      )}
      {!canEditContent && event?.clothing_text && (
        <>
          <strong>Одежда</strong>
          <p className="event-notes">{event.clothing_text}</p>
        </>
      )}
      <h3>Участники события</h3>
      {failure && (
        <Alert type="error" message={failure} style={{ marginBottom: 16 }} />
      )}
      {canAssign && (
        <section className="event-participant-editor">
          <h4>Добавить место в составе</h4>
          <Select
            aria-label="Роль на событии"
            placeholder="Выберите роль"
            value={roleId}
            showSearch
            optionFilterProp="label"
            style={{ width: "100%", marginBottom: 12 }}
            options={roles.map((role) => ({
              value: role.id,
              label: role.name,
            }))}
            onChange={(value) => {
              setRoleId(value);
              setPersonRoleId(undefined);
            }}
          />
          <Select
            aria-label="Служитель на событии"
            placeholder="Служитель — можно выбрать позже"
            value={personRoleId}
            disabled={!roleId}
            showSearch
            optionFilterProp="label"
            style={{ width: "100%", marginBottom: 12 }}
            onChange={setPersonRoleId}
            options={members.flatMap((member) =>
              member.roles
                .filter(
                  (role) =>
                    role.id === roleId &&
                    roleAllowsEvent(role, event?.event_kind || "other"),
                )
                .map((role) => ({
                  value: role.user_ministry_role_id,
                  label: `${member.name} ${member.surname}`,
                })),
            )}
            notFoundContent="В команде нет участников с этой ролью"
          />
          <Button
            type="primary"
            loading={saving}
            disabled={!roleId}
            onClick={() => void addParticipant()}
          >
            {personRoleId ? "Назначить на событие" : "Добавить место"}
          </Button>
        </section>
      )}
      {!event?.role_slots.length && (
        <p className="subtle">На событие пока никто не назначен.</p>
      )}

      {event?.role_slots.map((slot) => {
        const person = members.find((member) =>
          member.roles.some(
            (role) => role.user_ministry_role_id === slot.user_ministry_role_id,
          ),
        );
        const ownRole = members
          .find((member) => member.id === profile.id)
          ?.roles.find((role) => role.id === slot.ministry_role_id);
        const roleName =
          roles.find((role) => role.id === slot.ministry_role_id)?.name ||
          members
            .flatMap((member) => member.roles)
            .find((role) => role.id === slot.ministry_role_id)?.name;
        const roleLabel =
          (roleName || "Роль") +
          (event.role_slots.filter(
            (current) => current.ministry_role_id === slot.ministry_role_id,
          ).length > 1
            ? ` ${slot.slot_number}`
            : "");
        return (
          <div className="event-role" key={slot.id}>
            <div className="event-assignment-grid">
              <div className="event-assignment-role">
                <span>{roleLabel}</span>
                {person ? (
                  <AssignmentStatus status={slot.confirmation_status} />
                ) : (
                  <small>Свободно</small>
                )}
              </div>
              {canAssign ? (
                <Select
                  aria-label={`Назначение: ${roleLabel}`}
                  placeholder="Выберите служителя"
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  className="event-assignment-person"
                  disabled={saving}
                  value={slot.user_ministry_role_id ?? undefined}
                  onChange={(value) => {
                    setSaving(true);
                    void onAssign(slot, value).finally(() => setSaving(false));
                  }}
                  options={members.flatMap((member) =>
                    member.roles
                      .filter(
                        (role) =>
                          role.id === slot.ministry_role_id &&
                          roleAllowsEvent(role, event.event_kind || "other"),
                      )
                      .map((role) => ({
                        value: role.user_ministry_role_id,
                        label: `${member.name} ${member.surname}`,
                      })),
                  )}
                />
              ) : (
                <span className="event-assignment-name">
                  {person
                    ? `${person.name} ${person.surname}`
                    : "Пока не назначен"}
                </span>
              )}
            </div>
            {canParticipate &&
              ownRole &&
              (person?.id === profile.id || !person) && (
                <Space>
                  {slot.confirmation_status === "pending" && (
                    <Button
                      size="small"
                      loading={saving}
                      onClick={() => void participation(slot)}
                    >
                      Подтвердить участие
                    </Button>
                  )}
                  {person?.id === profile.id &&
                    slot.confirmation_status !== "replacement" && (
                      <Popconfirm
                        title="Запросить замену?"
                        description="Координатор и админы получат уведомление. До назначения замены вы остаётесь в составе."
                        onConfirm={() => participation(slot, true)}
                        okText="Запросить"
                        cancelText="Отмена"
                      >
                        <Button size="small" danger disabled={saving}>
                          Запросить замену
                        </Button>
                      </Popconfirm>
                    )}
                </Space>
              )}
            {slot.confirmation_status === "replacement" && (
              <p className="subtle">Запрошена замена</p>
            )}
          </div>
        );
      })}
      {canManage && (
        <Popconfirm
          title="Удалить событие?"
          description="Будет удалено только это событие со всеми назначениями. Отменить удаление нельзя."
          okText="Удалить"
          cancelText="Отмена"
          onConfirm={deleteEvent}
        >
          <Button
            danger
            loading={saving}
            disabled={demo}
            style={{ marginTop: 32 }}
          >
            Удалить событие
          </Button>
        </Popconfirm>
      )}
    </Drawer>
  );
}
