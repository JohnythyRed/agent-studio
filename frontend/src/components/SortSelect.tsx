import { ArrowDownUp } from "lucide-react";
import type { SortMode } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { useUiPrefs } from "../lib/uiprefs";

/** How a list is sorted (remembered per list and user). */
export function SortSelect({
  list,
  modes = ["custom", "az", "za", "newest", "oldest", "updated"],
  fallback = "custom",
}: {
  list: string;
  modes?: SortMode[];
  fallback?: SortMode;
}) {
  const { t } = useI18n();
  const { sortOf, setSort } = useUiPrefs();
  return (
    <label className="sort-select" title={t("sort.title")}>
      <ArrowDownUp size={14} className="muted" />
      <select
        value={sortOf(list, fallback)}
        onChange={(e) => setSort(list, e.target.value as SortMode)}
      >
        {modes.map((m) => (
          <option key={m} value={m}>
            {t(`sort.${m}` as I18nKey)}
          </option>
        ))}
      </select>
    </label>
  );
}
