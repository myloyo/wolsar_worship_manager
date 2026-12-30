import { useEffect, useState } from "react";
import { Alert, Button, Checkbox, Empty, Modal, Spin } from "antd";
import type { Dayjs } from "dayjs";
import { api, json } from "../api";
import { serviceDate } from "../calendarDates";

type Suggestion = {
  event_id: number;
  event_name: string;
  starts_at: string;
  slot_id: number;
  role_name: string;
  slot_number: number;
  revision: string;
  user_ministry_role_id: number | null;
  participant_name: string | null;
};

export default function AssignmentDraft({
  month,
  ministryId,
  onClose,
  onApplied,
}: {
  month: Dayjs;
  ministryId: number;
  onClose: () => void;
  onApplied: (count: number) => void;
}) {
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [excluded, setExcluded] = useState<Set<number>>(() => new Set());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const monthKey = month.format("YYYY-MM");
  const endpoint = `/portal/ministries/${ministryId}/assignment-draft`;

  useEffect(() => {
    let active = true;
    setError("");
    setLoading(true);
    setStale(false);
    setExcluded(new Set());
    setSuggestions([]);
    void api<Suggestion[]>(
      endpoint + "?" + new URLSearchParams({ month: monthKey }),
    )
      .then((result) => {
        if (active) setSuggestions(result);
      })
      .catch((error) => {
        if (active) setError(error.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [attempt, endpoint, monthKey]);

  const picked = suggestions.filter(
    (item) =>
      item.user_ministry_role_id !== null && !excluded.has(item.slot_id),
  );
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const { assigned } = await api<{ assigned: number }>(
        endpoint,
        json("PUT", {
          month: monthKey,
          assignments: picked.map(
            ({ slot_id, user_ministry_role_id, revision }) => ({
              slot_id,
              user_ministry_role_id,
              revision,
            }),
          ),
        }),
      );
      onApplied(assigned);
      onClose();
    } catch (error) {
      setError((error as Error).message);
      setStale((error as { status?: number }).status === 409);
    } finally {
      setSaving(false);
    }
  };
  const byEvent = new Map<number, Suggestion[]>();
  for (const item of suggestions) {
    const group = byEvent.get(item.event_id) ?? [];
    group.push(item);
    byEvent.set(item.event_id, group);
  }
  return (
    <Modal
      open
      title={`Черновик назначений · ${month.format("MMMM YYYY")}`}
      onCancel={() => {
        if (!saving) onClose();
      }}
      onOk={() => void save()}
      confirmLoading={saving}
      okButtonProps={{ disabled: loading || stale || !picked.length }}
      okText="Применить назначения"
      cancelText="Отмена"
      width={640}
      style={{ top: 24 }}
      styles={{
        body: { maxHeight: "calc(100dvh - 200px)", overflowY: "auto" },
      }}
    >
      {error && (
        <Alert
          showIcon
          type="error"
          message={error}
          action={
            <Button
              size="small"
              onClick={() => setAttempt((value) => value + 1)}
            >
              Обновить
            </Button>
          }
        />
      )}
      {loading ? (
        <div className="assignment-draft-loading">
          <Spin aria-label="Подбираем участников" />
        </div>
      ) : byEvent.size ? (
        <>
          <p>
            Проверьте состав и снимите отметки с назначений, которые хотите
            оставить свободными.
          </p>
          <p className="subtle">
            Выбрано назначений: {picked.length}. Останется свободных мест:{" "}
            {suggestions.length - picked.length}.
          </p>
          {Array.from(byEvent.values()).map((items) => {
            const event = items[0];
            return (
              <section className="assignment-draft-event" key={event.event_id}>
                <h3>
                  {serviceDate(event.starts_at).format("D MMMM, HH:mm")} ·{" "}
                  {event.event_name}
                </h3>
                {items.map((item) => {
                  const role =
                    item.slot_number > 1
                      ? `${item.role_name} ${item.slot_number}`
                      : item.role_name;
                  return item.participant_name ? (
                    <Checkbox
                      key={item.slot_id}
                      disabled={saving}
                      checked={!excluded.has(item.slot_id)}
                      onChange={(change) =>
                        setExcluded((previous) => {
                          const next = new Set(previous);
                          if (change.target.checked) next.delete(item.slot_id);
                          else next.add(item.slot_id);
                          return next;
                        })
                      }
                    >
                      {role} · {item.participant_name}
                    </Checkbox>
                  ) : (
                    <p className="subtle" key={item.slot_id}>
                      {role} · свободно
                    </p>
                  );
                })}
              </section>
            );
          })}
        </>
      ) : (
        !error && (
          <Empty description="В этом месяце нет будущих событий со свободными местами" />
        )
      )}
    </Modal>
  );
}
