export interface MobileUser {
  id: number;
  full_name: string;
  phone_e164: string | null;
  phone_formatted: string | null;
  email: string | null;
  has_apple_linked: boolean;
  marketing_consent: boolean;
  birth_date: string | null;
  created_at: string;
}

export interface VipTier {
  code: "bronze" | "silver" | "gold";
  name: string;
  badge_color: string;
  lifetime_stamps: number;
  next_tier_name: string | null;
  stamps_to_next: number;
  progress_pct: number;
  perks: string[];
}

export interface UsableReward {
  id: number;
  issued_at: string;
}

export interface WalletCard {
  cafe_id: number;
  cafe_slug: string;
  cafe_name: string;
  accent_color: string;
  city: string;
  district: string;
  is_operational: boolean;
  current_stamps: number;
  stamp_target: number;
  reward_name: string;
  usable_rewards_count: number;
  usable_rewards: UsableReward[];
  lifetime_stamps: number;
  pending_gifts: number;
  cafe_tier: VipTier;
  joined_at: string;
  last_visit_at: string | null;
}

export interface WalletResponse {
  status: "success";
  user: MobileUser;
  global_tier: VipTier;
  summary: {
    active_cards_count: number;
    total_usable_rewards: number;
    total_lifetime_stamps: number;
  };
  customer_qr_payload: string;
  cards: WalletCard[];
  birthday_gift: { message: string; active: true } | null;
  synced_at: string;
}

export interface CafeSummary {
  id: number;
  slug: string;
  name: string;
  accent_color: string;
  reward_name: string;
  stamp_target: number;
  logo_url: string;
  city: string;
  district: string;
  address: string;
  joined: boolean;
  current_stamps: number;
  usable_rewards_count: number;
}

export interface CafeProduct {
  id: number;
  name: string;
  description: string;
  price: number;
  category: string;
  image_url: string | null;
  is_new: number;
  discount_price: number | null;
  discount_label: string | null;
}

export interface CafeCampaign {
  id: number;
  title: string;
  description: string;
  badge: string;
  reward_stamps: number;
  action_url: string | null;
  action_label: string | null;
}

export interface CafeDetailResponse {
  status: "success";
  cafe: {
    id: number;
    slug: string;
    name: string;
    accent_color: string;
    reward_name: string;
    stamp_target: number;
    city: string;
    district: string;
    address: string;
    menu_note: string;
    kvkk_text: string;
  };
  joined: boolean;
  card: {
    current_stamps: number;
    stamp_target: number;
    usable_rewards_count: number;
    usable_rewards: UsableReward[];
    reward_name: string;
    total_lifetime_stamps: number;
  } | null;
  tier: VipTier | null;
  categories: string[];
  products: CafeProduct[];
  campaigns: CafeCampaign[];
}

export interface LegalResponse {
  status: "success";
  kvkk_disclosure: string;
  marketing_consent: string;
  privacy_policy_url: string;
  account_deletion_info: string;
}
