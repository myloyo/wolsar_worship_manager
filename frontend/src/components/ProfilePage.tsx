import { useState } from "react";
import {
  Avatar,
  Button,
  DatePicker,
  Form,
  Input,
  Modal,
  Space,
  Upload,
  message,
} from "antd";
import {
  ArrowLeftOutlined,
  BellOutlined,
  EditOutlined,
  LockOutlined,
  UploadOutlined,
  UserOutlined,
} from "@ant-design/icons";
import dayjs, { type Dayjs } from "dayjs";
import { api } from "../api";
import { serviceNow } from "../calendarDates";
import type { Profile } from "../types";
import LoginSettings from "./LoginSettings";
import NotificationSettings from "./NotificationSettings";

export type ProfileValues = {
  name: string;
  surname: string;
  birthday_date: string | null;
};

type PersonalFields = {
  name: string;
  surname: string;
  birthday_date: Dayjs | null;
};

type Editor = "avatar" | "cover" | "personal" | "password" | "notifications";

type Props = {
  demo: boolean;
  profile: Profile;
  onSave: (values: ProfileValues) => Promise<void>;
  onImagesChanged: (profile: Profile) => void;
  onBack: () => void;
};

export default function ProfilePage({
  profile,
  demo,
  onSave,
  onImagesChanged,
  onBack,
}: Props) {
  const [form] = Form.useForm<PersonalFields>();
  const [editor, setEditor] = useState<Editor>();
  const [saving, setSaving] = useState(false);
  const [imageBusy, setImageBusy] = useState(false);
  const [notice, noticeHolder] = message.useMessage();
  const birthday = profile.birthday_date ? dayjs(profile.birthday_date) : null;
  const imageKind = editor === "avatar" || editor === "cover" ? editor : null;
  const isCover = imageKind === "cover";

  const changeImage = async (file?: File) => {
    if (!imageKind) return;
    setImageBusy(true);
    try {
      const body = file ? new FormData() : undefined;
      if (body && file) body.append("file", file);
      const next = await api<Profile>(`/portal/me/images/${imageKind}`, {
        method: body ? "PUT" : "DELETE",
        body,
      });
      onImagesChanged(next);
      setEditor(undefined);
    } catch (error) {
      notice.error((error as Error).message);
    } finally {
      setImageBusy(false);
    }
  };

  const savePersonalData = async (values: PersonalFields) => {
    setSaving(true);
    try {
      await onSave({
        name: values.name.trim(),
        surname: values.surname.trim(),
        birthday_date: values.birthday_date?.format("YYYY-MM-DD") ?? null,
      });
      setEditor(undefined);
    } catch {
      /* The page reports the request error. */
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="profile-page">
      {noticeHolder}
      <button type="button" className="back-link" onClick={onBack}>
        <ArrowLeftOutlined /> К расписанию
      </button>
      <div className="page-heading">
        <h1>Моя карточка</h1>
      </div>
      <div className="profile-layout">
        <section className="profile-identity panel">
          <div className="profile-cover">
            {profile.cover_url && (
              <img
                src={profile.cover_url}
                alt=""
                className="profile-cover-image"
              />
            )}
            {!demo && (
              <Button
                className="profile-image-edit cover-edit"
                shape="circle"
                icon={<EditOutlined />}
                aria-label="Изменить обложку"
                title="Изменить обложку"
                onClick={() => setEditor("cover")}
              />
            )}
          </div>
          <div className="profile-avatar-frame">
            <Avatar
              size={88}
              className="profile-avatar"
              src={profile.avatar_url ?? undefined}
            >
              {profile.name[0]}
              {profile.surname[0]}
            </Avatar>
            {!demo && (
              <Button
                className="profile-image-edit avatar-edit"
                shape="circle"
                icon={<EditOutlined />}
                aria-label="Изменить фото профиля"
                title="Изменить фото профиля"
                onClick={() => setEditor("avatar")}
              />
            )}
          </div>
          <div className="profile-identity-details">
            <h2>
              {profile.name} {profile.surname}
            </h2>
            {birthday && (
              <p className="profile-birthday">
                Дата рождения{" "}
                <time dateTime={profile.birthday_date ?? undefined}>
                  {birthday.format("D MMMM YYYY")}
                </time>
              </p>
            )}
          </div>
        </section>
        <div className="profile-main">
          <section className="panel profile-ministries">
            <div className="section-heading">
              <h2>Мои служения</h2>
            </div>
            {profile.ministries.length ? (
              profile.ministries.map((ministry) => (
                <div className="profile-ministry" key={ministry.id}>
                  <span className="ministry-monogram" aria-hidden="true">
                    {ministry.name[0]}
                  </span>
                  <div>
                    <strong>{ministry.name}</strong>
                    <small>{ministry.church_name}</small>
                  </div>
                </div>
              ))
            ) : (
              <p className="subtle">Вы пока не состоите в служении.</p>
            )}
          </section>
          <section className="panel profile-form-panel profile-settings">
            <div className="section-heading">
              <h2>Настройки</h2>
            </div>
            <div className="profile-settings-actions">
              <Button
                icon={<UserOutlined />}
                onClick={() => setEditor("personal")}
              >
                Личные данные
              </Button>
              <Button
                icon={<BellOutlined />}
                onClick={() => setEditor("notifications")}
              >
                Настройки уведомлений
              </Button>
              <Button
                icon={<LockOutlined />}
                onClick={() => setEditor("password")}
              >
                Сменить пароль
              </Button>
            </div>
          </section>
        </div>
      </div>

      <Modal
        open={editor === "personal"}
        title="Личные данные"
        destroyOnHidden
        onCancel={() => {
          if (!saving) setEditor(undefined);
        }}
        onOk={() => form.submit()}
        okText="Сохранить"
        cancelText="Отмена"
        confirmLoading={saving}
      >
        <Form
          form={form}
          name="profile_details"
          layout="vertical"
          requiredMark={false}
          preserve={false}
          initialValues={{
            name: profile.name,
            surname: profile.surname,
            birthday_date: birthday,
          }}
          onFinish={savePersonalData}
        >
          <Form.Item
            name="name"
            label="Имя"
            rules={[
              { required: true, whitespace: true, message: "Укажите имя" },
            ]}
          >
            <Input maxLength={100} />
          </Form.Item>
          <Form.Item
            name="surname"
            label="Фамилия"
            rules={[
              { required: true, whitespace: true, message: "Укажите фамилию" },
            ]}
          >
            <Input maxLength={100} />
          </Form.Item>
          <Form.Item
            name="birthday_date"
            label="Дата рождения"
            extra="В этот день участники ваших служений с включёнными уведомлениями получат напоминание."
          >
            <DatePicker
              format="DD.MM.YYYY"
              placeholder="Выберите дату"
              disabledDate={(date) =>
                date.format("YYYY-MM-DD") > serviceNow().format("YYYY-MM-DD")
              }
              style={{ width: "100%" }}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        open={editor === "password"}
        title="Вход в аккаунт"
        destroyOnHidden
        footer={null}
        onCancel={() => setEditor(undefined)}
      >
        <LoginSettings demo={demo} />
      </Modal>

      <Modal
        open={editor === "notifications"}
        title="Настройки уведомлений"
        destroyOnHidden
        footer={null}
        onCancel={() => setEditor(undefined)}
      >
        <NotificationSettings demo={demo} inDialog />
      </Modal>

      {imageKind && (
        <Modal
          open
          title={isCover ? "Обложка" : "Фото профиля"}
          footer={null}
          onCancel={() => {
            if (!imageBusy) setEditor(undefined);
          }}
        >
          <Space wrap>
            <Upload
              accept="image/jpeg,image/png,image/webp"
              showUploadList={false}
              disabled={imageBusy}
              beforeUpload={(file) => {
                void changeImage(file);
                return Upload.LIST_IGNORE;
              }}
            >
              <Button
                type="primary"
                icon={<UploadOutlined />}
                loading={imageBusy}
              >
                {isCover ? "Загрузить обложку" : "Загрузить фото"}
              </Button>
            </Upload>
            {(isCover ? profile.cover_url : profile.avatar_url) && (
              <Button
                danger
                disabled={imageBusy}
                onClick={() => void changeImage()}
              >
                {isCover ? "Удалить обложку" : "Удалить фото"}
              </Button>
            )}
          </Space>
        </Modal>
      )}
    </section>
  );
}
