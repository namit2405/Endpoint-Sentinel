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

  const login = useCallback(async (username: string, password: string, accountTypeParam?: AccountType) => {
    setIsLoggingIn(true);
    setIsLoginError(false);
    setLoginError(null);

    try {
      // Use the passed accountType parameter instead of state
      const typeToUse = accountTypeParam || accountType || "individual";
      
      const response = await fetch(`${API_BASE_URL}/api/auth/login/`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ username, password, account_type: typeToUse }),
      });

      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || "Invalid credentials");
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
      setAccountTypeState(resolvedAccountType);
      setUserState(authUser);
      setTokenState(data.token);
    } catch (err) {
      setIsLoginError(true);
      setLoginError(err instanceof Error ? err : new Error("Login failed"));
    } finally {
      setIsLoggingIn(false);
    }
  }, [accountType]);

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
