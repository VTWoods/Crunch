import React, { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { FoodItemEstimate } from "../types";

interface FoodBreakdownSectionProps {
  items: FoodItemEstimate[];
  defaultOpen?: boolean;
  compact?: boolean;
}

export const FoodBreakdownSection: React.FC<FoodBreakdownSectionProps> = ({
  items,
  defaultOpen = false,
  compact = false,
}) => {
  const [open, setOpen] = useState<boolean>(defaultOpen);

  if (!items || items.length === 0) {
    return null;
  }

  return (
    <div className={compact ? "mt-2" : "mt-2.5"}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800/70 hover:bg-slate-800 border border-slate-700/70 px-2.5 py-1 text-[11px] font-medium text-slate-300 hover:text-white transition cursor-pointer"
      >
        {open ? (
          <ChevronDown className="w-3.5 h-3.5 text-emerald-400" />
        ) : (
          <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
        )}
        <span>
          Itemized food breakdown ({items.length} item{items.length === 1 ? "" : "s"})
        </span>
      </button>

      {open && (
        <div className="mt-2 rounded-xl bg-slate-950/70 border border-slate-800/90 p-2.5 space-y-1.5">
          {items.map((item, idx) => (
            <div
              key={`${item.name}-${idx}`}
              className="flex items-start justify-between gap-3 text-xs py-1 border-b border-slate-800/70 last:border-0 last:pb-0 first:pt-0"
            >
              <div className="min-w-0">
                <div>
                  <span className="text-slate-100 font-medium">{item.name}</span>
                  {item.portion && (
                    <span className="text-slate-400 ml-1.5">({item.portion})</span>
                  )}
                </div>
                <div className="text-[11px] text-slate-500 mt-0.5">
                  P {Math.round(item.protein_g)}g • C {Math.round(item.carbs_g)}g • F{" "}
                  {Math.round(item.fat_g)}g
                </div>
              </div>
              <span className="font-semibold text-emerald-300 flex-shrink-0">
                {item.calories} kcal
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
