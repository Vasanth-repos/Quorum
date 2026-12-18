import { useState } from 'react';
import { AlertCircle, CheckCircle2, KeyRound, Mail, Phone } from 'lucide-react';
import type { OTPChallengeOut, PortalAccountOut } from '@quorum/contracts';
import { ApiClientError, portalApi } from '../api/client';

interface OtpVerificationPanelProps {
  account: PortalAccountOut;
  onVerified: (challengeId?: string, otpCode?: string) => void;
  compact?: boolean;
}

export function OtpVerificationPanel({ account, onVerified, compact = false }: OtpVerificationPanelProps) {
  const [channel, setChannel] = useState<'email' | 'sms'>(account.email_verified ? 'email' : 'sms');
  const [challenge, setChallenge] = useState<OTPChallengeOut | null>(null);
  const [otpCode, setOtpCode] = useState('');
  const [verifiedMessage, setVerifiedMessage] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleRequestOtp = async () => {
    setSending(true);
    setError(null);
    setVerifiedMessage(null);
    try {
      const res = await portalApi.requestOtpChallenge(account.customer_id, channel);
      setChallenge(res);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : 'Unable to send OTP verification code.');
    } finally {
      setSending(false);
    }
  };

  const handleVerifyOtp = async () => {
    if (!challenge || otpCode.trim().length < 4) {
      setError('Enter the 6-digit verification code sent to your contact on file.');
      return;
    }
    setVerifying(true);
    setError(null);
    try {
      const res = await portalApi.verifyOtp(challenge.challenge_id, otpCode.trim());
      if (res.verified) {
        setVerifiedMessage('Identity verified for sensitive account and fulfillment operations.');
        onVerified(challenge.challenge_id, otpCode.trim());
      } else {
        setError(`${res.reason} (${res.attempts_remaining} attempts remaining).`);
      }
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : 'Failed to verify OTP code.');
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className={`rounded-xl border border-quorum-border bg-quorum-surface shadow-card ${compact ? 'p-4' : 'p-5'}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <KeyRound className="mt-0.5 h-4 w-4 text-quorum-blue" aria-hidden="true" />
          <div>
            <h3 className="text-sm font-semibold text-quorum-navy">
              One-Time Passcode Verification
            </h3>
            <p className="text-xs text-quorum-muted">
              Delivered strictly to a verified contact already registered on your profile.
            </p>
          </div>
        </div>
        {account.otp_verified && !verifiedMessage && (
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200">
            <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
            Verified on file
          </span>
        )}
      </div>

      {error && (
        <div role="alert" className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {verifiedMessage && (
        <div role="status" className="mt-3 flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200">
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{verifiedMessage}</span>
        </div>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setChannel('email')}
          disabled={!account.email_verified}
          aria-pressed={channel === 'email'}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium ${
            channel === 'email'
              ? 'border-quorum-blue bg-quorum-blueSoft text-quorum-blue'
              : 'border-quorum-border bg-quorum-surface text-quorum-muted'
          } disabled:opacity-50`}
        >
          <Mail className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Email ({account.email_masked})</span>
        </button>

        <button
          type="button"
          onClick={() => setChannel('sms')}
          disabled={!account.phone_verified}
          aria-pressed={channel === 'sms'}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium ${
            channel === 'sms'
              ? 'border-quorum-blue bg-quorum-blueSoft text-quorum-blue'
              : 'border-quorum-border bg-quorum-surface text-quorum-muted'
          } disabled:opacity-50`}
        >
          <Phone className="h-3.5 w-3.5" aria-hidden="true" />
          <span>SMS ({account.phone_masked})</span>
        </button>

        <button
          type="button"
          onClick={() => void handleRequestOtp()}
          disabled={sending}
          className="ml-auto rounded-md bg-quorum-blue px-3 py-1.5 text-xs font-semibold text-white hover:bg-quorum-blueHover disabled:opacity-60"
        >
          {sending ? 'Sending...' : challenge ? 'Resend Code' : 'Send Code'}
        </button>
      </div>

      {challenge && (
        <div className="mt-4 flex flex-wrap items-end gap-3 border-t border-quorum-border pt-3">
          <div className="min-w-[180px] flex-1">
            <label htmlFor="otp-code-input" className="mb-1 block text-xs font-medium text-quorum-navy">
              Code sent to {challenge.destination_masked}
            </label>
            <input
              id="otp-code-input"
              type="text"
              inputMode="numeric"
              maxLength={8}
              value={otpCode}
              onChange={(e) => setOtpCode(e.target.value)}
              placeholder="6-digit OTP"
              className="w-full rounded-md border border-quorum-border bg-quorum-elevated px-3 py-1.5 text-sm tabular-nums text-quorum-ink focus:border-quorum-blue focus:outline-none"
            />
          </div>
          <button
            type="button"
            onClick={() => void handleVerifyOtp()}
            disabled={verifying}
            className="rounded-md border border-quorum-gold bg-quorum-goldSoft px-3.5 py-1.5 text-xs font-semibold text-quorum-navy hover:opacity-90 disabled:opacity-60"
          >
            {verifying ? 'Verifying...' : 'Verify OTP'}
          </button>
        </div>
      )}
    </div>
  );
}
