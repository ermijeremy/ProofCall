(() => {
  "use strict";
  const login = document.getElementById("company-login");
  const password = document.getElementById("company-password");
  const notice = document.getElementById("auth-notice");
  let session = null;
  let authVersion = 0;
  const account = document.getElementById("existing-session");
  if (new URLSearchParams(location.search).has("switch")) {
    notice.textContent =
      "Sign in with the account for the company workspace you selected.";
  }
  async function api(path, body) {
    const response = await fetch("/api/company-auth/" + path, {
      method: body ? "POST" : "GET",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session?.csrf_token || "",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json();
    if (!response.ok)
      throw Error(
        typeof data.detail === "string"
          ? data.detail
          : "Check the form and try again.",
      );
    return data;
  }
  function proceed(data) {
    session = data;
    if (
      data.must_change_password ||
      new URLSearchParams(location.search).has("change")
    ) {
      login.hidden = true;
      password.hidden = false;
      document.getElementById("password-account").textContent =
        "Account: " + data.username;
      document.getElementById("current-password-label").textContent =
        data.must_change_password ? "Temporary password" : "Current password";
      document.getElementById("current-password-help").textContent =
        data.must_change_password
          ? "Enter the temporary password you just used to sign in. Enter your chosen password only in the two fields below."
          : "Enter the password you currently use to sign in.";
      document.getElementById("password-reason").textContent =
        data.must_change_password
          ? "Replace your temporary password with a new password of at least 12 characters."
          : "Change your password. Other signed-in sessions will be ended.";
    } else location.replace(data.url);
  }
  login.onsubmit = async (event) => {
    event.preventDefault();
    authVersion++;
    const button = login.querySelector("button");
    button.disabled = true;
    try {
      const current = login.elements.password.value;
      const data = await api("login", {
        username: login.elements.username.value,
        password: current,
      });
      login.elements.password.value = "";
      if (data.must_change_password)
        password.elements.current_password.value = current;
      account.hidden = true;
      notice.textContent = "";
      proceed(data);
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  password.onsubmit = async (event) => {
    event.preventDefault();
    if (
      password.elements.new_password.value !==
      password.elements.confirm_password.value
    ) {
      notice.textContent = "New passwords do not match.";
      return;
    }
    const button = password.querySelector("button");
    button.disabled = true;
    try {
      const data = await api("password", {
        current_password: password.elements.current_password.value,
        new_password: password.elements.new_password.value,
      });
      password.reset();
      location.replace(data.url);
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  document.getElementById("continue-workspace").onclick = () => {
    if (session) {
      account.hidden = true;
      proceed(session);
    }
  };
  document.getElementById("sign-out-account").onclick = async (event) => {
    authVersion++;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api("logout", {});
      session = null;
      account.hidden = true;
      password.hidden = true;
      login.hidden = false;
      login.reset();
      password.reset();
      notice.textContent =
        "Signed out. Enter the company credentials you want to use.";
      login.elements.username.focus();
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  api("session")
    .then((data) => {
      // A session probe must never override a sign-in already submitted by the user.
      if (authVersion) return;
      session = data;
      if (new URLSearchParams(location.search).has("change")) {
        proceed(data);
        return;
      }
      document.getElementById("existing-account-name").textContent =
        data.company_name + " (" + data.username + ")";
      account.hidden = false;
      // Stay on /login. Only an explicit Continue or successful sign-in navigates.
    })
    .catch(() => {});
})();
