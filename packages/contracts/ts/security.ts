export interface OIDCTokenResponse {
  access_token: string;
  id_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  tenant_id: string;
  role: string;
  user_id: string;
  customer_id?: string | null;
}

export interface SessionPrincipalOut {
  user_id: string;
  subject: string;
  tenant_id: string;
  role: string;
  email: string;
  customer_id?: string | null;
  permissions: string[];
}

export interface OTPChallengeOut {
  challenge_id: string;
  tenant_id: string;
  customer_id: string;
  channel: 'email' | 'sms';
  destination_masked: string;
  expires_at: string;
  max_attempts: number;
}

export interface OTPVerifyResultOut {
  verified: boolean;
  challenge_id: string;
  customer_id: string;
  attempts_used: number;
  attempts_remaining: number;
  escalated: boolean;
  reason: string;
}
