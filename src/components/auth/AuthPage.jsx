import React, { useState, useEffect } from 'react';
import { 
  X, 
  Eye, 
  EyeOff, 
  Lock, 
  Mail, 
  User, 
  Phone, 
  ShieldCheck, 
  CheckCircle2, 
  ArrowRight, 
  Sprout, 
  Building2, 
  Store, 
  Home, 
  ShieldAlert,
  KeyRound,
  ExternalLink,
  Copy,
  Check,
  ArrowLeft,
  LogIn
} from 'lucide-react';
import confetti from 'canvas-confetti';
import { dbSignInUser, dbRegisterUser, dbResetPasswordForEmail } from '../../lib/supabaseClient';

export default function AuthPage({ isOpen, initialMode = 'login', onClose, onLoginSuccess }) {
  const [mode, setMode] = useState(initialMode); // 'login' | 'register'
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [successToast, setSuccessToast] = useState('');

  // Form Fields
  const [identifier, setIdentifier] = useState('');
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [selectedRole, setSelectedRole] = useState('farmer');
  const [roleDetail, setRoleDetail] = useState('');
  const [showDetailSuggestions, setShowDetailSuggestions] = useState(false);
  const [farmerId, setFarmerId] = useState('');
  const [shopLicenseId, setShopLicenseId] = useState('');
  const [rememberMe, setRememberMe] = useState(true);

  // Forgot Password / Temporary Password States
  const [resetEmail, setResetEmail] = useState('');
  const [temporaryPassword, setTemporaryPassword] = useState('');
  const [mailSent, setMailSent] = useState(false);
  const [copied, setCopied] = useState(false);

  // Sync initialMode when prop changes
  useEffect(() => {
    setMode(initialMode);
    setErrorMessage('');
    setSuccessToast('');
    setMailSent(false);
  }, [initialMode, isOpen]);

  // Handle ESC key to close
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && isOpen) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  // Location / Address auto-suggestions per role (triggered after user starts typing)
  const ROLE_SUGGESTIONS = {
    farmer: [
      'Kasimkota, Anakapalli Mandal',
      'Anandapuram Mandal, Visakhapatnam',
      'Pendurthi Peri-Urban Agro Zone',
      'Sabbavaram Cluster, Visakhapatnam',
      'Munagapaka Agro Belt',
      'Chodavaram Farming Sector',
      'Bheemunipatnam (Bheemili) Coastal Farms',
      'Padmanabham Mandal, Vizag',
      'Devarapalli Vegetable Zone'
    ],
    kirana: [
      'Sri Lakshmi Stores, MVP Colony Sector 4',
      'Balaji Provisions, Seethammadhara Ward 12',
      'Annapurna Super Bazaar, Gajuwaka Main Road',
      'Venkateswara General Store, NAD Junction',
      'Sai Ram Traders, Dwaraka Nagar Ward 8',
      'Sri Krishna Kirana, Madhurawada Sector 2',
      'Ganesh Kirana & General Store, Akkayyapalem',
      'Siva Sakthi Kirana, Pendurthi Main Road'
    ],
    consumer: [
      'Seethammadhara NE Sector, Visakhapatnam',
      'MVP Colony Sector 3, Visakhapatnam',
      'Dwaraka Nagar 2nd Lane, Visakhapatnam',
      'Madhurawada IT SEZ Residential Colony',
      'Gajuwaka Industrial Corridor, Visakhapatnam',
      'Rushikonda Tech Park / IT SEZ',
      'Andhra University South Campus Mess',
      'Novotel Varun Beach Central Kitchen',
      'Care Hospital Canteen, Ram Nagar',
      'Siripuram Towers, Visakhapatnam',
      'Yendada Beach Road Apartments'
    ]
  };

  // Stakeholder roles for registration (Admin is strictly credentials-only and cannot be registered)
  const roles = [
    {
      id: 'farmer',
      name: 'Farmer',
      icon: Sprout,
      color: 'emerald',
      placeholder: 'Village & Mandal (e.g. Kasimkota, Anakapalli)'
    },
    {
      id: 'kirana',
      name: 'Kirana Shop',
      icon: Store,
      color: 'amber',
      placeholder: 'Store Name & Ward (e.g. Sri Lakshmi Stores, MVP Colony)'
    },
    {
      id: 'consumer',
      name: 'Customer',
      icon: Home,
      color: 'cyan',
      placeholder: 'Delivery Colony or Enterprise (e.g. Seethammadhara NE Sector)'
    }
  ];

  const activeSuggestions = roleDetail.trim().length > 0
    ? (ROLE_SUGGESTIONS[selectedRole] || []).filter(item =>
        item.toLowerCase().includes(roleDetail.toLowerCase().trim())
      )
    : [];

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErrorMessage('');

    if (mode === 'login') {
      if (!identifier.trim()) {
        setErrorMessage('Please enter your email, phone number, or username.');
        return;
      }
      if (!password) {
        setErrorMessage('Please enter your password.');
        return;
      }

      setIsLoading(true);

      // Perform real Supabase database authentication
      const result = await dbSignInUser({ identifier, password });
      setIsLoading(false);

      if (result && result.user) {
        let extractedFarmerId = result.user.farmerId || '';
        let extractedShopLic = result.user.shopLicenseId || '';
        if (!extractedFarmerId && result.user.detail) {
          const m = result.user.detail.match(/Farmer ID:\s*([^\s|]+)/i);
          if (m) extractedFarmerId = m[1];
        }
        if (!extractedShopLic && result.user.detail) {
          const m = result.user.detail.match(/Shop Lic(?:ence)?:\s*([^\s|]+)/i);
          if (m) extractedShopLic = m[1];
        }

        const loggedUser = {
          ...result.user,
          farmerId: extractedFarmerId,
          shopLicenseId: extractedShopLic,
          token: result.user.token || result.token || null,
          loginTime: new Date().toLocaleTimeString()
        };

        // Save active session
        localStorage.setItem('farmdirect_user', JSON.stringify(loggedUser));

        // Trigger celebratory confetti
        try {
          confetti({
            particleCount: 80,
            spread: 70,
            origin: { y: 0.6 }
          });
        } catch (_) {}

        if (loggedUser.isTempPasswordLogin) {
          setSuccessToast('Welcome back! Signed in with Temporary Password.');
        } else if (loggedUser.role === 'admin') {
          setSuccessToast('Admin access verified! Accessing Operations Panel...');
        } else {
          setSuccessToast(`Welcome back, ${loggedUser.name}!`);
        }
        setTimeout(() => {
          if (onLoginSuccess) onLoginSuccess(loggedUser);
          onClose();
        }, 1000);
      } else {
        setErrorMessage(result?.error || 'Unable to sign in. Please verify your credentials or use forgot password.');
      }

    } else {
      // Register Mode Validation
      if (!fullName.trim()) {
        setErrorMessage('Please enter your full name.');
        return;
      }
      if (!email.trim() && !phone.trim()) {
        setErrorMessage('Please provide an email or phone number.');
        return;
      }
      if (!password || password.length < 6) {
        setErrorMessage('Password must be at least 6 characters.');
        return;
      }
      if (password !== confirmPassword) {
        setErrorMessage('Passwords do not match.');
        return;
      }

      if (selectedRole === 'farmer' && !farmerId.trim()) {
        setErrorMessage('Farmer ID / e-Crop Passbook Number is required for farmer registration.');
        return;
      }

      if (selectedRole === 'kirana' && !shopLicenseId.trim()) {
        setErrorMessage('Shop Licence ID / Trade License Number is required for Kirana Depot registration.');
        return;
      }

      setIsLoading(true);

      const targetEmail = email.trim() || `${phone.replace(/\s+/g, '')}@farmdirect.in`;
      const baseDetail = roleDetail.trim() || (selectedRole === 'farmer' ? 'Kasimkota, Anakapalli' : selectedRole === 'kirana' ? 'Visakhapatnam Ward' : 'Visakhapatnam Urban');
      const combinedDetail = selectedRole === 'farmer'
        ? `${baseDetail} | Farmer ID: ${farmerId.trim()}`
        : selectedRole === 'kirana'
        ? `${baseDetail} | Shop Lic: ${shopLicenseId.trim()}`
        : baseDetail;

      // Perform real Supabase registration in 'profiles' table
      const registeredProfile = await dbRegisterUser({
        email: targetEmail,
        fullName: fullName.trim(),
        role: selectedRole,
        phone: phone.trim(),
        detail: combinedDetail,
        farmerId: selectedRole === 'farmer' ? farmerId.trim() : null,
        shopLicenseId: selectedRole === 'kirana' ? shopLicenseId.trim() : null,
        password: password
      });

      setIsLoading(false);

      if (!registeredProfile || registeredProfile.error) {
        const err = registeredProfile?.error || '';
        if (err.toLowerCase().includes('rate limit')) {
          setErrorMessage('Supabase email rate limit reached (max 3-4 signup emails/hour). You can disable "Confirm email" in Supabase Auth settings to remove this limit, or wait a few minutes.');
        } else {
          setErrorMessage(err || 'Unable to register profile in Supabase. Please check your network or try a different email.');
        }
        return;
      }

      const profile = registeredProfile.user || registeredProfile;
      const newUser = {
        id: profile.id,
        name: profile.name || profile.full_name || fullName.trim(),
        email: profile.email || targetEmail,
        phone: profile.phone || phone.trim(),
        role: selectedRole,
        detail: combinedDetail,
        farmerId: selectedRole === 'farmer' ? farmerId.trim() : '',
        shopLicenseId: selectedRole === 'kirana' ? shopLicenseId.trim() : '',
        token: profile.token || ('jwt-auth-token-' + Date.now()),
        loginTime: new Date().toLocaleTimeString()
      };

      localStorage.setItem('farmdirect_user', JSON.stringify(newUser));

      try {
        confetti({
          particleCount: 100,
          spread: 80,
          origin: { y: 0.5 }
        });
      } catch (_) {}

      setSuccessToast(`Account registered in Supabase! Welcome to FarmDirect 2.0.`);
      setTimeout(() => {
        if (onLoginSuccess) onLoginSuccess(newUser);
        onClose();
      }, 1400);
    }
  };

  // Forgot Password: Send Native Supabase Password Recovery Email
  const handleSendPasswordReset = async (e) => {
    if (e) e.preventDefault();
    if (!resetEmail.trim()) {
      setErrorMessage('Please enter your email address to receive password reset instructions.');
      return;
    }
    if (!resetEmail.includes('@') || !resetEmail.includes('.')) {
      setErrorMessage('Please enter a valid email address (e.g. user@example.com).');
      return;
    }

    setIsLoading(true);
    setErrorMessage('');

    try {
      const res = await dbResetPasswordForEmail(resetEmail);
      setIsLoading(false);

      if (res && res.success) {
        setMailSent(true);
        setSuccessToast(`Password reset link dispatched to ${resetEmail}!`);
        try {
          confetti({
            particleCount: 65,
            spread: 60,
            origin: { y: 0.6 }
          });
        } catch (_) {}
      } else {
        setErrorMessage(res?.error || 'Unable to send password recovery email. Please verify your email.');
      }
    } catch (err) {
      setIsLoading(false);
      setErrorMessage(err?.message || 'Password reset request failed.');
    }
  };

  if (!isOpen) return null;

  return (
    <div 
      className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 overflow-y-auto bg-slate-900/60 dark:bg-black/75 backdrop-blur-sm transition-opacity animate-in fade-in duration-200"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
    >
      {/* Centered Authentication Card */}
      <div 
        className="relative w-full max-w-md bg-[#FAF6EF] rounded-[28px] shadow-2xl border border-[#78947F]/40 p-6 sm:p-8 transition-all my-8 text-[#102F27]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Close Button */}
        <button
          onClick={onClose}
          className="absolute top-5 right-5 p-2 rounded-full text-[#78947F] hover:text-[#102F27] hover:bg-[#F2EBDD] transition-colors cursor-pointer"
          aria-label="Close authentication modal"
        >
          <X className="w-5 h-5" />
        </button>

        {/* Header: Title & Subtitle */}
        <div className="mb-4 pt-1">
          <h2 id="auth-modal-title" className="text-2xl sm:text-[26px] font-bold text-[#102F27] tracking-tight">
            {mode === 'login' ? 'Sign in' : mode === 'register' ? 'Create an account' : 'Reset Password'}
          </h2>
          <p className="text-sm text-[#78947F] mt-1">
            {mode === 'login' 
              ? 'to continue to FarmDirect 2.0' 
              : mode === 'register' 
              ? 'to get started with FarmDirect 2.0' 
              : 'Receive a secure temporary password via email'}
          </p>
        </div>

        {/* Mode Toggle Tabs (Hidden in forgot password mode) */}
        {mode !== 'forgot' && (
          <div className="flex p-1 bg-[#F2EBDD] rounded-xl mb-5 border border-[#78947F]/30">
            <button
              type="button"
              onClick={() => {
                setMode('login');
                setErrorMessage('');
              }}
              className={`flex-1 py-2 text-xs font-bold rounded-lg transition-all cursor-pointer ${
                mode === 'login'
                  ? 'bg-[#185844] text-[#F2EBDD] shadow-sm'
                  : 'text-[#102F27]/70 hover:text-[#102F27]'
              }`}
            >
              Login
            </button>
            <button
              type="button"
              onClick={() => {
                setMode('register');
                setErrorMessage('');
              }}
              className={`flex-1 py-2 text-xs font-bold rounded-lg transition-all cursor-pointer ${
                mode === 'register'
                  ? 'bg-[#185844] text-[#F2EBDD] shadow-sm'
                  : 'text-[#102F27]/70 hover:text-[#102F27]'
              }`}
            >
              Register
            </button>
          </div>
        )}

        {/* Toast Notification */}
        {successToast && (
          <div className="mb-4 p-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-500/30 text-emerald-800 dark:text-emerald-300 text-xs font-semibold flex items-center gap-2 animate-in fade-in duration-200">
            <CheckCircle2 className="w-4 h-4 text-emerald-600 dark:text-emerald-400 shrink-0" />
            <span>{successToast}</span>
          </div>
        )}

        {/* Error Alert */}
        {errorMessage && (
          <div className="mb-4 p-3 rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-500/30 text-rose-800 dark:text-rose-300 text-xs font-medium flex items-center gap-2 animate-in fade-in duration-200">
            <ShieldAlert className="w-4 h-4 text-rose-600 shrink-0" />
            <span>{errorMessage}</span>
          </div>
        )}

        {/* Main Content: Forgot Password Flow or Login/Register Form */}
        {mode === 'forgot' ? (
          /* ================= FORGOT PASSWORD / SUPABASE AUTH RECOVERY ================= */
          <div className="space-y-4 animate-in fade-in duration-200">
            {!mailSent ? (
              /* Step 1: Enter Email to Receive Password Reset Link */
              <form onSubmit={handleSendPasswordReset} className="space-y-4">

                {/* Email Address Input */}
                <div>
                  <label className="block text-xs font-semibold text-[#102F27] mb-1.5">
                    Registered Email Address
                  </label>
                  <div className="relative">
                    <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-[#78947F]">
                      <Mail className="w-4 h-4" />
                    </div>
                    <input
                      type="email"
                      value={resetEmail}
                      onChange={(e) => setResetEmail(e.target.value)}
                      placeholder="e.g. name@example.com"
                      className="w-full pl-10 pr-3.5 py-2.5 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40 focus:border-[#185844] transition-all"
                      required
                      autoFocus
                    />
                  </div>
                </div>

                {/* Send Password Reset Email Button */}
                <button
                  type="submit"
                  disabled={isLoading}
                  className="w-full py-3 px-4 rounded-xl font-bold text-sm tracking-wide text-[#F2EBDD] uppercase bg-[#185844] hover:bg-[#102F27] transition-all shadow-md shadow-[#102F27]/20 hover:scale-[1.01] active:scale-[0.99] flex items-center justify-center gap-2 mt-2 disabled:opacity-75 disabled:pointer-events-none cursor-pointer"
                >
                  {isLoading ? (
                    <>
                      <svg className="animate-spin h-4 w-4 text-white" viewBox="0 0 24 24" fill="none">
                        <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                        <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z" />
                      </svg>
                      <span>Sending Password Reset Email...</span>
                    </>
                  ) : (
                    <>
                      <Mail className="w-4 h-4" />
                      <span>Send Password Reset Link</span>
                    </>
                  )}
                </button>

                {/* Back to Sign In Link */}
                <div className="pt-2 text-center">
                  <button
                    type="button"
                    onClick={() => {
                      setMode('login');
                      setErrorMessage('');
                    }}
                    className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#78947F] hover:text-[#185844] transition-colors cursor-pointer"
                  >
                    <ArrowLeft className="w-3.5 h-3.5" />
                    <span>Back to Sign In</span>
                  </button>
                </div>
              </form>
            ) : (
              /* Step 2: Password Recovery Email Dispatched State */
              <div className="space-y-4 animate-in fade-in duration-300">
                {/* Confirmation Alert */}
                <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-500/40 text-xs text-emerald-900 space-y-2 shadow-sm">
                  <div className="flex items-center gap-2 font-bold text-emerald-800 text-sm">
                    <CheckCircle2 className="w-5 h-5 text-emerald-600 shrink-0" />
                    <span>Password Reset Link Dispatched</span>
                  </div>
                  <p className="text-xs text-emerald-700 leading-relaxed">
                    A secure password recovery email has been sent to <span className="font-semibold underline underline-offset-2">{resetEmail}</span> via Supabase Auth.
                  </p>
                  <p className="text-[11px] text-emerald-600">
                    Please open the link in your email to choose and establish your new encrypted password.
                  </p>
                </div>

                {/* Direct Mail Client Links */}
                <div className="grid grid-cols-2 gap-2">
                  <a
                    href={`https://mail.google.com/mail/u/0/#search/${encodeURIComponent(resetEmail)}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="py-2.5 px-3 rounded-xl bg-[#FAF6EF] hover:bg-[#EBE3D3] text-xs font-semibold text-[#102F27] flex items-center justify-center gap-1.5 border border-[#78947F]/30 transition-all hover:scale-[1.01] shadow-sm"
                  >
                    <ExternalLink className="w-3.5 h-3.5 text-[#185844]" />
                    <span>Open Gmail</span>
                  </a>
                  <a
                    href={`mailto:${resetEmail}`}
                    className="py-2.5 px-3 rounded-xl bg-[#FAF6EF] hover:bg-[#EBE3D3] text-xs font-semibold text-[#102F27] flex items-center justify-center gap-1.5 border border-[#78947F]/30 transition-all hover:scale-[1.01] shadow-sm"
                  >
                    <Mail className="w-3.5 h-3.5 text-[#185844]" />
                    <span>Open Mail App</span>
                  </a>
                </div>

                {/* Return to Sign In Button */}
                <button
                  type="button"
                  onClick={() => {
                    setMode('login');
                    setMailSent(false);
                    setErrorMessage('');
                  }}
                  className="w-full py-3 px-4 rounded-xl font-bold text-sm tracking-wide text-[#F2EBDD] uppercase bg-[#185844] hover:bg-[#102F27] transition-all shadow-md shadow-[#102F27]/20 hover:scale-[1.01] active:scale-[0.99] flex items-center justify-center gap-2 cursor-pointer"
                >
                  <LogIn className="w-4 h-4" />
                  <span>Return to Sign In</span>
                </button>

                {/* Footer Navigation */}
                <div className="flex items-center justify-center pt-1 text-xs">
                  <button
                    type="button"
                    onClick={() => {
                      setMailSent(false);
                      setErrorMessage('');
                    }}
                    className="text-[#78947F] hover:text-[#102F27] underline transition-colors cursor-pointer"
                  >
                    Resend / Change Email
                  </button>
                </div>
              </div>
            )}
          </div>
        ) : (
          /* ================= LOGIN & REGISTER FORMS ================= */
          <form onSubmit={handleSubmit} className="space-y-4">
          {mode === 'login' ? (
            /* ================= LOGIN FIELDS ================= */
            <>
              <div>
                <label className="block text-xs font-semibold text-[#102F27] mb-1.5">
                  Email address or mobile phone
                </label>
                <div className="relative">
                  <input
                    type="text"
                    value={identifier}
                    onChange={(e) => setIdentifier(e.target.value)}
                    placeholder="e.g. user@domain.com or +91 98480..."
                    className="w-full px-3.5 py-2.5 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40 focus:border-[#185844] transition-all"
                    required
                  />
                </div>
              </div>

              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="block text-xs font-semibold text-[#102F27]">
                    Password
                  </label>
                  <button
                    type="button"
                    onClick={() => {
                      setMode('forgot');
                      setErrorMessage('');
                      setSuccessToast('');
                      setMailSent(false);
                      if (identifier && identifier.includes('@')) {
                        setResetEmail(identifier);
                      }
                    }}
                    className="text-[11px] font-medium text-[#185844] hover:text-[#102F27] transition-colors cursor-pointer"
                  >
                    Forgot password?
                  </button>
                </div>
                <div className="relative">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter your password"
                    className="w-full px-3.5 py-2.5 pr-10 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40 focus:border-[#185844] transition-all"
                    required
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-[#78947F] hover:text-[#102F27]"
                    aria-label="Toggle password visibility"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              <div className="flex items-center justify-between pt-1">
                <label className="flex items-center gap-2 cursor-pointer text-xs text-[#78947F]">
                  <input
                    type="checkbox"
                    checked={rememberMe}
                    onChange={(e) => setRememberMe(e.target.checked)}
                    className="w-4 h-4 rounded border-[#78947F]/40 text-[#185844] focus:ring-[#185844]"
                  />
                  <span>Remember this device</span>
                </label>
                <span className="text-[11px] text-[#78947F] flex items-center gap-1 font-mono">
                  <Lock className="w-3 h-3 text-[#185844]" /> 256-bit SSL
                </span>
              </div>
            </>
          ) : (
            /* ================= REGISTER FIELDS ================= */
            <>
              {/* Full Name */}
              <div>
                <label className="block text-xs font-semibold text-[#102F27] mb-1">
                  Full Name
                </label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="e.g. Ramesh Kumar Naidu"
                  className="w-full px-3.5 py-2 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40 transition-all"
                  required
                />
              </div>

              {/* Stakeholder Role Picker */}
              <div>
                <label className="block text-xs font-semibold text-[#102F27] mb-1.5">
                  Select Your Ecosystem Role
                </label>
                <div className="grid grid-cols-2 gap-2">
                  {roles.map((r) => {
                    const Icon = r.icon;
                    const isSelected = selectedRole === r.id;
                    return (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => {
                          setSelectedRole(r.id);
                          setRoleDetail('');
                          setShowDetailSuggestions(false);
                        }}
                        className={`p-2.5 rounded-xl border text-left transition-all flex items-center gap-2 cursor-pointer ${
                          isSelected
                            ? 'bg-[#185844]/15 border-[#185844] ring-1 ring-[#185844]/30'
                            : 'border-[#78947F]/30 hover:bg-[#F2EBDD]/50'
                        }`}
                      >
                        <Icon className={`w-4 h-4 shrink-0 ${
                          isSelected ? 'text-[#185844]' : 'text-[#78947F]'
                        }`} />
                        <span className="text-xs font-bold text-[#102F27] leading-tight">
                          {r.name}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Email & Phone */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <label className="block text-xs font-semibold text-[#102F27] mb-1">
                    Email Address
                  </label>
                  <input
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@domain.com"
                    className="w-full px-3 py-2 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-[#102F27] mb-1">
                    Mobile Phone (Dual-OTP)
                  </label>
                  <input
                    type="tel"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    placeholder="+91 98480 12345"
                    className="w-full px-3 py-2 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                  />
                </div>
              </div>

              {/* Role specific detail field */}
              <div className="relative">
                <label className="block text-xs font-semibold text-[#102F27] mb-1">
                  {selectedRole === 'farmer' ? 'Farmland Village & Mandal' :
                   selectedRole === 'kirana' ? 'Kirana Store Name & Ward' : 'Delivery Address, Colony, or Organization'}
                </label>
                <input
                  type="text"
                  value={roleDetail}
                  onChange={(e) => {
                    setRoleDetail(e.target.value);
                    setShowDetailSuggestions(true);
                  }}
                  onFocus={() => {
                    if (roleDetail.trim().length > 0) {
                      setShowDetailSuggestions(true);
                    }
                  }}
                  onBlur={() => {
                    setTimeout(() => setShowDetailSuggestions(false), 200);
                  }}
                  placeholder={roles.find(r => r.id === selectedRole)?.placeholder}
                  className="w-full px-3 py-2 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                  autoComplete="off"
                />

                {/* Suggestions Dropdown (Only appears after user starts typing) */}
                {showDetailSuggestions && roleDetail.trim().length > 0 && activeSuggestions.length > 0 && (
                  <div className="absolute z-30 left-0 right-0 mt-1 max-h-48 overflow-y-auto rounded-xl border border-[#78947F]/30 bg-[#FAF6EF] shadow-lg py-1">
                    <div className="px-2.5 py-1 text-[10px] uppercase font-bold text-[#78947F] border-b border-[#78947F]/15">
                      Suggested Locations
                    </div>
                    {activeSuggestions.map((suggestion, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onMouseDown={(e) => {
                          e.preventDefault();
                          setRoleDetail(suggestion);
                          setShowDetailSuggestions(false);
                        }}
                        className="w-full text-left px-3 py-1.5 text-xs text-[#102F27] hover:bg-[#185844]/10 transition-colors flex items-center justify-between cursor-pointer"
                      >
                        <span>{suggestion}</span>
                        <span className="text-[10px] text-[#78947F]">Select</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Farmer ID input (Mandatory for Farmer registration) */}
              {selectedRole === 'farmer' && (
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-xs font-semibold text-[#102F27]">
                      Farmer ID / e-Crop Passbook Number
                    </label>
                    <span className="text-[10px] font-bold text-emerald-800 bg-emerald-100 px-1.5 py-0.2 rounded border border-emerald-300">
                      Required
                    </span>
                  </div>
                  <input
                    type="text"
                    value={farmerId}
                    onChange={(e) => setFarmerId(e.target.value)}
                    placeholder="e.g. AP-FAR-88412 or RB-VZ-99214"
                    className="w-full px-3 py-2 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-xs font-mono text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                    required
                  />
                  <p className="text-[10px] text-[#78947F] mt-0.5">
                    Official state e-Crop land registration / Rythu Bharosa passbook ID.
                  </p>
                </div>
              )}

              {/* Shop Licence ID input (Mandatory for Kirana Depot registration) */}
              {selectedRole === 'kirana' && (
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-xs font-semibold text-[#102F27]">
                      Shop Licence ID / Trade License Number
                    </label>
                    <span className="text-[10px] font-bold text-amber-800 bg-amber-100 px-1.5 py-0.2 rounded border border-amber-300">
                      Required
                    </span>
                  </div>
                  <input
                    type="text"
                    value={shopLicenseId}
                    onChange={(e) => setShopLicenseId(e.target.value)}
                    placeholder="e.g. AP-VZG-KIRANA-4821-LIC or VMC/TL/2026/891"
                    className="w-full px-3 py-2 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-xs font-mono text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                    required
                  />
                  <p className="text-[10px] text-[#78947F] mt-0.5">
                    Municipal trade license / shop establishment ID for micro-depot commercial accreditation.
                  </p>
                </div>
              )}

              {/* Password & Confirm */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <label className="block text-xs font-semibold text-[#102F27] mb-1">
                    Password
                  </label>
                  <div className="relative">
                    <input
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Min 6 characters"
                      className="w-full px-3 py-2 pr-8 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword(!showPassword)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#78947F]"
                    >
                      {showPassword ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    </button>
                  </div>
                </div>
                <div>
                  <label className="block text-xs font-semibold text-[#102F27] mb-1">
                    Confirm Password
                  </label>
                  <div className="relative">
                    <input
                      type={showConfirmPassword ? 'text' : 'password'}
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="Re-enter password"
                      className="w-full px-3 py-2 pr-8 rounded-xl border border-[#78947F]/40 bg-[#FAF6EF] text-sm text-[#102F27] placeholder:text-[#78947F]/60 focus:outline-none focus:ring-2 focus:ring-[#185844]/40"
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowConfirmPassword(!showConfirmPassword)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#78947F]"
                    >
                      {showConfirmPassword ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    </button>
                  </div>
                </div>
              </div>
            </>
          )}

          {/* Primary Action Button */}
          <button
            type="submit"
            disabled={isLoading}
            className="w-full py-3 px-4 rounded-xl font-bold text-sm tracking-wide text-[#F2EBDD] uppercase bg-[#185844] hover:bg-[#102F27] border border-[#78947F]/30 transition-all shadow-md shadow-[#102F27]/20 hover:scale-[1.01] active:scale-[0.99] flex items-center justify-center gap-2 mt-2 disabled:opacity-75 disabled:pointer-events-none cursor-pointer"
          >
            {isLoading ? (
              <>
                <svg className="animate-spin h-4 w-4 text-[#F2EBDD]" viewBox="0 0 24 24" fill="none">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z" />
                </svg>
                <span>Processing...</span>
              </>
            ) : (
              <span>{mode === 'login' ? 'Continue' : 'Create Account'}</span>
            )}
          </button>
        </form>
        )}

        {/* Footer Toggle */}
        {mode !== 'forgot' && (
        <div className="mt-6 text-center text-xs text-[#78947F]">
          {mode === 'login' ? (
            <p>
              No account?{' '}
              <button
                type="button"
                onClick={() => {
                  setMode('register');
                  setErrorMessage('');
                }}
                className="font-semibold text-[#185844] hover:text-[#102F27] underline underline-offset-2 transition-colors ml-1"
              >
                Sign up
              </button>
            </p>
          ) : (
            <p>
              Already have an account?{' '}
              <button
                type="button"
                onClick={() => {
                  setMode('login');
                  setErrorMessage('');
                }}
                className="font-semibold text-[#185844] hover:text-[#102F27] underline underline-offset-2 transition-colors ml-1"
              >
                Sign in
              </button>
            </p>
          )}
        </div>
        )}
      </div>
    </div>
  );
}
