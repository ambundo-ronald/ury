import { useCallback, useState } from 'react';

// Cards or a list, remembered per screen on this device.
export type ViewMode = 'cards' | 'list';

export function useViewMode(key: string, fallback: ViewMode = 'cards'): [ViewMode, (mode: ViewMode) => void] {
  const storageKey = `ury-view-${key}`;
  const [mode, setMode] = useState<ViewMode>(() => {
    try {
      const stored = localStorage.getItem(storageKey);
      return stored === 'list' || stored === 'cards' ? stored : fallback;
    } catch {
      return fallback;
    }
  });
  const update = useCallback(
    (next: ViewMode) => {
      setMode(next);
      try {
        localStorage.setItem(storageKey, next);
      } catch {
        // Private mode: keep it for this visit only.
      }
    },
    [storageKey]
  );
  return [mode, update];
}
