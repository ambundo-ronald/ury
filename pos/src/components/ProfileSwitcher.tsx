import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, Store } from 'lucide-react';
import { call, parseFrappeError } from '@ury/core';
import { showToast } from '@ury/ui';
import { t } from '../i18n';
import { usePOSStore } from '../store/pos-store';
import { clearTabCache } from '../lib/station';

/**
 * A small badge with the POS Profile being worked in, which switches to
 * another one. Only for supervisors and managers on two or more POS
 * Profiles that allow it (ury.ury.active_profile): for anyone else the
 * server lists no profiles and nothing shows.
 */
const ProfileSwitcher = () => {
  const current = usePOSStore((state) => state.posProfile?.name);
  const [profiles, setProfiles] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const [switching, setSwitching] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    call
      .get('ury.ury.active_profile.get_options')
      .then((res: { message?: { profiles?: string[] } }) => {
        if (!cancelled) setProfiles(res.message?.profiles ?? []);
      })
      .catch(() => {
        // An older server, or offline: no switcher, the POS works as before.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);

  if (profiles.length < 2 || !current) return null;

  const switchTo = async (profile: string) => {
    setOpen(false);
    if (profile === current || switching) return;
    // An order on the screen belongs to this profile's menu and tables.
    const { activeOrders, heldTabs } = usePOSStore.getState();
    const openOrder =
      activeOrders.length > 0 || Object.values(heldTabs).some((tab) => (tab?.activeOrders?.length ?? 0) > 0);
    if (openOrder) {
      showToast.error(t('profile_switch.finish_orders'));
      return;
    }
    setSwitching(true);
    try {
      await call.post('ury.ury.active_profile.switch', { pos_profile: profile });
      // Start clean in the other profile: its menu, tables and settings.
      try {
        localStorage.removeItem('posOrderTabsData');
      } catch {
        // storage unavailable: nothing saved
      }
      clearTabCache();
      window.location.href = '/pos/dashboard';
    } catch (err) {
      showToast.error(parseFrappeError(err, t('profile_switch.failed')));
      setSwitching(false);
    }
  };

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        disabled={switching}
        title={t('profile_switch.title')}
        className="flex max-w-[14rem] items-center gap-1.5 rounded-full border border-primary-200 bg-primary-50 px-2.5 py-1 text-xs font-medium text-primary-700 hover:bg-primary-100 focus:outline-none focus:ring-2 focus:ring-primary-500 disabled:opacity-60"
      >
        <Store className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{current}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0" />
      </button>
      {open && (
        <div className="absolute start-0 z-50 mt-1 w-60 rounded-lg border border-gray-200 bg-white py-1 shadow-lg">
          <p className="px-3 py-1.5 text-xs text-gray-500">{t('profile_switch.title')}</p>
          {profiles.map((profile) => (
            <button
              key={profile}
              type="button"
              onClick={() => switchTo(profile)}
              className="flex w-full items-center justify-between gap-2 px-3 py-2 text-start text-sm text-gray-700 hover:bg-gray-100"
            >
              <span className="truncate">{profile}</span>
              {profile === current && <Check className="h-4 w-4 shrink-0 text-primary-600" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

export default ProfileSwitcher;
