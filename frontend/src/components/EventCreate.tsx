import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  DatePicker,
  Form,
  Input,
  Modal,
  Segmented,
  Select,
  Space,
  Switch,
} from "antd";
import { PlusOutlined } from "@ant-design/icons";
import dayjs, { type Dayjs } from "dayjs";
import { api, json } from "../api";
import { serviceNow, serviceTimezone, serviceWallTime } from "../calendarDates";
import { eventKinds, inferEventKind } from "../eventKinds";
import {
  applyTemplate,
  numberSlots,
  withStartTime,
  type EventDraft,
  type EventTemplate,
  type TeamSlot,
} from "../eventTemplates";
import type { Member } from "../types";
import DateTimeInput from "./DateTimeInput";
import EventTeamFields, { type RoleOption } from "./EventTeamFields";
import EventTemplateEditor from "./EventTemplateEditor";

type Mode = "custom" | "template" | "month";
type MonthResult = { created: number; skipped: number };

export default function EventCreate({
  open,
  initialMode,
  month,
  ministryId,
  demo,
  canManageTemplates,
  members,
  onClose,
  onCreate,
  onMonthCreated,
}: {
  open: boolean;
  initialMode: "single" | "month";
  month: Dayjs;
  ministryId: number;
  demo: boolean;
  canManageTemplates: boolean;
  members: Member[];
  onClose: () => void;
  onCreate: (draft: EventDraft) => Promise<void>;
  onMonthCreated: (result: MonthResult) => void;
}) {
  const [form] = Form.useForm();
  const [mode, setMode] = useState<Mode>("custom");
  const [templates, setTemplates] = useState<EventTemplate[]>([]);
  const [roles, setRoles] = useState<RoleOption[]>([]);
  const [defaultSlots, setDefaultSlots] = useState<TeamSlot[]>([]);
  const [selectedId, setSelectedId] = useState<string>();
  const [monthIds, setMonthIds] = useState<string[]>([]);
  const [dates, setDates] = useState<Record<string, Dayjs[]>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [editor, setEditor] = useState(false);
  const [editing, setEditing] = useState<EventTemplate>();
  const selected = templates.find((template) => template.id === selectedId);
  const monthTemplates = templates.filter((template) =>
    monthIds.includes(template.id),
  );
  const now = serviceNow();
  const today = dayjs(now.format("YYYY-MM-DD"));
  const monthDate = dayjs(month.format("YYYY-MM-01"));
  const endpoint = `/portal/ministries/${ministryId}/templates`;

  useEffect(() => {
    if (!open) return;
    let active = true;
    setError("");
    setLoading(true);
    setMode(initialMode === "month" ? "month" : "custom");
    setMonthIds([]);
    setDates({});
    form.resetFields();
    const load = async () => {
      try {
        const [items, roleList, slots]: [
          EventTemplate[],
          RoleOption[],
          TeamSlot[],
        ] = demo
          ? [
              templates,
              Array.from(
                new Map(
                  members.flatMap((member) =>
                    member.roles.map(
                      (role) =>
                        [role.id, { id: role.id, name: role.name }] as const,
                    ),
                  ),
                ).values(),
              ),
              [],
            ]
          : await Promise.all([
              api<EventTemplate[]>(endpoint),
              api<RoleOption[]>(`/portal/ministries/${ministryId}/roles`),
              api<TeamSlot[]>(endpoint + "/default-slots"),
            ]);
        if (!active) return;
        setTemplates(items);
        setRoles(roleList);
        setDefaultSlots(slots);
        setSelectedId(items[0]?.id);
        if (initialMode === "month") {
          const ready = items.filter((template) => template.start_time);
          if (ready.length === 1) setMonthIds([ready[0].id]);
        } else if (items[0]) {
          setMode("template");
          form.setFieldsValue(applyTemplate(items[0]));
        } else {
          form.setFieldsValue({
            event_kind: "other",
            reminders_enabled: true,
            role_slots: slots,
          });
        }
      } catch (error) {
        if (active) setError((error as Error).message);
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => {
      active = false;
    };
  }, [open, endpoint, demo, initialMode, form, ministryId]);

  const choose = (template: EventTemplate) => {
    setSelectedId(template.id);
    form.setFieldsValue(
      applyTemplate(template, form.getFieldValue("starts_at")),
    );
  };
  const changeMode = (next: Mode) => {
    setMode(next);
    setError("");
    if (next === "template" && selected) choose(selected);
    if (next === "custom") {
      form.setFieldsValue({
        event_name: "",
        event_kind: "other",
        additional_info: null,
        rehearsal_at: null,
        role_slots: defaultSlots.map((slot) => ({ ...slot })),
        reminders_enabled: true,
      });
    }
  };
  const openEditor = (template?: EventTemplate) => {
    setEditing(template);
    setEditor(true);
  };
  const submit = async () => {
    setError("");
    setSaving(true);
    try {
      if (mode === "month") {
        const result = await api<MonthResult>(
          endpoint + "/month",
          json("POST", {
            month: month.format("YYYY-MM"),
            templates: monthTemplates.map((template) => ({
              template_id: template.id,
              dates: dates[template.id].map((date) =>
                date.format("YYYY-MM-DD"),
              ),
            })),
          }),
        );
        onMonthCreated(result);
      } else {
        const values = await form.validateFields();
        const startsAt = serviceWallTime(values.starts_at);
        const rehearsalAt = values.rehearsal_at
          ? serviceWallTime(values.rehearsal_at)
          : null;
        if (rehearsalAt?.isAfter(startsAt))
          throw new Error("Репетиция должна начинаться до события");
        await onCreate({
          event_name: values.event_name.trim(),
          event_kind: values.event_kind || inferEventKind(values.event_name),
          starts_at: startsAt.format(),
          timezone: serviceTimezone,
          additional_info: values.additional_info || null,
          rehearsal_at: rehearsalAt?.format() ?? null,
          reminders_enabled: values.reminders_enabled,
          role_slots: numberSlots(values.role_slots || []),
        });
      }
      onClose();
    } catch (error) {
      if (error instanceof Error) setError(error.message);
    } finally {
      setSaving(false);
    }
  };
  const canSubmitMonth =
    monthTemplates.length > 0 &&
    monthTemplates.every((template) => dates[template.id]?.length);
  return (
    <>
      <Modal
        title={
          mode === "month"
            ? `События на ${month.format("MMMM YYYY")}`
            : "Создать событие"
        }
        open={open}
        forceRender
        style={{ top: 24 }}
        styles={{
          body: {
            maxHeight: "calc(100dvh - 210px)",
            overflowY: "auto",
            paddingRight: 6,
          },
        }}
        onCancel={() => {
          if (!saving) onClose();
        }}
        onOk={() => void submit()}
        confirmLoading={saving}
        okButtonProps={{
          disabled:
            loading ||
            (mode === "month" && !canSubmitMonth) ||
            (mode === "template" && !selected),
        }}
        okText={mode === "month" ? "Создать события" : "Создать событие"}
        cancelText="Отмена"
        width={720}
      >
        {error && (
          <Alert type="error" message={error} style={{ marginBottom: 16 }} />
        )}
        <Segmented
          block
          value={mode}
          disabled={loading || saving}
          options={[
            { label: "Вручную", value: "custom" },
            { label: "По шаблону", value: "template" },
            { label: "На месяц", value: "month", disabled: demo },
          ]}
          onChange={changeMode}
        />
        {mode !== "custom" && (
          <div className="event-template-picker">
            {mode === "template" && templates.length > 0 && (
              <Select
                aria-label="Шаблон события"
                value={selectedId}
                onChange={(id) => {
                  const template = templates.find((item) => item.id === id);
                  if (template) choose(template);
                }}
                disabled={loading || saving}
                style={{ width: "100%" }}
                options={templates.map((template) => ({
                  value: template.id,
                  label: template.name,
                }))}
              />
            )}
            {mode === "month" && templates.length > 0 && (
              <Select
                mode="multiple"
                aria-label="Шаблоны для месяца"
                placeholder="Выберите шаблоны"
                value={monthIds}
                onChange={setMonthIds}
                disabled={loading || saving}
                style={{ width: "100%" }}
                options={templates.map((template) => ({
                  value: template.id,
                  label: template.start_time
                    ? template.name
                    : `${template.name} · укажите время`,
                  disabled: !template.start_time,
                }))}
              />
            )}
            {!loading && templates.length === 0 && (
              <p>У этой команды пока нет шаблонов.</p>
            )}
            {canManageTemplates && (
              <Space wrap>
                <Button
                  icon={<PlusOutlined />}
                  disabled={loading || saving}
                  onClick={() => openEditor()}
                >
                  Новый шаблон
                </Button>
                {mode === "template" && selected && (
                  <Button
                    disabled={loading || saving}
                    onClick={() => openEditor(selected)}
                  >
                    Настроить шаблон
                  </Button>
                )}
                {mode === "month" &&
                  templates.some((template) => !template.start_time) && (
                    <Button
                      disabled={loading || saving}
                      onClick={() => changeMode("template")}
                    >
                      Настроить время в шаблоне
                    </Button>
                  )}
              </Space>
            )}
            {mode === "month" &&
              monthTemplates.map((template) => (
                <label className="monthly-template-dates" key={template.id}>
                  <span>
                    {template.name} · {template.start_time}
                  </span>
                  <DatePicker
                    multiple
                    value={dates[template.id] ?? []}
                    defaultPickerValue={monthDate}
                    minDate={monthDate}
                    maxDate={monthDate.endOf("month")}
                    format="DD.MM"
                    placeholder="Выберите даты"
                    disabled={saving}
                    disabledDate={(date) =>
                      !serviceWallTime(
                        withStartTime(date, template.start_time ?? "00:00"),
                      ).isAfter(now)
                    }
                    onChange={(value) =>
                      setDates((previous) => ({
                        ...previous,
                        [template.id]: value,
                      }))
                    }
                  />
                </label>
              ))}
          </div>
        )}
        <div hidden={mode === "month" || (mode === "template" && !selected)}>
          <Form
            name="event_create"
            form={form}
            layout="vertical"
            disabled={loading || saving}
            style={{ marginTop: 20 }}
            onValuesChange={(changed) => {
              if (
                changed.starts_at !== undefined &&
                mode === "template" &&
                selected?.rehearsal_offset_minutes != null
              ) {
                form.setFieldValue(
                  "rehearsal_at",
                  changed.starts_at?.subtract(
                    selected.rehearsal_offset_minutes,
                    "minute",
                  ) ?? null,
                );
              }
            }}
          >
            <Form.Item
              name="event_name"
              label="Название события"
              rules={[{ required: true, whitespace: true }]}
            >
              <Input maxLength={150} placeholder="Например, встреча команды" />
            </Form.Item>
            <div className="event-date-grid">
              <Form.Item
                name="event_kind"
                label="Вид события"
                rules={[{ required: true, message: "Выберите вид события" }]}
              >
                <Select options={eventKinds} />
              </Form.Item>
              <Form.Item
                name="starts_at"
                label="Дата и время события"
                rules={[
                  { required: true, message: "Выберите дату и время" },
                  {
                    validator: async (rule, value) => {
                      if (
                        value &&
                        !serviceWallTime(value).isAfter(serviceNow())
                      )
                        throw new Error(
                          "Дата и время события должны быть в будущем",
                        );
                    },
                  },
                ]}
              >
                <DateTimeInput
                  minDate={today}
                  defaultTime={
                    mode === "template"
                      ? (selected?.start_time ?? undefined)
                      : undefined
                  }
                />
              </Form.Item>
              <Form.Item name="rehearsal_at" label="Дата и время репетиции">
                <DateTimeInput />
              </Form.Item>
            </div>
            <Form.Item name="additional_info" label="Заметки для команды">
              <Input.TextArea rows={3} maxLength={10000} />
            </Form.Item>
            <h3>Кто служит</h3>
            <EventTeamFields roles={roles} members={members} />
            <Form.Item
              name="reminders_enabled"
              label="Напоминания о событии и репетиции"
              valuePropName="checked"
              style={{ marginTop: 20 }}
            >
              <Switch />
            </Form.Item>
          </Form>
        </div>
      </Modal>
      <EventTemplateEditor
        open={editor}
        template={editing}
        ministryId={ministryId}
        demo={demo}
        roles={roles}
        members={members}
        defaultSlots={defaultSlots}
        onClose={() => setEditor(false)}
        onSaved={(template) => {
          setTemplates((current) => [
            ...current.filter((item) => item.id !== template.id),
            template,
          ]);
          choose(template);
          if (mode === "month" && !monthIds.includes(template.id))
            setMonthIds([...monthIds, template.id]);
          if (mode !== "month") setMode("template");
        }}
        onDeleted={(id) => {
          const remaining = templates.filter((template) => template.id !== id);
          setTemplates(remaining);
          setMonthIds((current) => current.filter((value) => value !== id));
          if (id === selectedId) {
            setSelectedId(remaining[0]?.id);
            if (remaining[0]) choose(remaining[0]);
          }
        }}
      />
    </>
  );
}
