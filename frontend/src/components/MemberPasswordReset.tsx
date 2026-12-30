import { useState } from "react";
import { Alert, Button, Input, Modal, Space } from "antd";
import { api } from "../api";
import type { Member } from "../types";

export default function MemberPasswordReset({
  member,
  ministryId,
}: {
  member: Member;
  ministryId: number;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [link, setLink] = useState("");
  const [copied, setCopied] = useState(false);
  const createLink = async () => {
    setBusy(true);
    setError("");
    try {
      const { url } = await api<{ url: string }>(
        `/portal/ministries/${ministryId}/members/${member.id}/password-reset`,
        { method: "POST" },
      );
      setLink(url);
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const close = () => {
    setOpen(false);
    setLink("");
    setError("");
    setCopied(false);
  };
  return (
    <>
      <Button size="small" type="link" onClick={() => setOpen(true)}>
        Восстановить вход
      </Button>
      <Modal
        title={`Восстановление входа · ${member.name} ${member.surname}`}
        open={open}
        onCancel={close}
        closable={!busy}
        maskClosable={!busy}
        keyboard={!busy}
        footer={
          link ? (
            <Button onClick={close}>Готово</Button>
          ) : (
            <Button
              type="primary"
              loading={busy}
              onClick={() => void createLink()}
            >
              Создать ссылку
            </Button>
          )
        }
      >
        {error && <Alert showIcon type="error" message={error} />}
        <p>
          Передайте ссылку участнику лично. По ней он задаст новый пароль в
          течение часа.
        </p>
        {link && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Input
              aria-label="Ссылка для восстановления входа"
              readOnly
              value={link}
              onFocus={(event) => event.target.select()}
            />
            {navigator.clipboard && (
              <Button
                onClick={() => {
                  void navigator.clipboard.writeText(link).then(
                    () => setCopied(true),
                    () => setError("Выделите ссылку и скопируйте вручную"),
                  );
                }}
              >
                {copied ? "Ссылка скопирована" : "Скопировать ссылку"}
              </Button>
            )}
          </Space>
        )}
      </Modal>
    </>
  );
}
