/** Sign-in screen. Also the only place the backend URL is edited. */

import { useState } from "react";
import { ApiError, api, getBaseUrl, setBaseUrl, setToken, type User } from "../api";import { Icon } from "../components/Icons";
import { AICore } from "../components/AICore";
import { Button, Field } from "../components/ui";

export function LoginScreen({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const [baseUrl, setBase] = useState(getBaseUrl());
  const [username, setUsername] = useState("owner");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reachable, setReachable] = useState<boolean | null>(null);
  const [probing, setProbing] = useState(false);

  const testConnection = async () => {
    setBaseUrl(baseUrl);
    setProbing(true);
    try {
      await api.agentHealth();
      setReachable(true);
    } catch {
      setReachable(false);
    } finally {
      setProbing(false);
    }
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setBaseUrl(baseUrl);
    try {
      const result = await api.login(username, password);
      setToken(result.token);
      onSignedIn(result.user);
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth">
      <aside className="auth-aside">
        <div className="auth-brand">
          <span className="brand-mark" aria-hidden="true">
            D
          </span>
          Developer OS
        </div>

        <div className="auth-pitch">
          <h1>Your laptop, under your thumb.</h1>
          <p>
            Developer OS runs on the laptop and exposes one authenticated surface: submit a prompt,
            watch it execute, approve anything that writes files. Nothing leaves the machine.
          </p>
          <div className="auth-core">
            <AICore compact />
          </div>
          <div className="auth-points">
            {[
              "Approval required before any file-changing operation",
              "Live execution stream that survives a dropped connection",
              "Verified, hash-checked database snapshots",
            ].map((point) => (
              <div className="auth-point" key={point}>
                <span className="tick" aria-hidden="true">
                  <Icon.check size={11} />
                </span>
                {point}
              </div>
            ))}
          </div>
        </div>

        <div className="auth-foot">
          Local-first · ₹0 running cost · no cloud model calls made by this dashboard
        </div>
      </aside>

      <main className="auth-main">
        <form className="auth-card stack" onSubmit={submit} style={{ gap: "var(--sp-4)" }}>
          <div>
            <h2>Sign in</h2>
            <p className="lede">Use the owner account for the machine running OpenCode.</p>
          </div>

          <Field
            label="Backend URL"
            htmlFor="base-url"
            hint={
              reachable === null
                ? "The laptop's loopback address, or its address on your private network."
                : reachable
                  ? "Reachable. Liveness probe answered."
                  : "Not reachable. Is the backend running?"
            }
          >
            <div className="row">
              <input
                id="base-url"
                value={baseUrl}
                onChange={(event) => {
                  setBase(event.target.value);
                  setReachable(null);
                }}
                spellCheck={false}
                autoComplete="url"
              />
              <Button onClick={testConnection} loading={probing} size="sm">
                Test
              </Button>
            </div>
          </Field>

          <Field label="Username" htmlFor="username">
            <input
              id="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
            />
          </Field>

          <Field label="Password" htmlFor="password">
            <input
              id="password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
              aria-invalid={error ? true : undefined}
            />
          </Field>

          {error ? (
            <div className="field-error" role="alert">
              {error}
            </div>
          ) : null}

          {reachable === true ? (
            <div className="banner" data-tone="ok">
              <Icon.check size={14} />
              <div className="banner-text">Backend reachable.</div>
            </div>
          ) : null}
          {reachable === false ? (
            <div className="banner" data-tone="danger">
              <Icon.alert size={14} />
              <div className="banner-text">
                Cannot reach that URL. Check the backend is running and the address is right.
              </div>
            </div>
          ) : null}

          <Button type="submit" variant="primary" size="lg" loading={busy} disabled={!password} block>
            {busy ? "Signing in" : "Sign in"}
          </Button>

          <p className="field-hint">
            The first password is written once to{" "}
            <code className="code-inline">%LOCALAPPDATA%\DeveloperOS\secrets\bootstrap.txt</code>.
            Delete that file after your first sign-in.
          </p>
        </form>
      </main>
    </div>
  );
}
