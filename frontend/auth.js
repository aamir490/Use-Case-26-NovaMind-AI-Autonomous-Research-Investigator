(function (global) {
  "use strict";

  const CONFIG = Object.freeze({
    apiBase: "https://vnpcqhkaz6.execute-api.us-east-1.amazonaws.com",
    cognitoBase: "https://ai-agent-novamind-dev.auth.us-east-1.amazoncognito.com",
    clientId: "1bgcr0ac91gumgpngtprhuk1em",
    scopes: "openid profile",
  });
  const TRANSACTION_KEY = "novamind-oauth-pkce-transaction";
  const TRANSACTION_MAX_AGE_MS = 600000;

  function createClient() {
    let session = null;

    async function initialise() {
      const callback = new URLSearchParams(global.location.search);
      if (!callback.has("code") && !callback.has("error")) {
        return { kind: "unauthenticated" };
      }

      const error = callback.get("error");
      const code = callback.get("code");
      const receivedState = callback.get("state");
      cleanCallbackUrl();
      if (error || !code || !receivedState) {
        clearTransaction();
        return { kind: "rejected" };
      }

      const transaction = readTransaction();
      clearTransaction();
      if (
        !transaction ||
        transaction.state !== receivedState ||
        transaction.redirectUri !== redirectUri()
      ) {
        return { kind: "rejected" };
      }

      try {
        const response = await global.fetch(CONFIG.cognitoBase + "/oauth2/token", {
          method: "POST",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
          },
          body: new URLSearchParams({
            grant_type: "authorization_code",
            client_id: CONFIG.clientId,
            code: code,
            redirect_uri: transaction.redirectUri,
            code_verifier: transaction.verifier,
          }),
        });
        const payload = await response.json();
        if (!response.ok || !payload || typeof payload.access_token !== "string") {
          throw new Error("Token exchange failed.");
        }
        const claims = parseJwtPayload(payload.access_token);
        const expiresAt = tokenExpiry(claims, payload.expires_in);
        if (!claims || expiresAt <= Date.now()) {
          throw new Error("Token response is invalid or expired.");
        }
        const role = roleFromGroups(claims["cognito:groups"]);
        if (role !== transaction.roleIntent) {
          return { kind: "role_mismatch", expectedRole: transaction.roleIntent, actualRole: role };
        }
        session = Object.freeze({
          accessToken: payload.access_token,
          claims: claims,
          expiresAt: expiresAt,
          role: role,
        });
        return { kind: "authenticated", session: session };
      } catch (_error) {
        session = null;
        return { kind: "rejected" };
      }
    }

    async function startSignIn(roleIntent) {
      if (roleIntent !== "User" && roleIntent !== "Admin") {
        throw new Error("Invalid sign-in intent.");
      }
      if (!global.crypto || !global.crypto.subtle || !global.crypto.getRandomValues) {
        throw new Error("Secure browser cryptography is unavailable.");
      }
      const verifier = randomUrlSafeValue(32);
      const state = randomUrlSafeValue(32);
      const challenge = await createCodeChallenge(verifier);
      const callbackUri = redirectUri();
      global.sessionStorage.setItem(
        TRANSACTION_KEY,
        JSON.stringify({
          verifier: verifier,
          state: state,
          roleIntent: roleIntent,
          redirectUri: callbackUri,
          createdAt: Date.now(),
        }),
      );
      const parameters = new URLSearchParams({
        client_id: CONFIG.clientId,
        response_type: "code",
        redirect_uri: callbackUri,
        scope: CONFIG.scopes,
        state: state,
        code_challenge: challenge,
        code_challenge_method: "S256",
      });
      global.location.assign(CONFIG.cognitoBase + "/oauth2/authorize?" + parameters.toString());
    }

    function signOut() {
      clearSession();
      global.location.assign(logoutUrl());
    }

    function switchAccount() {
      clearSession();
      global.location.assign(logoutUrl());
    }

    function clearSession() {
      session = null;
      clearTransaction();
    }

    function getSession() {
      if (!session || session.expiresAt <= Date.now()) {
        session = null;
        return null;
      }
      return session;
    }

    return Object.freeze({
      initialise: initialise,
      startSignIn: startSignIn,
      signOut: signOut,
      switchAccount: switchAccount,
      clearSession: clearSession,
      getSession: getSession,
    });
  }

  function redirectUri() {
    return global.location.pathname === "/admin.html"
      ? global.location.origin + "/admin.html"
      : global.location.origin;
  }

  function logoutUrl() {
    const parameters = new URLSearchParams({
      client_id: CONFIG.clientId,
      logout_uri: redirectUri(),
    });
    return CONFIG.cognitoBase + "/logout?" + parameters.toString();
  }

  function randomUrlSafeValue(byteLength) {
    const bytes = new Uint8Array(byteLength);
    global.crypto.getRandomValues(bytes);
    return base64Url(bytes);
  }

  async function createCodeChallenge(verifier) {
    const digest = await global.crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    return base64Url(new Uint8Array(digest));
  }

  function base64Url(bytes) {
    let binary = "";
    bytes.forEach(function (value) {
      binary += String.fromCharCode(value);
    });
    return global.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function readTransaction() {
    try {
      const raw = global.sessionStorage.getItem(TRANSACTION_KEY);
      const transaction = raw ? JSON.parse(raw) : null;
      if (
        !transaction ||
        typeof transaction.state !== "string" ||
        typeof transaction.verifier !== "string" ||
        typeof transaction.redirectUri !== "string" ||
        (transaction.roleIntent !== "User" && transaction.roleIntent !== "Admin") ||
        typeof transaction.createdAt !== "number" ||
        Date.now() - transaction.createdAt > TRANSACTION_MAX_AGE_MS
      ) {
        return null;
      }
      return transaction;
    } catch (_error) {
      return null;
    }
  }

  function clearTransaction() {
    try {
      global.sessionStorage.removeItem(TRANSACTION_KEY);
    } catch (_error) {
      // Temporary PKCE state is best-effort cleanup only.
    }
  }

  function cleanCallbackUrl() {
    global.history.replaceState({}, global.document.title, global.location.pathname + global.location.hash);
  }

  function parseJwtPayload(token) {
    try {
      const parts = token.split(".");
      if (parts.length !== 3) {
        return null;
      }
      const encoded = parts[1].replace(/-/g, "+").replace(/_/g, "/");
      const padding = "=".repeat((4 - (encoded.length % 4)) % 4);
      const binary = global.atob(encoded + padding);
      const bytes = Uint8Array.from(binary, function (character) {
        return character.charCodeAt(0);
      });
      return JSON.parse(new TextDecoder().decode(bytes));
    } catch (_error) {
      return null;
    }
  }

  function tokenExpiry(claims, expiresIn) {
    if (claims && typeof claims.exp === "number" && Number.isFinite(claims.exp)) {
      return claims.exp * 1000;
    }
    if (typeof expiresIn === "number" && Number.isFinite(expiresIn) && expiresIn > 0) {
      return Date.now() + expiresIn * 1000;
    }
    return 0;
  }

  function roleFromGroups(groups) {
    if (Array.isArray(groups) && groups.includes("Admin")) {
      return "Admin";
    }
    if (Array.isArray(groups) && groups.includes("User")) {
      return "User";
    }
    return "Authenticated";
  }

  global.NovaMindAuth = Object.freeze({
    config: CONFIG,
    createClient: createClient,
  });
})(window);
