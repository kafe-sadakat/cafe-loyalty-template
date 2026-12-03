import Constants from "expo-constants";
import {
  CafeDetailResponse,
  CafeSummary,
  LegalResponse,
  MobileUser,
  WalletResponse,
} from "../types/api";
import {
  clearAllLocalSession,
  getAccessToken,
  getRefreshToken,
  saveAuthTokens,
} from "./storage";

declare const __DEV__: boolean;

function resolveApiBaseUrl(): string {
  if (typeof __DEV__ !== "undefined" && __DEV__) {
    const hostUri = Constants.expoConfig?.hostUri;
    if (hostUri) {
      const lanHost = hostUri.split(":")[0];
      if (lanHost && lanHost !== "localhost" && lanHost !== "127.0.0.1") {
        return `http://${lanHost}:8000`;
      }
    }
    return "http://localhost:8000";
  }
  return (Constants.expoConfig?.extra?.apiBaseUrl as string | undefined) || "http://localhost:8000";
}

const DEFAULT_API_URL = resolveApiBaseUrl();

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function tryRefreshTokens(): Promise<string | null> {
  const refreshToken = await getRefreshToken();
  if (!refreshToken) return null;

  try {
    const res = await fetch(`${DEFAULT_API_URL}/api/v1/mobile/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (!res.ok) {
      await clearAllLocalSession();
      return null;
    }
    const data = await res.json();
    if (data.access_token && data.refresh_token) {
      await saveAuthTokens(data.access_token, data.refresh_token);
      return data.access_token as string;
    }
    return null;
  } catch {
    return null;
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  authenticated = true
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };

  if (authenticated) {
    const accessToken = await getAccessToken();
    if (accessToken) {
      headers.Authorization = `Bearer ${accessToken}`;
    }
  }

  let res = await fetch(`${DEFAULT_API_URL}${path}`, {
    ...options,
    headers,
  });

  if (res.status === 401 && authenticated) {
    const newAccess = await tryRefreshTokens();
    if (newAccess) {
      headers.Authorization = `Bearer ${newAccess}`;
      res = await fetch(`${DEFAULT_API_URL}${path}`, {
        ...options,
        headers,
      });
    }
  }

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(
      body.message || body.detail || "İşlem sırasında bir hata oluştu.",
      res.status,
      body.status || "error"
    );
  }
  return body as T;
}

export const mobileApi = {
  getLegal: () => apiRequest<LegalResponse>("/api/v1/mobile/legal", {}, false),

  requestOtp: (phone: string) =>
    apiRequest<{ status: string; is_registered: boolean; expires_in: number; message: string }>(
      "/api/v1/mobile/auth/request-otp",
      { method: "POST", body: JSON.stringify({ phone }) },
      false
    ),

  verifyOtp: (payload: {
    phone: string;
    code: string;
    full_name?: string;
    kvkk_read: boolean;
    marketing_consent: boolean;
    platform: string;
    device_name: string;
  }) =>
    apiRequest<{
      status: string;
      user: MobileUser;
      access_token: string;
      refresh_token: string;
    }>(
      "/api/v1/mobile/auth/verify-otp",
      { method: "POST", body: JSON.stringify(payload) },
      false
    ),

  signInWithApple: (payload: {
    apple_sub: string;
    identity_token?: string | null;
    full_name?: string;
    email?: string | null;
    kvkk_read: boolean;
    marketing_consent: boolean;
    platform: string;
    device_name: string;
  }) =>
    apiRequest<{
      status: string;
      user: MobileUser;
      access_token: string;
      refresh_token: string;
    }>(
      "/api/v1/mobile/auth/apple",
      { method: "POST", body: JSON.stringify(payload) },
      false
    ),

  listCafes: (q = "", city = "", authenticated = true) =>
    apiRequest<{ status: string; cafes: CafeSummary[] }>(
      `/api/v1/mobile/cafes?q=${encodeURIComponent(q)}&city=${encodeURIComponent(city)}`,
      {},
      authenticated
    ),

  getCafeDetail: (slug: string, authenticated = true) =>
    apiRequest<CafeDetailResponse>(`/api/v1/mobile/cafes/${encodeURIComponent(slug)}`, {}, authenticated),

  joinCafe: (slug: string) =>
    apiRequest<{ status: string; message: string }>(`/api/v1/mobile/cafes/${encodeURIComponent(slug)}/join`, {
      method: "POST",
    }),

  getWallet: () => apiRequest<WalletResponse>("/api/v1/mobile/wallet"),

  scanQr: (qr_data: string, cafe_slug?: string) =>
    apiRequest<{
      status: string;
      message: string;
      reward_unlocked?: boolean;
      cafe: { slug: string; name: string; accent_color: string };
      card: { current_stamps: number; stamp_target: number; usable_rewards_count: number; reward_name: string };
    }>("/api/v1/mobile/scan", {
      method: "POST",
      body: JSON.stringify({ qr_data, cafe_slug }),
    }),

  redeemReward: (slug: string, staff_token: string, reward_id?: number) =>
    apiRequest<{ status: string; message: string }>(
      `/api/v1/mobile/cafes/${encodeURIComponent(slug)}/redeem`,
      {
        method: "POST",
        body: JSON.stringify({ staff_token, reward_id }),
      }
    ),

  updateProfile: (payload: { full_name?: string; marketing_consent?: boolean }) =>
    apiRequest<{ status: string; user: MobileUser }>("/api/v1/mobile/profile", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  setBirthday: (birth_date: string) =>
    apiRequest<{ status: string; message: string; user: MobileUser }>("/api/v1/mobile/birthday", {
      method: "POST",
      body: JSON.stringify({ birth_date }),
    }),

  registerPushToken: (push_token: string, platform: "ios" | "android") =>
    apiRequest<{ status: string }>("/api/v1/mobile/push-token", {
      method: "POST",
      body: JSON.stringify({ push_token, platform }),
    }),

  exportMyData: () => apiRequest<Record<string, unknown>>("/api/v1/mobile/account/export"),

  deleteMyAccount: () =>
    apiRequest<{ status: string; message: string }>("/api/v1/mobile/account", {
      method: "DELETE",
    }),

  logout: async () => {
    const rt = await getRefreshToken();
    if (rt) {
      await apiRequest("/api/v1/mobile/auth/logout", {
        method: "POST",
        body: JSON.stringify({ refresh_token: rt }),
      }).catch(() => null);
    }
    await clearAllLocalSession();
  },
};
