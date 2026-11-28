import { useEffect, useState } from 'react';
import { Moon, Sun } from 'lucide-react';
import { cn } from '@ury/ui';
import { getTheme, onThemeChange, setTheme, type Theme } from '../lib/theme';
import { t } from '../i18n';

/** Light (URY's normal look) or dark, in the top bar. */
export function ThemeToggle() {
  const [theme, setLocal] = useState<Theme>(getTheme);
  useEffect(() => onThemeChange(setLocal), []);

  const option = (value: Theme, Icon: typeof Sun, label: string) => (
    <button
      type="button"
      onClick={() => setTheme(value)}
      aria-pressed={theme === value}
      title={label}
      className={cn(
        'flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm font-medium transition-colors',
        theme === value ? 'bg-white text-primary shadow-sm' : 'text-gray-600 hover:text-gray-900'
      )}
    >
      <Icon className="h-4 w-4" />
      <span className="hidden lg:inline">{label}</span>
    </button>
  );

  return (
    <div className="flex items-center gap-1 rounded-lg bg-gray-100 p-1" role="group" aria-label={t('theme.label')}>
      {option('light', Sun, t('theme.light'))}
      {option('dark', Moon, t('theme.dark'))}
    </div>
  );
}
