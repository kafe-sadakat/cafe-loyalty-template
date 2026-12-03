import AsyncStorage from "@react-native-async-storage/async-storage";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";
import { MobileUser, WalletResponse } from "../types/api";

const ACCESS_TOKEN_KEY = "sadakat_access_token";
const REFRESH_TOKEN_KEY = "sadakat_refresh_token";
const USER_CACHE_KEY = "@sadakat/user_v1";
const WALLET_CACHE_KEY = "@sadakat/wallet_v1";

export async function saveAuthTokens(accessToken: string, refreshToken: string): Promise<void> {
  if (Platform.OS === "web") {
    await AsyncStorage.multiSet([
      [ACCESS_TOKEN_KEY, accessToken],
      [REFRESH_TOKEN_KEY, refreshToken],
    ]);
    return;
  }
  await SecureStore.setItemAsync(ACCESS_TOKEN_KEY, accessToken);
  await SecureStore.setItemAsync(REFRESH_TOKEN_KEY, refreshToken);
}

export async function getAccessToken(): Promise<string | null> {
  if (Platform.OS === "web") {
    return AsyncStorage.getItem(ACCESS_TOKEN_KEY);
  }
  return SecureStore.getItemAsync(ACCESS_TOKEN_KEY);
}

export async function getRefreshToken(): Promise<string | null> {
  if (Platform.OS === "web") {
    return AsyncStorage.getItem(REFRESH_TOKEN_KEY);
  }
  return SecureStore.getItemAsync(REFRESH_TOKEN_KEY);
}

export async function clearAllLocalSession(): Promise<void> {
  if (Platform.OS === "web") {
    await AsyncStorage.multiRemove([
      ACCESS_TOKEN_KEY,
      REFRESH_TOKEN_KEY,
      USER_CACHE_KEY,
      WALLET_CACHE_KEY,
    ]);
    return;
  }
  await SecureStore.deleteItemAsync(ACCESS_TOKEN_KEY);
  await SecureStore.deleteItemAsync(REFRESH_TOKEN_KEY);
  await AsyncStorage.multiRemove([USER_CACHE_KEY, WALLET_CACHE_KEY]);
}

export async function cacheUserProfile(user: MobileUser): Promise<void> {
  await AsyncStorage.setItem(USER_CACHE_KEY, JSON.stringify(user));
}

export async function getCachedUserProfile(): Promise<MobileUser | null> {
  const raw = await AsyncStorage.getItem(USER_CACHE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as MobileUser;
  } catch {
    return null;
  }
}

export async function cacheWallet(wallet: WalletResponse): Promise<void> {
  await AsyncStorage.setItem(WALLET_CACHE_KEY, JSON.stringify(wallet));
}

export async function getCachedWallet(): Promise<WalletResponse | null> {
  const raw = await AsyncStorage.getItem(WALLET_CACHE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as WalletResponse;
  } catch {
    return null;
  }
}
