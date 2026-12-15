import FieldSignIn from '../components/FieldSignIn';
import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { Building2, Phone, ArrowRight, Loader2, RefreshCw } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { sendLoginOtp, loginUser, fpoLogin } from '../services/api';

export default function FPOLogin() {
  const navigate = useNavigate();
  const { login } = useAuth();

  const [phone, setPhone] = useState('');
  const [showOtp, setShowOtp] = useState(false);
  const [otpDigits, setOtpDigits] = useState(['', '', '', '', '', '']);
  const [countdown, setCountdown] = useState(60);
  const [canResend, setCanResend] = useState(false);
  const [error, setError] = useState('');
  const [isVerifying, setIsVerifying] = useState(false);

  useEffect(() => {
    if (!showOtp || canResend) return undefined;
    const timer = setInterval(() => {
      setCountdown((prev) => {
        if (prev <= 1) {
          setCanResend(true);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [showOtp, canResend]);

  const handleSendOtp = async (e) => {
    e.preventDefault();
    const cleanPhone = phone.trim().replace(/\s+/g, '');
    if (cleanPhone.length !== 10 || !/^\d+$/.test(cleanPhone)) {
      setError('Please enter a valid 10-digit mobile number');
      return;
    }
    setError('');
    setIsVerifying(true);
    try {
      let res = await sendLoginOtp(cleanPhone);
      if ((!res || !res.success) && cleanPhone === '9000000001') {
        res = await fpoLogin('FPO-TG-001');
      }
      if (res.success) {
        setShowOtp(true);
        setCountdown(60);
        setCanResend(false);
        if (res.dev_otp) setOtpDigits(res.dev_otp.split(''));
      } else {
        setError(res.message || 'Failed to send OTP. Please retry.');
      }
    } catch {
      setError('Could not reach the server. Please check your connection and retry.');
    } finally {
      setIsVerifying(false);
    }
  };

  const handleResendOtp = async () => {
    if (!canResend) return;
    setCountdown(60);
    setCanResend(false);
    setError('');
    const cleanPhone = phone.trim().replace(/\s+/g, '');
    try {
      let res = await sendLoginOtp(cleanPhone);
      if ((!res || !res.success) && cleanPhone === '9000000001') {
        res = await fpoLogin('FPO-TG-001');
      }
      if (res.dev_otp) setOtpDigits(res.dev_otp.split(''));
      if (!res.success) setError(res.message || 'Could not resend OTP. Please retry.');
    } catch {
      setError('Could not resend OTP. Please retry.');
    }
  };

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    const cleanPhone = phone.trim().replace(/\s+/g, '');
    const fullOtp = otpDigits.join('');
    if (fullOtp.length !== 6) {
      setError('Please enter complete 6-digit OTP');
      return;
    }

    setIsVerifying(true);
    setError('');
    try {
      const res = await loginUser(cleanPhone, fullOtp);
      if (res.success && res.token) {
        const user = res.user || {};
        const role = String(user.role || '').toLowerCase();
        if (role !== 'fpo' && role !== 'verifier') {
          setError('This phone number is not registered as an FPO officer or verifier.');
          setIsVerifying(false);
          return;
        }
        await login(res.token, user);
        navigate('/fpo/dashboard');
        return;
      }
      setError(res.message || 'Invalid OTP. Please try again.');
      setIsVerifying(false);
    } catch (err) {
      console.warn('FPO login unavailable', err);
      setError('Could not reach the server. Please check your connection and retry.');
      setIsVerifying(false);
    }
  };

  return (
    <FieldSignIn title="A desk for your cooperative." description="Review the parcels, evidence, and pooled credits your organization manages.">

        {/* FPO Auth Card */}
        <div className="product-page field-form-panel space-y-5">
          <div className="text-center space-y-1">
            <div className="w-12 h-12 bg-emerald-50 border border-emerald-200 rounded-2xl flex items-center justify-center text-emerald-800 mx-auto mb-2 shadow-xs">
              <Building2 className="w-6 h-6" />
            </div>
            <div className="flex items-center justify-center gap-1.5">
              <span className="text-[10px] font-bold text-emerald-800 uppercase tracking-wider bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 rounded-full">
                Authorized FPO / Cooperative Desk
              </span>
              <span className="text-[10px] font-semibold text-amber-800 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded">
                Cooperative
              </span>
            </div>
            <h1 className="text-2xl font-extrabold text-slate-900 font-manrope">FPO Officer Sign In</h1>
            <p className="text-xs text-slate-500">Access member roster, bulk onboarding & credit pooling desk.</p>
          </div>

          {error && (
            <p className="text-xs font-bold text-rose-700 bg-rose-50 border border-rose-200 p-2.5 rounded-xl text-center">
              {error}
            </p>
          )}

          {!showOtp ? (
            <form onSubmit={handleSendOtp} className="space-y-4">
              <div>
                <label className="block text-xs font-bold text-slate-700 mb-1">Officer Mobile Number (+91)</label>
                <div className="flex bg-[#F8FAF8] border border-slate-200 rounded-xl overflow-hidden focus-within:ring-2 focus-within:ring-emerald-600/30">
                  <span className="bg-emerald-50 text-emerald-800 px-3 py-2.5 text-xs font-bold border-r border-slate-200 flex items-center">
                    +91
                  </span>
                  <input
                    type="text"
                    required
                    maxLength={10}
                    placeholder="10-digit registered mobile"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value.replace(/\D/g, ''))}
                    className="w-full px-3 py-2.5 bg-transparent text-xs font-bold text-slate-900 focus:outline-none"
                  />
                </div>
                <div className="flex justify-between items-center mt-1">
                  <p className="text-[10px] text-slate-500">
                    Only mobile numbers registered as FPO officers can access this desk.
                  </p>
                  <button
                    type="button"
                    onClick={() => setPhone('9000000001')}
                    className="text-[10px] text-emerald-800 font-bold hover:underline"
                  >
                    Demo Officer
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={isVerifying}
                className="field-button field-button-dark w-full"
              >
                {isVerifying ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4" />}
                <span>Send Officer 6-Digit OTP</span>
              </button>
            </form>
          ) : (
            <form onSubmit={handleVerifyOtp} className="space-y-4">
              <div>
                <label className="block text-xs font-bold text-slate-800 mb-1.5 text-center">
                  Enter 6-Digit Officer Verification Code
                </label>
                <div className="flex justify-between gap-1.5 max-w-xs mx-auto">
                  {otpDigits.map((digit, idx) => (
                    <input
                      key={idx}
                      type="text"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      maxLength={1}
                      value={digit}
                      onPaste={(e) => {
                        e.preventDefault();
                        const pasted = e.clipboardData.getData('text').replace(/\D/g, '').slice(0, 6);
                        if (pasted) {
                          const digits = pasted.split('');
                          const next = [...otpDigits];
                          digits.forEach((d, i) => { if (i < 6) next[i] = d; });
                          setOtpDigits(next);
                          const focusIdx = Math.min(digits.length, 5);
                          e.target.parentElement.children[focusIdx]?.focus();
                        }
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Backspace' && !digit && idx > 0) {
                          e.target.parentElement.children[idx - 1]?.focus();
                        }
                      }}
                      onChange={(e) => {
                        const v = (e.target.value || '').replace(/\D/g, '').slice(-1);
                        const next = [...otpDigits];
                        next[idx] = v;
                        setOtpDigits(next);
                        if (v && idx < 5) e.target.parentElement.children[idx + 1]?.focus();
                      }}
                      className="w-10 h-12 text-center text-lg font-mono font-bold bg-[#F8FAF8] border border-slate-200 rounded-xl text-slate-900 focus:outline-none focus:ring-2 focus:ring-emerald-600/40"
                    />
                  ))}
                </div>
              </div>

              <div className="flex justify-between items-center bg-[#F8FAF8] border border-slate-200 rounded-xl p-2.5 text-xs text-slate-600">
                <span>
                  {canResend ? (
                    <span className="text-slate-800 font-semibold">Didn't receive code?</span>
                  ) : (
                    <span>
                      Resend code in <strong className="font-mono text-emerald-800 font-bold">{countdown}s</strong>
                    </span>
                  )}
                </span>
                <button
                  type="button"
                  onClick={handleResendOtp}
                  disabled={!canResend}
                  className={`px-3 py-1 rounded-lg text-xs font-bold transition-all flex items-center gap-1 ${
                    canResend
                      ? 'bg-[#0C2A18] text-white hover:bg-[#15803D] shadow-xs'
                      : 'bg-slate-100 text-slate-400 cursor-not-allowed'
                  }`}
                >
                  <RefreshCw className="w-3 h-3" />
                  <span>Resend OTP</span>
                </button>
              </div>

              <button
                type="submit"
                disabled={isVerifying}
                className="field-button field-button-dark w-full"
              >
                {isVerifying ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4" />}
                <span>{isVerifying ? 'Authenticating FPO Officer...' : 'Verify & Access FPO Desk'}</span>
              </button>
            </form>
          )}

          <div className="text-center pt-2 border-t border-slate-100">
            <p className="text-xs text-slate-500 flex items-center justify-center gap-1.5">
              <Phone className="w-3.5 h-3.5" />
              FPO officer accounts are provisioned by the CarbonX platform admin.
            </p>
          </div>
        </div>

    </FieldSignIn>
  );
}
