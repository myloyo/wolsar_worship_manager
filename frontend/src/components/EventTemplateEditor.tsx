import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Switch,
  TimePicker,
} from "antd";
import dayjs from "dayjs";
import { api, json } from "../api";
import {
  numberSlots,
  withStartTime,
  type EventTemplate,
  type TeamSlot,
} from "../eventTemplates";
import { eventKinds, inferEventKind } from "../eventKinds";
import type { Member } from "../types";
import EventTeamFields, { type RoleOption } from "./EventTeamFields";
export default function EventTemplateEditor({
  open,
  template,
  ministryId,
  demo,
  roles,
  members,
  defaultSlots,
  onClose,
  onSaved,
  onDeleted,
}: {
  open: boolean;
  template?: EventTemplate;
  ministryId: number;
  demo: boolean;
  roles: RoleOption[];
  members: Member[];
  defaultSlots: TeamSlot[];
  onClose: () => void;
  onSaved: (template: EventTemplate) => void;
  onDeleted: (templateId: string) => void;
}) {
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (open) {
      form.resetFields();
      form.setFieldsValue({
        ...template,
        start_time: template?.start_time
          ? withStartTime(dayjs(), template.start_time)
          : null,
        event_kind:
          template?.event_kind ??
          (template ? inferEventKind(template.name) : "other"),
        role_slots:
          template?.role_slots ?? defaultSlots.map((slot) => ({ ...slot })),
        reminders_enabled: template?.reminders_enabled ?? true,
      });
      setError("");
    }
  }, [open, template, defaultSlots, form]);
  const save = async () => {
    try {
      const values = await form.validateFields();
      setBusy(true);
      setError("");
      const payload = {
        ...values,
        name: values.name.trim(),
        start_time: values.start_time.format("HH:mm"),
        additional_info: values.additional_info || null,
        rehearsal_offset_minutes: values.rehearsal_offset_minutes ?? null,
        role_slots: numberSlots(values.role_slots || []),
      };
      const saved = demo
        ? ({
            ...payload,
            id: template?.id ?? `demo-${Date.now()}`,
          } as EventTemplate)
        : await api<EventTemplate>(
            `/portal/ministries/${ministryId}/templates${template ? `/${template.id}` : ""}`,
            json(template ? "PUT" : "POST", payload),
          );
      onSaved(saved);
      onClose();
    } catch (error) {
      if (error instanceof Error) setError(error.message);
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!template) return;
    setBusy(true);
    setError("");
    try {
      if (!demo)
        await api(`/portal/ministries/${ministryId}/templates/${template.id}`, {
          method: "DELETE",
        });
      onDeleted(template.id);
      onClose();
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={template ? "Настроить шаблон" : "Новый шаблон события"}
      open={open}
      style={{ top: 24 }}
      styles={{
        body: {
          maxHeight: "calc(100dvh - 210px)",
          overflowY: "auto",
          paddingRight: 6,
        },
      }}
      onCancel={() => {
        if (!busy) onClose();
      }}
      footer={[
        template && (
          <Popconfirm
            key="delete"
            title="Удалить шаблон?"
            description="Созданные события сохранятся."
            onConfirm={remove}
            okText="Удалить"
            cancelText="Отмена"
          >
            <Button danger type="text" disabled={busy}>
              Удалить
            </Button>
          </Popconfirm>
        ),
        <Button key="cancel" disabled={busy} onClick={onClose}>
          Отмена
        </Button>,
        <Button
          key="save"
          type="primary"
          loading={busy}
          onClick={() => void save()}
        >
          Сохранить шаблон
        </Button>,
      ]}
      width={680}
    >
      {error && <Alert type="error" message={error} />}
      <Form name="event_template" form={form} layout="vertical">
        <Form.Item
          name="name"
          label="Название события"
          rules={[{ required: true, whitespace: true }]}
        >
          <Input maxLength={150} />
        </Form.Item>
        <div className="event-date-grid template-time-grid">
          <Form.Item
            name="event_kind"
            label="Вид события"
            rules={[{ required: true, message: "Выберите вид события" }]}
          >
            <Select options={eventKinds} />
          </Form.Item>
          <Form.Item
            name="start_time"
            label="Время начала"
            rules={[{ required: true, message: "Укажите время начала" }]}
          >
            <TimePicker
              format="HH:mm"
              needConfirm={false}
              style={{ width: "100%" }}
            />
          </Form.Item>
        </div>
        <Form.Item
          name="rehearsal_offset_minutes"
          label="Репетиция за … минут до события"
          extra="Оставьте пустым, если репетиции нет."
        >
          <InputNumber
            min={0}
            max={10080}
            precision={0}
            style={{ width: "100%" }}
          />
        </Form.Item>
        <Form.Item
          name="additional_info"
          label="Заметки и информация для команды"
        >
          <Input.TextArea rows={3} maxLength={10000} />
        </Form.Item>
        <h3>Кто служит</h3>
        <EventTeamFields roles={roles} members={members} />
        <Form.Item
          name="reminders_enabled"
          label="Напоминания"
          valuePropName="checked"
        >
          <Switch />
        </Form.Item>
      </Form>
    </Modal>
  );
}
