import { LayoutGrid, List } from 'lucide-react';
import { cn } from '@ury/ui';
import type { ViewMode } from '../lib/view-mode';
import { t } from '../i18n';

/** Cards or list. */
export function ViewToggle({ value, onChange }: { value: ViewMode; onChange: (mode: ViewMode) => void }) {
  const option = (mode: ViewMode, Icon: typeof List, label: string) => (
    <button
      type="button"
      onClick={() => onChange(mode)}
      aria-pressed={value === mode}
      title={label}
      className={cn(
        'flex items-center gap-1.5 rounded-md px-2.5 py-1 text-sm font-medium transition-colors',
        value === mode ? 'bg-white text-primary shadow-sm' : 'text-gray-600 hover:text-gray-900'
      )}
    >
      <Icon className="h-4 w-4" />
      <span>{label}</span>
    </button>
  );
  return (
    <div className="flex shrink-0 items-center gap-1 rounded-lg bg-gray-100 p-1" role="group" aria-label={t('view.label')}>
      {option('cards', LayoutGrid, t('view.cards'))}
      {option('list', List, t('view.list'))}
    </div>
  );
}
