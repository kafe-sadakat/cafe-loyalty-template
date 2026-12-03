import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { MobileUser } from "../types/api";
import { mobileApi } from "../services/api";
import {
  cacheUserProfile,
  clearAllLocalSession,
  getAccessToken,
  getCachedUserProfile,
  saveAuthTokens,
} from "../services/storage";

interface AuthContextValue {
  user: MobileUser | null;
  loading: boolean;
  guestMode: boolean;
  setGuestMode: (v: boolean) => void;
  completeAuth: (user: MobileUser, accessToken: string, refreshToken: string) => Promise<void>;
  updateUserLocal: (user: MobileUser) => Promise<void>;
  signOut: () => Promise<void>;
  deleteAccountPermanently: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<MobileUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [guestMode, setGuestMode] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const token = await getAccessToken();
        if (token) {
          const cached = await getCachedUserProfile();
          if (cached) setUser(cached);
        }
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const completeAuth = useCallback(
    async (nextUser: MobileUser, accessToken: string, refreshToken: string) => {
      await saveAuthTokens(accessToken, refreshToken);
      await cacheUserProfile(nextUser);
      setGuestMode(false);
      setUser(nextUser);
    },
    []
  );

  const updateUserLocal = useCallback(async (nextUser: MobileUser) => {
    await cacheUserProfile(nextUser);
    setUser(nextUser);
  }, []);

  const signOut = useCallback(async () => {
    await mobileApi.logout();
    setUser(null);
  }, []);

  const deleteAccountPermanently = useCallback(async () => {
    await mobileApi.deleteMyAccount();
    await clearAllLocalSession();
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        guestMode,
        setGuestMode,
        completeAuth,
        updateUserLocal,
        signOut,
        deleteAccountPermanently,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
