export type DemoRoleKey = 'customer' | 'supervisor';

export interface CustomerRegisterRequest {
  full_name: string;
  email: string;
  password: string;
  tenant_id?: string;
  issue_cookie?: boolean;
}

export interface ForgotPasswordRequest {
  email: string;
  tenant_id?: string;
}

export interface ForgotPasswordResponse {
  message: string;
}

export interface TenantOptionOut {
  tenant_id: string;
  name: string;
}

export interface DemoRoleOption {
  role: DemoRoleKey;
  label: string;
  description: string;
  tenant_id: string;
}

export interface DemoOptionsOut {
  enabled: boolean;
  forgot_password_configured: boolean;
  forgot_password_notice: string;
  roles: DemoRoleOption[];
}

export interface DemoLoginRequest {
  role: DemoRoleKey;
  tenant_id?: string;
  issue_cookie?: boolean;
}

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
