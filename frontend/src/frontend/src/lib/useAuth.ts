import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import type { AccountType, AuthUser } from "./auth";
import {
  clearStoredAuth,
  clearStoredAccountType,
  getStoredAccountType,
  getStoredToken,
  getStoredUser,
  SESSION_REJECTED_EVENT,
  setStoredAccountType,
  setStoredAuth,
} from "./auth";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "";

function useAuthState() {
  const [user, setUserState] = useState<AuthUser | null>(() => getStoredUser());
  const [token, setTokenState] = useState<string | null>(() => getStoredToken());
  const [accountType, setAccountTypeState] = useState<AccountType | null>(() =>
    getStoredAccountType(),
  );
  const [isInitializing, setIsInitializing] = useState(true);
  const [isLoggingIn, setIsLoggingIn] = useState(false);
  const [isLoginError, setIsLoginError] = useState(false);
  const [loginError, setLoginError] = useState<Error | null>(null);
  const [sessionRejected, setSessionRejected] = useState(false);
  const [challenge, setChallenge] = useState<{ id: string; accountType: AccountType } | null>(null);

  useEffect(() => {
    const syncSession = () => {
      setUserState(getStoredUser());
      setTokenState(getStoredToken());
      setAccountTypeState(getStoredAccountType());
    };
    const onRejected = () => {
      syncSession();
      setSessionRejected(true);
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === null || event.key.startsWith("sentinel.auth.")) {
        syncSession();
      }
    };
    window.addEventListener(SESSION_REJECTED_EVENT, onRejected);
    window.addEventListener("storage", onStorage);
    syncSession();
    setIsInitializing(false);
    return () => {
      window.removeEventListener(SESSION_REJECTED_EVENT, onRejected);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const submitSignIn = useCallback(async (
    endpoint: "login" | "verify-login",
    body: Record<string, string>,
    typeToUse: AccountType,
  ) => {
    setIsLoggingIn(true);
    setIsLoginError(false);
    setLoginError(null);

    try {
      const response = await fetch(`${API_BASE_URL}/api/auth/${endpoint}/`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      });

      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || "Invalid credentials");
      }
      if (endpoint === "login" && data.verification_required === true && typeof data.challenge_id === "string") {
        setChallenge({ id: data.challenge_id, accountType: typeToUse });
        return;
      }

      const resolvedAccountType = data.account_type || typeToUse;
      if (typeof data.token !== "string" || !data.token.trim()) {
        throw new Error("The sign-in response did not include a session token.");
      }
      const authUser: AuthUser = {
        id: data.user_id,
        username: data.username,
        email: data.email,
        accountType: resolvedAccountType,
        accountName:
          data.account_name || data.username ||
          (resolvedAccountType === "company" ? "Company Account" : "Individual Account"),
        createdAt: new Date().toISOString(),
      };

      setStoredAuth(authUser, data.token);
      if (getStoredToken() !== data.token) {
        throw new Error("Allow browser storage to sign in.");
      }
      setSessionRejected(false);
      setChallenge(null);
      setAccountTypeState(resolvedAccountType);
      setUserState(authUser);
      setTokenState(data.token);
    } catch (err) {
      setIsLoginError(true);
      setLoginError(err instanceof Error ? err : new Error("Login failed"));
    } finally {
      setIsLoggingIn(false);
    }
  }, []);

  const login = useCallback((username: string, password: string, accountTypeParam?: AccountType) => {
    const type = accountTypeParam || accountType || "individual";
    return submitSignIn("login", { username, password, account_type: type }, type);
  }, [accountType, submitSignIn]);

  const verifyLogin = useCallback((code: string) => {
    if (challenge) return submitSignIn("verify-login", { code, challenge_id: challenge.id }, challenge.accountType);
  }, [challenge, submitSignIn]);

  const restartLogin = useCallback(() => {
    setChallenge(null);
    setLoginError(null);
    setIsLoginError(false);
  }, []);

  const logout = useCallback(() => {
    if (token) {
      void fetch(API_BASE_URL + "/api/auth/logout/", {
        method: "POST",
        headers: { Authorization: "Token " + token },
      }).catch(() => {
        // Local access ends immediately even if the server is unreachable.
      });
    }
    clearStoredAuth();
    clearStoredAccountType();
    setUserState(null);
    setTokenState(null);
    setAccountTypeState(null);
    setChallenge(null);
  }, [token]);

  const setAccountType = useCallback((type: AccountType) => {
    setStoredAccountType(type);
    setAccountTypeState(type);
  }, []);

  return {
    user,
    token,
    isAuthenticated: !!user && !!token && !!accountType,
    isInitializing,
    isLoggingIn,
    isLoginError,
    loginError,
    sessionRejected,
    challenge,
    verifyLogin,
    restartLogin,
    login,
    logout,
    accountType,
    setAccountType,
  };
}

type AuthContextValue = ReturnType<typeof useAuthState>;

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const auth = useAuthState();
  return createElement(AuthContext.Provider, { value: auth }, children);
}

export function useAuth(): AuthContextValue {
  const auth = useContext(AuthContext);
  if (!auth) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return auth;
}
