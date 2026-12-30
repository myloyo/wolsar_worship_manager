import { Alert, Button, Form, Input, Select, Space, Switch } from "antd";
import type { Dayjs } from "dayjs";
import { useState } from "react";
import { serviceDate, serviceNow, serviceWallTime } from "../calendarDates";
import { eventKinds } from "../eventKinds";
import type { CalendarEvent } from "../types";
import DateTimeInput from "./DateTimeInput";

export type EventEditValues = Pick<
  CalendarEvent,
  "event_name" | "starts_at" | "rehearsal_at" | "additional_info"
> & {
  event_kind: string;
  remind_event: boolean;
  remind_rehearsal: boolean;
};

type Fields = Omit<EventEditValues, "starts_at" | "rehearsal_at"> & {
  starts_at: Dayjs;
  rehearsal_at: Dayjs | null;
};

export default function EventEdit({
  event,
  saving,
  onSave,
  onCancel,
}: {
  event: CalendarEvent;
  saving: boolean;
  onSave: (values: EventEditValues) => Promise<void>;
  onCancel: () => void;
}) {
  const [form] = Form.useForm<Fields>();
  const [error, setError] = useState("");
  const rehearsal = Form.useWatch("rehearsal_at", form);
  const initialValues: Fields = {
    event_name: event.event_name,
    event_kind: event.event_kind || "other",
    starts_at: serviceDate(event.starts_at),
    rehearsal_at: event.rehearsal_at ? serviceDate(event.rehearsal_at) : null,
    additional_info: event.additional_info,
    remind_event: !!event.event_reminder_at,
    remind_rehearsal: !!event.rehearsal_reminder_at,
  };

  const submit = async (values: Fields) => {
    setError("");
    try {
      const start = serviceWallTime(values.starts_at);
      const rehearsalAt = values.rehearsal_at
        ? serviceWallTime(values.rehearsal_at)
        : null;
      const startChanged = !start.isSame(initialValues.starts_at, "second");
      const rehearsalChanged = rehearsalAt
        ? !initialValues.rehearsal_at?.isSame(rehearsalAt, "second")
        : initialValues.rehearsal_at !== null;
      if (startChanged && !start.isAfter(serviceNow())) {
        throw new Error("Дата и время события должны быть в будущем");
      }
      if (
        (startChanged || rehearsalChanged) &&
        rehearsalAt &&
        !rehearsalAt.isBefore(start)
      ) {
        throw new Error("Репетиция должна начинаться до события");
      }
      await onSave({
        event_name: values.event_name,
        event_kind: values.event_kind,
        starts_at: startChanged ? start.format() : event.starts_at,
        rehearsal_at: rehearsalChanged
          ? (rehearsalAt?.format() ?? null)
          : event.rehearsal_at,
        additional_info: values.additional_info?.trim() || null,
        remind_event: values.remind_event,
        remind_rehearsal: values.remind_rehearsal && rehearsalAt !== null,
      });
    } catch (failure) {
      setError(
        failure instanceof Error
          ? failure.message
          : "Не удалось сохранить событие",
      );
    }
  };

  return (
    <Form<Fields>
      name="event_edit"
      layout="vertical"
      form={form}
      initialValues={initialValues}
      disabled={saving}
      onFinish={(values) => void submit(values)}
      onValuesChange={(changed) => {
        if (changed.rehearsal_at === null) {
          form.setFieldValue("remind_rehearsal", false);
        }
      }}
    >
      {error && (
        <Alert type="error" message={error} style={{ marginBottom: 16 }} />
      )}
      <Form.Item
        name="event_name"
        label="Название события"
        rules={[
          { required: true, whitespace: true, message: "Введите название" },
        ]}
      >
        <Input maxLength={150} />
      </Form.Item>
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
        rules={[{ required: true, message: "Выберите дату и время" }]}
      >
        <DateTimeInput />
      </Form.Item>
      <Form.Item name="rehearsal_at" label="Дата и время репетиции">
        <DateTimeInput />
      </Form.Item>
      <Form.Item name="additional_info" label="Заметки для команды">
        <Input.TextArea rows={4} maxLength={10000} />
      </Form.Item>
      <Form.Item
        name="remind_event"
        label="Напоминания о событии"
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>
      <Form.Item
        name="remind_rehearsal"
        label="Напоминания о репетиции"
        valuePropName="checked"
      >
        <Switch disabled={saving || !rehearsal} />
      </Form.Item>
      <Space wrap>
        <Button type="primary" htmlType="submit" loading={saving}>
          Сохранить изменения
        </Button>
        <Button onClick={onCancel}>Отмена</Button>
      </Space>
    </Form>
  );
}
