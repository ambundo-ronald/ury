import { FC, useState } from 'react';
import { cn } from '@ury/ui';
import { formatCurrency } from '@ury/core';

interface MenuRowProps {
  name: string;
  price: number;
  item_image: string | null;
  course?: string;
  onClick?: () => void;
  disabled?: boolean;
}

/** A menu item as one line: small picture, name and course, price. */
const MenuRow: FC<MenuRowProps> = ({ name, price, item_image, course, onClick, disabled }) => {
  const [broken, setBroken] = useState(false);
  return (
    <div
      className={cn(
        'flex items-center gap-3 rounded-lg bg-white px-3 py-2 shadow-sm transition-shadow hover:shadow-md cursor-pointer',
        disabled && 'opacity-50 cursor-not-allowed pointer-events-none'
      )}
      onClick={disabled ? undefined : onClick}
    >
      <div className="h-10 w-10 shrink-0 overflow-hidden rounded-md bg-gray-200">
        {item_image && !broken ? (
          <img
            src={item_image}
            alt=""
            loading="lazy"
            className="h-full w-full object-cover"
            onError={() => setBroken(true)}
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center text-xs font-medium text-gray-400">
            {name.slice(0, 2).toUpperCase()}
          </div>
        )}
      </div>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium leading-5 text-primary break-words" title={name}>{name}</p>
        {course && <p className="truncate text-xs text-gray-500">{course}</p>}
      </div>
      <span className="shrink-0 text-sm font-semibold tabular-nums text-primary">{formatCurrency(price)}</span>
    </div>
  );
};

export default MenuRow;
