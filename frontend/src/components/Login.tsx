import RegisterForm, { type RegistrationValues } from "./RegisterForm";
import ThemeSwitcher from "./ThemeSwitcher";
import ChurchLogo from "./ChurchLogo";
import { useState } from "react";
import { Alert, Button, Card, Form, Input, Segmented } from "antd";

type Props = {
  busy: boolean;
  failure: string;
  reset: { needsLogin: boolean } | null;
  onResetPassword: (password: string, login?: string) => Promise<void>;
  onCancelReset: () => void;
  onPasswordLogin: (login: string, password: string) => Promise<void>;
  onDemo: () => void;
  onRegister: (values: RegistrationValues) => Promise<void>;
};
export default function Login({
  busy,
  failure,
  reset,
  onResetPassword,
  onCancelReset,
  onPasswordLogin,
  onRegister,
  onDemo,
}: Props) {
  const [showRecoveryHelp, setShowRecoveryHelp] = useState(false);
  const [mode, setMode] = useState("password");
  return (
    <main className="login-page">
      <div className="login-theme">
        <ThemeSwitcher />
      </div>
      <div className="login-art">
        <ChurchLogo />
        <span className="eyebrow">ПРОСТРАНСТВО СЛУЖЕНИЯ</span>
        <h1>
          Ваше служение.
          <br />
          Ваша команда.
        </h1>
        <p>Расписание, люди и задачи — в одном рабочем пространстве.</p>
        <div className="login-workspace-preview">
          <span>ПРОСЛАВЛЕНИЕ</span>
          <strong>Воскресное служение</strong>
          <div>
            <b>11:00</b>
            <span>Команда собрана</span>
          </div>
          <div className="preview-people">
            <i>АС</i>
            <i>МО</i>
            <i>СВ</i>
            <i>+2</i>
          </div>
        </div>
        <small>СЛОВО ЖИЗНИ · ПРОСТРАНСТВО СЛУЖЕНИЯ</small>
      </div>
      <Card className="login-card">
        <span className="eyebrow">ДОБРО ПОЖАЛОВАТЬ</span>
        <h2>
          {reset
            ? "Новый пароль"
            : mode === "register"
              ? "Личный аккаунт"
              : "Вход в рабочее пространство"}
        </h2>
        {!reset && (
          <Segmented
            block
            value={mode}
            onChange={setMode}
            options={[
              { label: "Вход", value: "password" },
              { label: "Регистрация", value: "register" },
            ]}
          />
        )}
        {failure && (
          <Alert
            type="error"
            message={failure}
            showIcon
            style={{ marginTop: 16 }}
          />
        )}
        {reset ? (
          <Form
            name="password_reset"
            layout="vertical"
            style={{ marginTop: 20 }}
            onFinish={(values) =>
              void onResetPassword(values.password, values.login)
            }
          >
            {reset.needsLogin && (
              <Form.Item
                name="login"
                label="Придумайте логин"
                rules={[
                  {
                    required: true,
                    pattern: /^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}$/,
                    message:
                      "Используйте 3–64 латинские буквы, цифры или . _ -",
                  },
                ]}
              >
                <Input autoComplete="username" maxLength={64} />
              </Form.Item>
            )}
            <Form.Item
              name="password"
              label="Новый пароль"
              rules={[
                {
                  required: true,
                  min: 10,
                  max: 128,
                  message: "От 10 до 128 символов",
                },
              ]}
            >
              <Input.Password autoComplete="new-password" maxLength={128} />
            </Form.Item>
            <Form.Item
              name="repeat_password"
              label="Повторите пароль"
              dependencies={["password"]}
              rules={[
                { required: true, message: "Повторите пароль" },
                ({ getFieldValue }) => ({
                  validator: async (rule, value) => {
                    if (value !== getFieldValue("password"))
                      throw new Error("Пароли не совпадают");
                  },
                }),
              ]}
            >
              <Input.Password autoComplete="new-password" maxLength={128} />
            </Form.Item>
            <Button block type="primary" htmlType="submit" loading={busy}>
              Сохранить пароль и войти
            </Button>
            <Button block type="link" disabled={busy} onClick={onCancelReset}>
              Вернуться ко входу
            </Button>
          </Form>
        ) : mode === "register" ? (
          <RegisterForm busy={busy} onRegister={onRegister} />
        ) : (
          <>
            <Form
              name="password_login"
              layout="vertical"
              style={{ marginTop: 20 }}
              onFinish={(values) =>
                void onPasswordLogin(values.login, values.password)
              }
            >
              <Form.Item
                name="login"
                label="Логин"
                rules={[
                  {
                    required: true,
                    whitespace: true,
                    message: "Введите логин",
                  },
                ]}
              >
                <Input autoComplete="username" maxLength={64} />
              </Form.Item>
              <Form.Item
                name="password"
                label="Пароль"
                rules={[{ required: true, message: "Введите пароль" }]}
              >
                <Input.Password
                  autoComplete="current-password"
                  maxLength={128}
                />
              </Form.Item>
              <Button block type="primary" htmlType="submit" loading={busy}>
                Войти
              </Button>
            </Form>
            <Button
              type="link"
              block
              onClick={() => setShowRecoveryHelp((value) => !value)}
            >
              Забыли пароль?
            </Button>
            {showRecoveryHelp && (
              <Alert
                showIcon
                type="info"
                message="Попросите администратора вашей команды выдать ссылку для восстановления входа. По ней вы сможете задать новый пароль."
              />
            )}
          </>
        )}
        {!reset && (
          <Button type="link" block onClick={onDemo}>
            Посмотреть пример интерфейса ↗
          </Button>
        )}
      </Card>
    </main>
  );
}
